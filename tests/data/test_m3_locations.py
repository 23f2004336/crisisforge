"""Location suggestions against the real Leon Valley data (skipped if M0 data is not fetched).

These pin the behaviour reported for M3: an address in the plan finds the OSM feature carrying that address, a partial
name match says which words are missing, and a church the plan names is not swapped for a different church."""

import geopandas as gpd
import pytest

from crisisforge_core.config import LEON_VALLEY
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.review import locate

pytestmark = pytest.mark.data
GPKG = gpkg_path(LEON_VALLEY)


@pytest.fixture(scope="module")
def areas():
    if not GPKG.exists():
        pytest.skip("no processed GeoPackage: run scripts/fetch_data.py")
    area = gpd.read_file(GPKG, layer="analysis_area").to_crs(4326).union_all()
    city = gpd.read_file(GPKG, layer="city_boundary").to_crs(4326).union_all()
    return area, city


def find(areas, subject, places=()):
    return locate.candidates({"subject": subject, "places": list(places)}, GPKG, *areas)


def test_fire_station_is_found_by_its_printed_address(areas):
    [best, *_] = find(areas, "Leon Valley Fire Station", ["6300 El Verde Rd"])
    assert best["method"] == "osm_address" and best["score"] == 1.0 and best["inside_city"]


def test_partial_school_name_lists_the_missing_word(areas):
    found = [c for c in find(areas, "Pat Neff Middle School") if c["method"] == "osm_name"]
    assert found and found[0]["missing_words"] == ["pat"]


def test_named_baptist_church_is_not_matched_to_another_church(areas):
    assert find(areas, "St. John's Baptist Church") == []


def test_every_suggestion_is_inside_the_analysis_area(areas):
    for subject in ["John Marshall High School", "Leon Valley City Hall", "Leon Valley Police Department"]:
        assert all(c["inside_analysis_area"] for c in find(areas, subject)), subject
