"""Location candidates for one assumption: suggestions for a human, never decisions.

Three sources, each labelled:
  osm_name     OSM features whose name shares the assumption's distinctive words (with the words it lacks listed)
  osm_address  OSM features whose addr:housenumber + addr:street equal an address printed in the quote
  geocoder     Nominatim (cached, 1 request/second, identifying User-Agent), only when asked for
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import geopandas as gpd
from shapely.geometry import Point

from crisisforge_core.data.candidates import normalise, normalise_street, split_address

STOP = {"the", "of", "and", "a", "an", "on", "at", "in", "to", "for", "leon", "valley", "tx", "texas", "st", "saint",
        "s", "address", "city"}
GENERIC = {"church", "school", "high", "middle", "elementary", "office", "station", "department", "center", "centre",
           "well", "complex", "hall", "building", "business", "public", "police", "fire", "works"}
ADDRESS = re.compile(r"^\s*\d+\s+\S")


def words(text: str) -> list[str]:
    seen, out = set(), []
    for w in normalise(text).replace("'", "").split():
        if w not in STOP and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def name_score(subject_words: list[str], name: str) -> tuple[float, list[str]]:
    """Share of the subject's words found in the feature name, and the subject words it lacks."""
    have = set(words(name))
    if not subject_words:
        return 0.0, []
    missing = [w for w in subject_words if w not in have]
    return 1 - len(missing) / len(subject_words), missing


@lru_cache(maxsize=4)
def _features(gpkg: str, mtime: float) -> gpd.GeoDataFrame:
    feats = gpd.read_file(gpkg, layer="osm_features_points").to_crs("EPSG:4326")
    return feats[feats["name"].map(lambda n: isinstance(n, str) and bool(n.strip()))].reset_index(drop=True)


def features(gpkg: Path) -> gpd.GeoDataFrame:
    return _features(str(gpkg), gpkg.stat().st_mtime)


def candidates(assumption: dict, gpkg: Path, area_geom, city_geom, geocoder=None, limit: int = 8) -> list[dict]:
    subject = assumption["subject"]
    subject_distinct = {w for w in words(subject) if w not in GENERIC}
    # a place from the quote is only used if it names the same thing (shares a distinctive word with the subject);
    # otherwise "John Marshall High School" would inherit "Pat Neff Middle School" from a shared quote
    names = [subject] + [p for p in assumption["places"]
                         if not ADDRESS.match(p) and subject_distinct & {w for w in words(p) if w not in GENERIC}]
    addresses = [p for p in assumption["places"] if ADDRESS.match(p)]
    feats = features(gpkg)
    out: list[dict] = []

    def add(method, label, lon, lat, ref, score, missing, precision="feature", detail=""):
        pt = Point(lon, lat)
        out.append({"method": method, "label": label, "lon": round(float(lon), 7), "lat": round(float(lat), 7),
                    "source_ref": ref, "score": round(score, 2), "missing_words": missing, "precision": precision,
                    "detail": detail, "inside_analysis_area": bool(area_geom.contains(pt)),
                    "inside_city": bool(city_geom.contains(pt))})

    for name in names:
        sw = words(name)
        distinctive = [w for w in sw if w not in GENERIC]
        if not distinctive:
            continue
        for _, row in feats.iterrows():
            score, missing = name_score(sw, row["name"])
            have = set(words(row["name"]))
            distinct_share = sum(w in have for w in distinctive) / len(distinctive)
            # most of the name, and most of its distinctive words (not just "church" or "school")
            if score >= 0.6 and (distinct_share > 0.5 or score >= 0.75):
                add("osm_name", row["name"], row.geometry.x, row.geometry.y, row.get("osm_ref"), score, missing,
                    detail=f"amenity={row.get('amenity')}")
    for address in addresses:
        try:
            number, street = split_address(address)
        except ValueError:
            continue
        if {"addr:housenumber", "addr:street"} <= set(feats.columns):
            hits = feats[(feats["addr:housenumber"].astype(str) == number)
                         & (feats["addr:street"].map(normalise_street) == street)]
            for _, row in hits.iterrows():
                add("osm_address", row["name"], row.geometry.x, row.geometry.y, row.get("osm_ref"), 1.0, [],
                    detail=f"{number} {row.get('addr:street')}")
        if geocoder is not None:
            for res in geocoder(street=address):
                street_only = res.get("category") == "highway"
                add("geocoder", res.get("display_name", "")[:120], float(res["lon"]), float(res["lat"]),
                    f"{res.get('osm_type')}/{res.get('osm_id')}", 0.5 if street_only else 0.9, [],
                    "street" if street_only else "feature", f"{res.get('category')}={res.get('type')}")
    if geocoder is not None and not addresses:
        for res in geocoder(name=subject):
            street_only = res.get("category") == "highway"
            add("geocoder", res.get("display_name", "")[:120], float(res["lon"]), float(res["lat"]),
                f"{res.get('osm_type')}/{res.get('osm_id')}", 0.5 if street_only else 0.7, [],
                "street" if street_only else "feature", f"{res.get('category')}={res.get('type')}")
    best: dict[tuple, dict] = {}
    for c in out:  # one entry per place (the same feature can match by name and by address)
        key = (round(c["lon"], 5), round(c["lat"], 5))
        if key not in best or (c["score"], c["method"] == "osm_address") > (best[key]["score"], best[key]["method"] == "osm_address"):
            best[key] = c
    ranked = sorted(best.values(), key=lambda c: (-c["inside_analysis_area"], c["precision"] != "feature", -c["score"], c["label"]))
    return ranked[:limit]


def nominatim_geocoder(session, aoi, area_bounds):
    """Geocoder backed by the M0 Nominatim client and its on-disk cache (same query keys, so M0 lookups are reused)."""
    from crisisforge_core.config import RAW_DIR
    from crisisforge_core.data.candidates import NominatimClient

    client = NominatimClient(session, RAW_DIR / "geocode" / f"{aoi.area_id}_nominatim_cache.json")
    minx, miny, maxx, maxy = area_bounds

    def geocode(street: str | None = None, name: str | None = None) -> list[dict]:
        if street:
            return client.search(street=street, state="Texas", country="USA", city=aoi.place_name)
        return client.search(q=name, viewbox=f"{minx},{maxy},{maxx},{miny}", bounded=1)

    return geocode
