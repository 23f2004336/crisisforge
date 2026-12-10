"""Location candidates for places named in the plan.

M0 only asks: *can* open data locate each place? It never decides which candidate is right; a
human confirms locations in the verification workbench (M3). Three independent methods:
  1. OSM name match      - feature name contains a pattern from the gold file
  2. OSM address match   - addr:housenumber + addr:street equal the plan's street address
  3. Nominatim geocoding - address (or name) search, cached and rate-limited to 1 request/second
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

import geopandas as gpd
import requests
from shapely.geometry import Point

from crisisforge_core.config import RAW_DIR, AreaOfInterest
from crisisforge_core.data.http import RateLimiter

NOMINATIM = "https://nominatim.openstreetmap.org/search"
STREET_SUFFIXES = {"rd": "road", "dr": "drive", "ln": "lane", "st": "street", "ave": "avenue", "blvd": "boulevard",
                   "pkwy": "parkway", "ct": "court", "cir": "circle", "hwy": "highway"}


@dataclass
class Candidate:
    location_id: str
    method: str
    label: str
    lon: float
    lat: float
    osm_ref: str | None
    inside_analysis_area: bool
    inside_city: bool
    detail: str = ""
    # "feature": a named OSM feature, an OSM address match, or a geocoder building/address hit.
    # "street":  the geocoder only resolved a road, so no building location is known.
    precision: str = "feature"


def normalise(text) -> str:
    if not isinstance(text, str):  # None or NaN (pandas missing value) -> no text
        return ""
    text = text.lower().replace("’", "'")
    text = re.sub(r"[^a-z0-9' ]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def normalise_street(street: str | None) -> str:
    words = normalise(street).split()
    return " ".join(STREET_SUFFIXES.get(w, w) for w in words)


def split_address(address: str) -> tuple[str, str]:
    match = re.match(r"\s*(\d+)\s+(.+)", address)
    if not match:
        raise ValueError(f"cannot parse street address {address!r}")
    return match.group(1), normalise_street(match.group(2))


def name_matches(name: str | None, loc: dict) -> bool:
    norm = normalise(name)
    if not norm:
        return False
    if not any(normalise(p) in norm for p in loc.get("name_patterns", [])):
        return False
    return all(normalise(p) in norm for p in loc.get("name_must_also_contain", []))


class NominatimClient:
    def __init__(self, session: requests.Session, cache_path: Path) -> None:
        self.session, self.cache_path = session, cache_path
        self.cache: dict = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        self.limiter = RateLimiter(1.1)

    def search(self, **params) -> list[dict]:
        params = {**params, "format": "jsonv2", "limit": 5, "countrycodes": "us"}
        key = json.dumps(params, sort_keys=True)
        if key not in self.cache:
            self.limiter.wait()
            resp = self.session.get(NOMINATIM, params=params, timeout=60)
            resp.raise_for_status()
            self.cache[key] = resp.json()
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self.cache, indent=1, sort_keys=True), encoding="utf-8")
        return self.cache[key]


def find_candidates(locations: list[dict], features: gpd.GeoDataFrame, area: gpd.GeoDataFrame,
                    city: gpd.GeoDataFrame, session: requests.Session, aoi: AreaOfInterest) -> list[Candidate]:
    area_geom = area.to_crs("EPSG:4326").geometry.iloc[0]
    city_geom = city.to_crs("EPSG:4326").geometry.union_all()
    feats = features.to_crs("EPSG:4326")
    nominatim = NominatimClient(session, RAW_DIR / "geocode" / f"{aoi.area_id}_nominatim_cache.json")
    found: list[Candidate] = []

    def add(loc_id: str, method: str, label: str, point: Point, osm_ref: str | None, detail: str = "",
            precision: str = "feature") -> None:
        found.append(Candidate(loc_id, method, label, round(point.x, 7), round(point.y, 7), osm_ref,
                               bool(area_geom.contains(point)), bool(city_geom.contains(point)), detail, precision))

    for loc in locations:
        # 1. name match against OSM features
        for _, row in feats[feats["name"].map(lambda n: name_matches(n, loc))].iterrows():
            pt = row.geometry.representative_point()
            add(loc["id"], "osm_name", row["name"], pt, row.get("osm_ref"),
                f"amenity={row.get('amenity')}, man_made={row.get('man_made')}")
        # 2. exact street-address match against OSM addr:* tags
        if loc.get("address") and {"addr:housenumber", "addr:street"} <= set(feats.columns):
            number, street = split_address(loc["address"])
            hits = feats[(feats["addr:housenumber"].astype(str) == number)
                         & (feats["addr:street"].map(normalise_street) == street)]
            for _, row in hits.iterrows():
                add(loc["id"], "osm_address", row.get("name") or f"{number} {row.get('addr:street')}",
                    row.geometry.representative_point(), row.get("osm_ref"))
        # 3. Nominatim: structured address search, else a name search bounded to the analysis area
        if loc.get("address"):
            results = nominatim.search(street=loc["address"], state="Texas", country="USA",
                                       city=aoi.place_name)
            if not results:
                results = nominatim.search(street=loc["address"], state="Texas", country="USA", county="Bexar County")
        else:
            minx, miny, maxx, maxy = area.to_crs("EPSG:4326").total_bounds
            results = nominatim.search(q=loc["name"], viewbox=f"{minx},{maxy},{maxx},{miny}", bounded=1)
        for res in results:
            ref = f"{res.get('osm_type')}/{res.get('osm_id')}" if res.get("osm_id") else None
            precision = "street" if res.get("category") == "highway" else "feature"
            add(loc["id"], "nominatim", res.get("display_name", "")[:120], Point(float(res["lon"]), float(res["lat"])),
                ref, f"{res.get('category')}={res.get('type')}, rank={res.get('place_rank')}", precision)
    return found


def summarise(locations: list[dict], candidates: list[Candidate]) -> list[dict]:
    rows = []
    for loc in locations:
        mine = [c for c in candidates if c.location_id == loc["id"]]
        inside = [c for c in mine if c.inside_analysis_area]
        usable = [c for c in inside if c.precision == "feature"]  # street-level hits do not locate a building
        rows.append({
            "location_id": loc["id"], "name": loc["name"], "kind": loc["kind"],
            "required_for_m0": bool(loc.get("required_for_m0")),
            "candidates_total": len(mine), "candidates_in_area": len(inside),
            "candidates_feature_level": len(usable),
            "methods": sorted({c.method for c in usable}),
            "found": bool(usable),
            "street_level_only": bool(inside) and not usable,
            "distinct_places": len({(round(c.lon, 4), round(c.lat, 4)) for c in usable}),
        })
    return rows


def candidates_to_json(candidates: list[Candidate]) -> list[dict]:
    return [asdict(c) for c in candidates]
