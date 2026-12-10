"""Milestone-0 acceptance checks and the data availability report.

Every check returns a dict with ``status`` in {"pass", "fail", "warn", "info"} and the numbers
behind it, so the Markdown report and the automated tests read the same results.
"""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import yaml

from crisisforge_core.config import DATA_DIR, REPORTS_DIR, STORAGE_CRS, AreaOfInterest
from crisisforge_core.data.candidates import candidates_to_json, find_candidates, summarise
from crisisforge_core.data.http import make_session, sha256_file
from crisisforge_core.data.manifest import Manifest
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.geo import area_acres, to_measure_crs

PLAN_ROADS = ["Poss Road", "Evers Road", "El Verde Road", "Bandera Road", "Huebner Road", "Grass Hill Drive",
              "Lobo Lane"]


def check_hashes(manifest: Manifest) -> dict:
    rows = []
    for key, rec in manifest.records.items():
        if rec.provenance == "DERIVED":
            continue
        path = DATA_DIR / rec.path
        actual = sha256_file(path) if path.exists() else None
        rows.append({"key": key, "exists": path.exists(), "matches": actual == rec.sha256})
    ok = all(r["exists"] and r["matches"] for r in rows)
    return {"status": "pass" if ok else "fail", "datasets": rows}


def check_storage_crs(gpkg: Path) -> dict:
    import pyogrio

    rows = []
    for layer, _geom_type in pyogrio.list_layers(gpkg):
        crs = pyogrio.read_info(gpkg, layer=layer)["crs"]
        rows.append({"layer": layer, "crs": crs, "ok": crs == STORAGE_CRS})
    return {"status": "pass" if all(r["ok"] for r in rows) else "fail", "layers": rows}


def check_floodplain_area(gpkg: Path, aoi: AreaOfInterest) -> dict:
    city = gpd.read_file(gpkg, layer="city_boundary")
    flood = gpd.read_file(gpkg, layer="flood_zones")
    city_m = to_measure_crs(city, aoi.measure_crs)
    flood_m = to_measure_crs(flood, aoi.measure_crs)
    city_geom = city_m.geometry.union_all()
    city_acres = city_geom.area / 4046.8564224

    def acres_where(mask) -> float:
        sub = flood_m[mask]
        if sub.empty:
            return 0.0
        clipped = gpd.GeoDataFrame(geometry=[sub.geometry.union_all().intersection(city_geom)], crs=flood_m.crs)
        return area_acres(clipped, aoi.measure_crs)

    sfha = acres_where(flood_m["SFHA_TF"].astype(str).str.upper().eq("T"))
    floodway = acres_where(flood_m["ZONE_SUBTY"].astype(str).str.upper().str.contains("FLOODWAY", na=False))
    subty = flood_m["ZONE_SUBTY"].astype(str)
    x_shaded = acres_where(subty.str.contains("0.2 Percent", case=False, na=False))
    future = acres_where(subty.str.contains("Future Conditions", case=False, na=False))
    all_mapped = acres_where(flood_m["FLD_ZONE"].notna())
    by_zone = {}
    for zone, grp in flood_m.groupby("FLD_ZONE"):
        clipped = grp.geometry.union_all().intersection(city_geom)
        by_zone[str(zone)] = round(clipped.area / 4046.8564224, 1)

    expected = aoi.published_floodplain_acres
    rel_diff = (sfha - expected) / expected
    status = "pass" if abs(rel_diff) <= aoi.sanity_tolerance else "warn"
    return {
        "status": status,
        "computed_sfha_acres_in_city": round(sfha, 1),
        "published_acres": expected,
        "published_source": aoi.published_floodplain_source,
        "relative_difference": round(rel_diff, 4),
        "tolerance": aoi.sanity_tolerance,
        "city_area_acres": round(city_acres, 1),
        "computed_sfha_share_of_city": round(sfha / city_acres, 4),
        "published_share_of_city": 0.144,
        "floodway_acres_in_city": round(floodway, 1),
        "zone_x_0p2pct_acres_in_city": round(x_shaded, 1),
        "future_conditions_1pct_acres_in_city": round(future, 1),
        "all_mapped_flood_hazard_acres_in_city": round(all_mapped, 1),
        "all_mapped_vs_published": round((all_mapped - expected) / expected, 4),
        "acres_in_city_by_FLD_ZONE": by_zone,
        "method": "Union of flood polygons with SFHA_TF='T', intersected with the Census city boundary, "
                  f"area measured in {aoi.measure_crs} (1 acre = 4046.8564224 m^2).",
    }


