"""Fetch, fingerprint and process every Milestone-0 dataset for the demo area.

Usage:
    python scripts/fetch_data.py            # fetch everything
    python scripts/fetch_data.py --only plan_pdf flood_zones
"""

from __future__ import annotations

import argparse
import sys
import time

import geopandas as gpd

from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH
from crisisforge_core.data import sources
from crisisforge_core.data.http import make_session
from crisisforge_core.data.manifest import Manifest
from crisisforge_core.data.process import build_geopackage

STEPS = ["plan_pdf", "city_boundary", "flood_zones", "census_blocks_2020", "dem_3dep", "dem_1m_listing",
         "osm_roads_drive", "osm_features", "osm_basemap", "analysis_geopackage"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", choices=STEPS, help="run only these steps")
    args = parser.parse_args()
    steps = args.only or STEPS

    aoi = DEFAULT_AOI
    manifest = Manifest.load(MANIFEST_PATH, aoi.area_id)
    session = make_session()

    def aoi_gdf() -> gpd.GeoDataFrame:
        return sources.build_aoi_polygon(manifest.abs_path("city_boundary"), aoi)

    actions = {
        "plan_pdf": lambda: sources.fetch_plan(session, aoi, manifest),
        "city_boundary": lambda: sources.fetch_city_boundary(session, aoi, manifest),
        "flood_zones": lambda: sources.fetch_flood_zones(session, aoi, manifest, aoi_gdf()),
        "census_blocks_2020": lambda: sources.fetch_census_blocks(session, aoi, manifest, aoi_gdf()),
        "dem_3dep": lambda: sources.fetch_dem(session, aoi, manifest, aoi_gdf()),
        "dem_1m_listing": lambda: sources.fetch_dem_1m_listing(session, aoi, manifest, aoi_gdf()),
        "osm_roads_drive": lambda: sources.fetch_osm_roads(aoi, manifest, aoi_gdf()),
        "osm_features": lambda: sources.fetch_osm_features(aoi, manifest, aoi_gdf()),
        "osm_basemap": lambda: sources.fetch_osm_basemap(aoi, manifest, aoi_gdf()),
        "analysis_geopackage": lambda: build_geopackage(aoi, manifest, aoi_gdf()),
    }
    failures = []
    for step in STEPS:
        if step not in steps:
            continue
        started = time.monotonic()
        try:
            path = actions[step]()
            print(f"[ok]   {step:<22} {time.monotonic() - started:6.1f}s  {path}")
        except Exception as exc:  # noqa: BLE001 - report every failing source, keep going
            failures.append(step)
            print(f"[FAIL] {step:<22} {type(exc).__name__}: {exc}", file=sys.stderr)
        manifest.save()
    print(f"manifest: {MANIFEST_PATH}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
