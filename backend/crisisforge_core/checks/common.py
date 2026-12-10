"""Shared pieces for the checks: the draft a check returns, hazard wording, footprints and text helpers."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import shapely
from shapely.geometry import Point

from crisisforge_core.checks.context import Assumption, Context
from crisisforge_core.checks.hazard import Hazard
from crisisforge_core.checks.schema import InputRecord, Measurement, Method, Robustness, Severity
from crisisforge_core.scenario import hand as hand_mod


@dataclass
class Draft:
    """What a check hands to the engine. The engine adds ids, confidence and the run record."""
    key: str                                   # stable across runs: check id + what it is about
    severity: Severity
    verdict: str
    headline: str
    sources: list[Assumption]
    measurements: list[Measurement]
    method: Method
    inputs: list[InputRecord]
    decisive: list[InputRecord]                # the inputs the verdict depends on (confidence starts from these)
    robustness: Robustness
    limitations: list[str]
    downgrades: list[str] = field(default_factory=list)
    geometry: dict | None = None
    pages: list[int] = field(default_factory=list)


def m(name: str, value, unit: str = "") -> Measurement:
    if isinstance(value, (np.floating, np.integer)):
        value = value.item()
    if isinstance(value, float):
        value = round(value, 2)
    return Measurement(name=name, value=value, unit=unit)


def hazard_phrase(h: Hazard) -> str:
    if h.kind == "synthetic_hand":
        return f"the synthetic {h.stage_m:.2f} m water stage"
    return {"fema_1pct": "the FEMA 1% annual-chance flood zone",
            "fema_0_2pct": "the FEMA 1% + 0.2% annual-chance flood zones"}[h.kind]


def hazard_limitations(h: Hazard) -> list[str]:
    if h.kind == "synthetic_hand":
        return ["SYNTHETIC screening scenario: height above nearest drainage (HAND) only; no rainfall, discharge, "
                "culverts, storm drains or timing. Not a forecast and not calibrated to any storm."]
    return ["A FEMA zone is a regulatory annual chance of flooding, not a forecast of one storm, and gives no depth.",
            "The zones come from Esri's mirror of FEMA's National Flood Hazard Layer; check FEMA's map service "
            "before relying on a single result."]


def local_variants(ctx: Context, probe) -> tuple[Hazard, dict[str, Hazard]]:
    """The hazard around one place, and its robustness variants, computed on a window around it."""
    p = ctx.params
    win = ctx.hazard.window(probe, p["window_m"])
    variants = {f"hazard edge {d:+g} m": win.buffered(d) for d in (p["hazard_buffer_m"], -p["hazard_buffer_m"])}
    if win.kind == "synthetic_hand":
        s, ds = win.stage_m, p["stage_delta_m"]
        for d in (ds, -ds):
            variants[f"stage {s + d:.2f} m ({d:+.2f})"] = win.at_stage(s + d)
    return win, variants


# ---- footprints ----------------------------------------------------------------------------------------------

def footprint(ctx: Context, pt: Point, source_ref: str | None) -> tuple[object, str, str | None]:
    """(geometry, how it was found, input layer key). A building under the point; else the nearest building within
    `building_snap_m`; else the mapped site polygon of the chosen OSM feature; else a circle around the point."""
    p = ctx.params
    b = ctx.layer("buildings")
    hits = sorted(b.sindex.query(pt, predicate="intersects").tolist())
    if hits:
        return b.geometry.iloc[hits[0]], "OSM building under the location", "osm_basemap"
    near = b.sindex.query(pt.buffer(p["building_snap_m"]), predicate="intersects").tolist()
    if near:
        best = min(near, key=lambda i: (b.geometry.iloc[i].distance(pt), i))
        return b.geometry.iloc[best], f"nearest OSM building (within {p['building_snap_m']:g} m)", "osm_basemap"
    if source_ref:
        sites = ctx.layer("osm_features_polygons")
        site = sites[sites["osm_ref"] == source_ref]
        if len(site) and site.geometry.iloc[0].distance(pt) <= p["building_snap_m"]:
            return site.geometry.iloc[0], "mapped OSM site outline of the chosen feature", "osm_features"
    return pt.buffer(p["fallback_radius_m"], quad_segs=8), f"{p['fallback_radius_m']:g} m circle (no building mapped)", None


def first_wet_stage(hazard: Hazard, geom) -> float | None:
    """Synthetic only: the lowest HAND under the footprint, i.e. the stage at which water first reaches it."""
    if hazard._raster is None:
        return None
    from rasterio.features import geometry_mask

    hand, transform = hazard._raster
    if hand.size == 0:
        return None
    inside = geometry_mask([geom], out_shape=hand.shape, transform=transform, invert=True, all_touched=True)
    vals = hand[inside & np.isfinite(hand)]
    return float(vals.min()) if vals.size else None


def exposure(geom, hz: Hazard, near_m: float) -> str:
    area, _ = hz.overlap(geom)
    if area > 0.01:
        return "inside"
    return "near" if hz.distance(geom) <= near_m else "outside"


# ---- text helpers --------------------------------------------------------------------------------------------

STOP = {"the", "of", "and", "a", "an", "on", "at", "in", "for", "to", "city", "leon", "valley"}


def norm(text: str) -> str:
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def contains_phrase(text: str, phrase: str) -> bool:
    return bool(phrase) and re.search(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])", norm(text)) is not None


def page_lines(ctx: Context) -> list[tuple[int, int, str]]:
    return [(p, i, line.strip()) for p in sorted(ctx.pages) for i, line in enumerate(ctx.pages[p].splitlines())
            if line.strip()]


def image_pages(ctx: Context) -> list[int]:
    return sorted(p for p, k in ctx.page_kinds.items() if k == "image")


def first_point(geom) -> Point:
    return geom if isinstance(geom, Point) else geom.representative_point()


def union(geoms) -> object:
    geoms = [g for g in geoms if g is not None and not g.is_empty]
    return shapely.union_all(geoms) if geoms else shapely.Polygon()
