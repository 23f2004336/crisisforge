"""Everything a check may read, gathered once per run.

Only HUMAN_VERIFIED assumptions are loaded: an assumption Claude extracted but nobody confirmed can never reach a
check. A person's correction (statement or kind) is used in place of the AI's text; the AI's text is kept as well.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

import geopandas as gpd
import shapely
from pyproj import Transformer
from shapely.geometry import Point

from crisisforge_core.checks.hazard import Hazard
from crisisforge_core.checks.schema import InputRecord, SourceAssumption, canonical_json
from crisisforge_core.config import AreaOfInterest


@dataclass(frozen=True)
class Location:
    lon: float
    lat: float
    method: str            # osm_candidate | geocoder_candidate | manual
    source_ref: str | None
    label: str | None
    reviewer: str
    moved_by: str | None = None    # "A-3" when an accepted amendment moved this place (plan versions)


@dataclass(frozen=True)
class Assumption:
    id: int
    page: int
    kind: str
    subject: str
    statement: str
    ai_statement: str
    quote: str
    places: tuple[str, ...]
    numbers: tuple[tuple[str, str], ...]   # (value, unit)
    corrected: bool
    reviewer: str
    location: Location | None
    route: dict | None = None              # a reviewer-confirmed route: edges, streets, length_m, reviewer
    amendment: str | None = None           # "A-3" when an accepted amendment set this assumption (plan versions)

    @property
    def plan_text(self) -> str:
        """What the plan says here: the printed quote, or, once an accepted amendment rewrote this assumption, the
        amended statement (the quote stays for traceability but is no longer what the plan says)."""
        return self.statement if self.amendment else self.quote

    @property
    def name(self) -> str:
        """The plan's name for the thing, plus where an accepted amendment moved it, for headlines: after a move the
        plan's own name (say "DPS office") no longer describes the place being checked."""
        loc = self.location
        if loc is not None and loc.moved_by:
            return f"{self.subject}, moved to {loc.label or 'a new site'} by {loc.moved_by}"
        return self.subject

    @property
    def text(self) -> str:
        """Everything a text rule may match against: the person's statement, the AI's subject and the plan text."""
        return " ".join([self.subject, self.statement, self.plan_text, *self.places])

    def source(self) -> SourceAssumption:
        return SourceAssumption(assumption_id=self.id, page=self.page, quote=self.quote, statement=self.statement,
                                status="HUMAN_VERIFIED", reviewer=self.reviewer, amendment=self.amendment)

    def snapshot(self) -> dict:
        """What a run depends on; hashed into the run id (no timestamps, so a re-run gives the same id)."""
        loc = self.location
        return {"id": self.id, "page": self.page, "kind": self.kind, "subject": self.subject,
                "statement": self.statement, "quote": self.quote, "places": list(self.places),
                "numbers": [list(n) for n in self.numbers],
                "location": None if loc is None else {"lon": loc.lon, "lat": loc.lat, "method": loc.method,
                                                      "source_ref": loc.source_ref},
                **({"route": {"edges": self.route["edges"], "network_sha256": self.route["network_sha256"]}}
                   if self.route else {}),
                **({"amendment": self.amendment} if self.amendment else {})}


def load_verified(conn: sqlite3.Connection, plan_id: str) -> list[Assumption]:
    rows = conn.execute(
        "SELECT a.*, r.corrected_statement, r.corrected_kind, r.reviewer AS reviewer, "
        "l.lon, l.lat, l.method AS loc_method, l.source_ref, l.label AS loc_label, l.reviewer AS loc_reviewer "
        "FROM assumptions a JOIN reviews r ON r.assumption_id = a.assumption_id "
        "LEFT JOIN locations l ON l.assumption_id = a.assumption_id "
        "WHERE a.plan_id = ? AND a.status = 'HUMAN_VERIFIED' AND r.decision = 'verified' "
        "ORDER BY a.assumption_id", (plan_id,)).fetchall()
    out = []
    for r in rows:
        loc = None
        if r["lon"] is not None:
            loc = Location(float(r["lon"]), float(r["lat"]), r["loc_method"], r["source_ref"], r["loc_label"],
                           r["loc_reviewer"])
        out.append(Assumption(
            id=r["assumption_id"], page=r["page_no"], kind=r["corrected_kind"] or r["kind"], subject=r["subject"],
            statement=r["corrected_statement"] or r["statement"], ai_statement=r["statement"], quote=r["quote"],
            places=tuple(json.loads(r["places_json"])),
            numbers=tuple((str(n.get("value", "")), str(n.get("unit", ""))) for n in json.loads(r["numbers_json"])),
            corrected=bool(r["corrected_statement"] or r["corrected_kind"]), reviewer=r["reviewer"], location=loc,
            route=_route(conn, r["assumption_id"])))
    return out