def check_dem(manifest: Manifest, gpkg: Path) -> dict:
    import rasterio
    from rasterio.features import geometry_mask
    from rasterio.mask import mask

    path = manifest.abs_path("dem_3dep")
    city = gpd.read_file(gpkg, layer="city_boundary")
    with rasterio.open(path) as src:
        city_r = city.to_crs(src.crs)
        data, transform = mask(src, city_r.geometry, crop=True, filled=False)
        info = {"crs": src.crs.to_string(), "resolution_m": [abs(src.transform.a), abs(src.transform.e)],
                "width": src.width, "height": src.height}
    band = data[0]
    inside = geometry_mask(city_r.geometry, out_shape=band.shape, transform=transform, invert=True)
    values = np.asarray(band.data, dtype="float64")
    missing = inside & (np.ma.getmaskarray(band) | ~np.isfinite(values) | (values <= -1000))
    valid = values[inside & ~missing]
    listing = json.loads(manifest.abs_path("dem_1m_listing").read_text(encoding="utf-8"))
    nodata_share = float(missing.sum() / inside.sum()) if inside.sum() else 1.0
    return {
        "status": "pass" if inside.sum() > 0 and nodata_share < 0.001 else "fail",
        **info,
        "cells_inside_city": int(inside.sum()),
        "nodata_share_inside_city": round(nodata_share, 6),
        "elevation_m_min_median_max": [round(float(valid.min()), 2), round(float(np.median(valid)), 2),
                                       round(float(valid.max()), 2)] if valid.size else None,
        "native_1m_tiles_listed": len(listing.get("items", [])),
        "native_1m_titles": sorted({it.get("title") or "" for it in listing.get("items", [])})[:10],
    }


def check_census(gpkg: Path, aoi: AreaOfInterest) -> dict:
    blocks = gpd.read_file(gpkg, layer="census_blocks_2020")
    city = gpd.read_file(gpkg, layer="city_boundary")
    blocks_m, city_m = to_measure_crs(blocks, aoi.measure_crs), to_measure_crs(city, aoi.measure_crs)
    city_geom = city_m.geometry.union_all()
    centroid_in = blocks_m[blocks_m.geometry.representative_point().within(city_geom)]
    share = blocks_m.geometry.intersection(city_geom).area / blocks_m.geometry.area
    weighted = float((blocks_m["POP100"] * share.fillna(0)).sum())
    return {
        "status": "pass" if len(blocks) > 0 and blocks["POP100"].notna().all() else "fail",
        "blocks_in_analysis_area": int(len(blocks)),
        "pop20_analysis_area": int(blocks["POP100"].sum()),
        "pop20_city_by_block_point": int(centroid_in["POP100"].sum()),
        "pop20_city_area_weighted": round(weighted),
        "note": "Two estimators shown on purpose; they differ where blocks straddle the boundary.",
    }


def check_roads(gpkg: Path, aoi: AreaOfInterest) -> dict:
    from crisisforge_core.data.candidates import normalise_street

    edges = gpd.read_file(gpkg, layer="roads_edges")
    nodes = gpd.read_file(gpkg, layer="roads_nodes")
    edges_m = to_measure_crs(edges, aoi.measure_crs)
    names = set()
    for value in edges["name"].dropna():
        names.update(normalise_street(part) for part in str(value).split(";"))
    plan_roads = {road: normalise_street(road) in names for road in PLAN_ROADS}
    tagged = edges["maxspeed"].notna().mean() if "maxspeed" in edges else 0.0
    bridges = int(edges["bridge"].notna().sum()) if "bridge" in edges else 0
    return {
        "status": "pass" if all(plan_roads.values()) else "warn",
        "nodes": int(len(nodes)), "edges": int(len(edges)),
        "total_km": round(float(edges_m.length.sum()) / 1000, 1),
        "share_edges_with_maxspeed_tag": round(float(tagged), 3),
        "bridge_edges": bridges,
        "plan_roads_present": plan_roads,
    }


def check_facilities(gpkg: Path, aoi: AreaOfInterest) -> dict:
    gold = yaml.safe_load((DATA_DIR / aoi.gold_facts_file).read_text(encoding="utf-8"))
    locations = gold["locations"]
    feats = gpd.read_file(gpkg, layer="osm_features_points")
    area = gpd.read_file(gpkg, layer="analysis_area")
    city = gpd.read_file(gpkg, layer="city_boundary")
    candidates = find_candidates(locations, feats, area, city, make_session(), aoi)
    rows = summarise(locations, candidates)
    required = [r for r in rows if r["required_for_m0"]]
    return {
        "status": "pass" if all(r["found"] for r in required) else "fail",
        "required_found": sum(r["found"] for r in required), "required_total": len(required),
        "summary": rows, "candidates": candidates_to_json(candidates),
    }


