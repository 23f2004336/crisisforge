"""Milestone-0 acceptance tests against the fetched Leon Valley datasets.

Run `python scripts/fetch_data.py` first. These tests assert what is actually established,
including two documented gaps (see test_known_location_gaps).
"""

import geopandas as gpd
import pyogrio
import pytest

from crisisforge_core.data import validate
from crisisforge_core.data.http import sha256_file
from crisisforge_core.config import DATA_DIR

pytestmark = pytest.mark.data

EXPECTED_LAYERS = {"city_boundary", "analysis_area", "flood_zones", "census_blocks_2020", "roads_edges",
                   "roads_nodes", "osm_features_points", "osm_features_polygons"}
EXPECTED_MANIFEST_KEYS = {"plan_pdf", "city_boundary", "flood_zones", "census_blocks_2020", "dem_3dep",
                          "dem_1m_listing", "osm_roads_drive", "osm_features", "analysis_geopackage"}


def test_every_dataset_is_in_the_manifest_with_a_licence(manifest):
    assert EXPECTED_MANIFEST_KEYS <= set(manifest.records)
    for rec in manifest.records.values():
        assert rec.licence and rec.source_url and rec.publisher


def test_raw_file_hashes_match_the_manifest(manifest):
    result = validate.check_hashes(manifest)
    assert result["status"] == "pass", result


def test_plan_pdf_is_the_21_page_text_plan(manifest):
    from pypdf import PdfReader

    reader = PdfReader(manifest.abs_path("plan_pdf"))
    assert len(reader.pages) == 21
    assert "FLOOD EMERGENCY RESPONSE PLAN" in reader.pages[0].extract_text()
    assert "primary shelters" in reader.pages[4].extract_text()  # p.5


def test_gold_quotes_exist_on_their_cited_pages(manifest, aoi):
    """Every hand-annotated quote must really appear on the page it cites (whitespace/curly quotes normalised)."""
    import re

    import yaml
    from pypdf import PdfReader

    norm = lambda s: re.sub(r"\s+", " ", s.replace("’", "'").replace("‘", "'")).strip().lower()  # noqa: E731
    reader = PdfReader(manifest.abs_path("plan_pdf"))
    gold = yaml.safe_load((DATA_DIR / aoi.gold_facts_file).read_text(encoding="utf-8"))
    cites = [c for loc in gold["locations"] for c in loc["citations"]]
    cites += [{"page": r["page"], "quote": r["quote"]} for r in gold["road_closures"] + gold["siren_trigger_roads"]]
    page_text = {}
    for cite in cites:
        page_text.setdefault(cite["page"], norm(reader.pages[cite["page"] - 1].extract_text()))
        assert norm(cite["quote"]) in page_text[cite["page"]], f"p.{cite['page']}: {cite['quote']!r} not found"


def test_geopackage_has_expected_layers_all_in_wgs84(gpkg):
    layers = {name for name, _ in pyogrio.list_layers(gpkg)}
    assert EXPECTED_LAYERS <= layers
    assert validate.check_storage_crs(gpkg)["status"] == "pass"


def test_floodplain_area_is_not_a_failure_and_city_area_matches_published_share(gpkg, aoi):
    r = validate.check_floodplain_area(gpkg, aoi)
    assert r["status"] in {"pass", "warn"}, r
    # The city says 319 acres is 14.4% of Leon Valley, which implies a city of ~2,215 acres.
    # Our Census boundary must agree, otherwise the comparison is meaningless.
    implied_city_acres = aoi.published_floodplain_acres / 0.144
    assert r["city_area_acres"] == pytest.approx(implied_city_acres, rel=0.02)
    # Regression anchors (values from the 2026-12-09 fetch of the Esri mirror, May 2025 snapshot).
    assert r["computed_sfha_acres_in_city"] == pytest.approx(285.1, abs=1.0)
    assert r["all_mapped_flood_hazard_acres_in_city"] == pytest.approx(321.1, abs=1.0)


def test_floodway_is_inside_the_1pct_area(gpkg, aoi):
    flood = to_m(gpd.read_file(gpkg, layer="flood_zones"), aoi)
    sfha = flood[flood["SFHA_TF"] == "T"].geometry.union_all()
    floodway = flood[flood["ZONE_SUBTY"].astype(str).str.contains("Floodway", na=False)].geometry.union_all()
    assert floodway.difference(sfha).area < 1.0  # m^2


def to_m(gdf, aoi):
    return gdf.to_crs(aoi.measure_crs)


def test_flood_polygons_are_valid(gpkg):
    flood = gpd.read_file(gpkg, layer="flood_zones")
    assert flood.geometry.is_valid.all()
    assert not flood.geometry.is_empty.any()


def test_elevation_covers_the_whole_city_with_plausible_values(manifest, gpkg):
    r = validate.check_dem(manifest, gpkg)
    assert r["status"] == "pass", r
    low, _, high = r["elevation_m_min_median_max"]
    assert 150 < low < high < 400  # San Antonio area, metres above sea level
    assert r["native_1m_tiles_listed"] > 0  # native 1 m lidar DEM exists here


def test_population_estimators_agree_and_blocks_are_present(gpkg, aoi):
    r = validate.check_census(gpkg, aoi)
    assert r["status"] == "pass"
    assert r["pop20_city_area_weighted"] == pytest.approx(r["pop20_city_by_block_point"], rel=0.01)
    assert 5_000 < r["pop20_city_by_block_point"] < 20_000


def test_every_road_named_in_the_plan_exists_in_osm(gpkg, aoi):
    r = validate.check_roads(gpkg, aoi)
    assert all(r["plan_roads_present"].values()), r["plan_roads_present"]


def test_road_network_has_travel_times_and_flags_bridges(gpkg):
    edges = gpd.read_file(gpkg, layer="roads_edges")
    assert edges["travel_time"].notna().all() and (edges["travel_time"] > 0).all()
    assert (edges["bridge"].notna()).sum() > 0  # needed later: bridges are never silently treated as flooded


def test_known_location_gaps(gpkg, aoi):
    """Documents the M0 finding. If open data improves (or the matcher changes) this fails: update it deliberately.

    Not locatable at building level from open data: St. John's Baptist Church (no OSM feature; the only
    'St. John's' church is Methodist) and the Public Works Complex (the geocoder resolves only 'Evers Road').
    These need manual placement in the verification workbench (M3).
    """
    r = validate.check_facilities(gpkg, aoi)
    missing = {row["location_id"] for row in r["summary"] if row["required_for_m0"] and not row["found"]}
    assert missing == {"shelter_st_johns_baptist", "facility_public_works"}
    street_only = {row["location_id"] for row in r["summary"] if row["street_level_only"]}
    assert "facility_public_works" in street_only
    assert r["required_found"] == 7 and r["required_total"] == 9