def _route(conn: sqlite3.Connection, assumption_id: int) -> dict | None:
    has = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'routes'").fetchone()
    if not has:
        return None
    from crisisforge_core.network.match import get

    return get(conn, assumption_id)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class Context:
    plan: dict                       # plan_id, sha256, title, page_count
    pages: dict[int, str]            # page number -> extracted text
    page_kinds: dict[int, str]       # text | image | blank
    assumptions: list[Assumption]
    hazard: Hazard
    gpkg: Path
    aoi: AreaOfInterest
    datasets: dict[str, dict]        # manifest records by key
    params: dict
    plan_version: int | None = None  # None = the review state; N = plan version N (amendments applied)
    skipped: list[dict] = field(default_factory=list)
    _layers: dict = field(default_factory=dict, repr=False)

    def skip(self, check_id: str, a: Assumption | None, reason: str) -> None:
        """Record why a check could not use an assumption, so gaps are visible instead of silent."""
        self.skipped.append({"check_id": check_id, "assumption_id": None if a is None else a.id,
                             "subject": None if a is None else a.subject, "reason": reason})

    # ---- assumptions -------------------------------------------------------------------------------------------
    def of_kind(self, *kinds: str) -> list[Assumption]:
        return [a for a in self.assumptions if a.kind in kinds]

    # ---- geography ---------------------------------------------------------------------------------------------
    @property
    def crs(self) -> str:
        return self.aoi.measure_crs

    @cached_property
    def _to_measure(self) -> Transformer:
        return Transformer.from_crs("EPSG:4326", self.crs, always_xy=True)

    @cached_property
    def to_wgs84(self) -> Transformer:
        return Transformer.from_crs(self.crs, "EPSG:4326", always_xy=True)

    def point(self, lon: float, lat: float) -> Point:
        return Point(*self._to_measure.transform(lon, lat))

    def layer(self, name: str) -> gpd.GeoDataFrame:
        if name not in self._layers:
            gdf = gpd.read_file(self.gpkg, layer=name).to_crs(self.crs)
            gdf = gdf[gdf.geometry.notna() & ~gdf.geometry.is_empty].reset_index(drop=True)
            self._layers[name] = gdf
        return self._layers[name]

    @cached_property
    def city(self):
        return shapely.union_all(self.layer("city_boundary").geometry.values)

    def geojson(self, items: list[tuple[object, dict]]) -> dict:
        """A FeatureCollection in EPSG:4326 from (measure-CRS geometry, properties) pairs, for the evidence map."""
        feats = []
        for geom, props in items:
            if geom is None or geom.is_empty:
                continue
            g = shapely.transform(geom, lambda x, y: self.to_wgs84.transform(x, y), interleaved=False)
            g = shapely.set_precision(g, 1e-7)   # ~1 cm: keeps the stored evidence small and byte-stable
            feats.append({"type": "Feature", "properties": props, "geometry": shapely.geometry.mapping(g)})
        return {"type": "FeatureCollection", "features": feats}

    @cached_property
    def flood_net(self):
        from crisisforge_core.network.flood import FloodNetwork

        return FloodNetwork(self)

    # ---- the hazard inside the city, and its robustness variants (computed once per run) ------------------------
    @cached_property
    def city_hazard(self) -> Hazard:
        """The hazard clipped to the city plus a margin. City-wide checks (C3, C8) only measure inside the city, and
        the clipped geometry is several times smaller, so its buffers take a fraction of a second. The margin keeps
        the clip edge far from anything measured, so results inside the city are unchanged."""
        margin = self.params["city_margin_m"]
        win = self.hazard.window(self.city, margin)
        return Hazard(win.kind, win.geometry.intersection(self.city.buffer(margin)), win.crs, win.stage_m,
                      win.description, win._raster)

    @cached_property
    def hazard_variants(self) -> dict[str, Hazard]:
        """City-clipped hazard with its edge moved out and in, and (synthetic only) the stage raised and lowered."""
        p, h = self.params, self.city_hazard
        out = {f"hazard edge {d:+g} m": h.buffered(d) for d in (p["hazard_buffer_m"], -p["hazard_buffer_m"])}
        if h.kind == "synthetic_hand":
            s, ds = h.stage_m, p["stage_delta_m"]
            for d in (ds, -ds):
                out[f"stage {s + d:.2f} m ({d:+.2f})"] = h.at_stage(s + d)
        return out

    # ---- provenance of inputs ----------------------------------------------------------------------------------
    def dataset(self, key: str) -> InputRecord:
        d = self.datasets[key]
        return InputRecord(layer=key, provenance=d["provenance"], source=f"{d.get('publisher', '')} {d.get('source_url', '')}".strip(),
                           licence=str(d.get("licence", "")), sha256=d["sha256"], retrieved_at=str(d.get("retrieved_at", "")))

    def plan_input(self) -> InputRecord:
        return InputRecord(layer="plan_pdf", provenance="PLAN_STATED", source=self.plan["title"],
                           licence="public plan document (text quoted for review)", sha256=self.plan["sha256"])

    def assumptions_input(self, used: list[Assumption]) -> InputRecord:
        snap = canonical_json([a.snapshot() for a in sorted(used, key=lambda a: a.id)])
        return InputRecord(layer="verified_assumptions", provenance="HUMAN_VERIFIED",
                           source="assumptions " + ", ".join(f"#{a.id}" for a in sorted(used, key=lambda a: a.id)),
                           licence="project data", sha256=sha256_text(snap))

    def hazard_inputs(self) -> list[InputRecord]:
        if self.hazard.kind == "synthetic_hand":
            return [self.dataset("hand_model")]
        return [self.dataset("flood_zones")]

    def params_input(self, names: list[str]) -> InputRecord:
        chosen = {n: self.params[n] for n in names}
        return InputRecord(layer="user_parameters", provenance="USER_ASSUMED",
                           source=", ".join(f"{k}={v}" for k, v in chosen.items()), licence="project data",
                           sha256=sha256_text(canonical_json(chosen)))