def run_all(aoi: AreaOfInterest, manifest: Manifest) -> dict:
    gpkg = gpkg_path(aoi)
    results = {
        "hashes": check_hashes(manifest),
        "storage_crs": check_storage_crs(gpkg),
        "floodplain_area": check_floodplain_area(gpkg, aoi),
        "dem": check_dem(manifest, gpkg),
        "census": check_census(gpkg, aoi),
        "roads": check_roads(gpkg, aoi),
        "facilities": check_facilities(gpkg, aoi),
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    (REPORTS_DIR / f"{aoi.area_id}_m0_report.json").write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    (REPORTS_DIR / f"{aoi.area_id}_m0_report.md").write_text(render_markdown(results, manifest, aoi), encoding="utf-8")
    return results


ICON = {"pass": "PASS", "fail": "FAIL", "warn": "WARN", "info": "INFO"}


def render_markdown(r: dict, manifest: Manifest, aoi: AreaOfInterest) -> str:
    fp, dem, cen, rd, fac = r["floodplain_area"], r["dem"], r["census"], r["roads"], r["facilities"]
    lines = [
        f"# Milestone 0 data report: {aoi.display_name}",
        "",
        "Generated by `scripts/validate_data.py`. Every number below is recomputable from `data/manifest.yaml`.",
        "",
        "| Check | Result |", "|---|---|",
    ]
    for key in ("hashes", "storage_crs", "floodplain_area", "dem", "census", "roads", "facilities"):
        lines.append(f"| {key} | {ICON[r[key]['status']]} |")
    lines += ["", "## Datasets", "", "| Key | Provenance | Publisher | Licence | SHA-256 (first 12) |", "|---|---|---|---|---|"]
    for key, rec in sorted(manifest.records.items()):
        lines.append(f"| {key} | {rec.provenance} | {rec.publisher} | {rec.licence} | `{rec.sha256[:12]}` |")
    lines += ["", "## Floodplain sanity check", "",
              f"- Computed Special Flood Hazard Area inside city: **{fp['computed_sfha_acres_in_city']} acres** "
              f"({fp['computed_sfha_share_of_city']:.1%} of {fp['city_area_acres']} acres)",
              f"- City-published figure: {fp['published_acres']} acres (14.4%), source {fp['published_source']}",
              f"- Relative difference: {fp['relative_difference']:+.1%} (tolerance ±{fp['tolerance']:.0%}): "
              f"**{ICON[fp['status']]}**",
              f"- Floodway: {fp['floodway_acres_in_city']} acres; 0.2% annual-chance (shaded X): "
              f"{fp['zone_x_0p2pct_acres_in_city']} acres; 1% future-conditions (X): "
              f"{fp['future_conditions_1pct_acres_in_city']} acres",
              f"- All mapped flood-hazard polygons together: {fp['all_mapped_flood_hazard_acres_in_city']} acres "
              f"({fp['all_mapped_vs_published']:+.1%} vs published). Informational only: the city's page does not say "
              "which zones its 319 acres include, so the pass/fail test above stays on the 1% annual-chance area.",
              f"- By zone: {fp['acres_in_city_by_FLD_ZONE']}",
              f"- Method: {fp['method']}",
              "", "## Elevation", "",
              f"- 3DEP export: {dem['crs']}, {dem['resolution_m'][0]:g} m cells, {dem['cells_inside_city']:,} cells inside the city",
              f"- Elevation inside city (min / median / max, m): {dem['elevation_m_min_median_max']}",
              f"- Native 1 m DEM tiles listed by The National Map: {dem['native_1m_tiles_listed']}",
              "", "## Population (2020 Census blocks)", "",
              f"- Blocks in analysis area: {cen['blocks_in_analysis_area']:,}; population {cen['pop20_analysis_area']:,}",
              f"- City population, block point-in-polygon: {cen['pop20_city_by_block_point']:,}; "
              f"area-weighted: {cen['pop20_city_area_weighted']:,}",
              "", "## Road network (OpenStreetMap)", "",
              f"- {rd['nodes']:,} nodes, {rd['edges']:,} edges, {rd['total_km']} km; "
              f"{rd['share_edges_with_maxspeed_tag']:.0%} of edges carry a maxspeed tag; {rd['bridge_edges']} bridge edges",
              f"- Roads named in the plan present in OSM: {rd['plan_roads_present']}",
              "", "## Plan locations: can open data find them?", "",
              f"Required for M0: {fac['required_found']}/{fac['required_total']} found inside the analysis area.",
              "", "'Found' means at least one building- or feature-level candidate inside the analysis area; a hit that "
              "only resolves a street does not count.",
              "", "| Location | Kind | Found | Feature-level candidates | Distinct places | Methods |", "|---|---|---|---|---|---|"]
    for row in fac["summary"]:
        found = "yes" if row["found"] else ("STREET ONLY" if row["street_level_only"] else "NO")
        lines.append(f"| {row['name']} | {row['kind']} | {found} | "
                     f"{row['candidates_feature_level']} | {row['distinct_places']} | {', '.join(row['methods'])} |")
    lines += ["", "Candidates are not decisions: a human confirms each location in the verification workbench (M3).",
              "", "## Source access log", ""]
    for entry in manifest.access_log[-10:]:
        lines.append(f"- {entry['at']} {entry['source']} {'reachable' if entry['reachable'] else 'UNREACHABLE'}: {entry['detail']}")
    lines += ["", "Map data (c) OpenStreetMap contributors, ODbL."]
    return "\n".join(lines) + "\n"
