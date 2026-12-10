"""Unit tests that need no downloaded data: geometry guard rails and text matching."""

import geopandas as gpd
import numpy as np
import pytest
from shapely.geometry import box

from crisisforge_core.data.candidates import name_matches, normalise, normalise_street, split_address
from crisisforge_core.data.manifest import DatasetRecord, _plain
from crisisforge_core.geo import CRSError, area_acres, require_projected, sq_m_to_acres, to_measure_crs

UTM14N = "EPSG:32614"


def test_measuring_in_degrees_is_refused():
    with pytest.raises(CRSError):
        require_projected("EPSG:4326")


def test_projected_metre_crs_is_accepted():
    assert require_projected(UTM14N).is_projected


def test_missing_crs_is_refused_not_guessed():
    with pytest.raises(CRSError):
        to_measure_crs(gpd.GeoDataFrame(geometry=[box(0, 0, 1, 1)]), UTM14N)


def test_acre_conversion_is_exact():
    assert sq_m_to_acres(4046.8564224) == pytest.approx(1.0, abs=1e-12)


def test_known_square_has_known_area():
    """A 200 m x 100 m rectangle = 20,000 m^2 = 4.9421 acres, measured after a round trip through lon/lat."""
    rect = gpd.GeoDataFrame(geometry=[box(540000, 3260000, 540200, 3260100)], crs=UTM14N).to_crs("EPSG:4326")
    assert area_acres(rect, UTM14N) == pytest.approx(20000 / 4046.8564224, rel=1e-6)


def test_overlapping_polygons_are_counted_once():
    two = gpd.GeoDataFrame(geometry=[box(0, 0, 100, 100), box(50, 0, 150, 100)], crs=UTM14N)
    assert area_acres(two, UTM14N) == pytest.approx(15000 / 4046.8564224, rel=1e-9)


def test_empty_layer_has_zero_area():
    assert area_acres(gpd.GeoDataFrame(geometry=[], crs=UTM14N), UTM14N) == 0.0


@pytest.mark.parametrize("value", [None, float("nan"), np.nan, 3.5])
def test_normalise_handles_missing_values(value):
    """OSM names missing from a DataFrame arrive as NaN (a float); this crashed the first M0 run."""
    assert normalise(value) == ""


def test_normalise_collapses_case_punctuation_and_curly_apostrophes():
    assert normalise("  St.  John’s  BAPTIST Church ") == "st john's baptist church"


def test_street_abbreviations_are_expanded():
    assert normalise_street("El Verde Rd") == normalise_street("El Verde Road")


def test_address_split():
    assert split_address("8000 Lobo Lane") == ("8000", "lobo lane")
    with pytest.raises(ValueError):
        split_address("Evers Road")


PAT_NEFF = {"name_patterns": ["pat neff", "neff middle"]}
ST_JOHNS = {"name_patterns": ["st. john", "st john"], "name_must_also_contain": ["baptist"]}


def test_osm_name_without_first_name_still_matches_pat_neff():
    assert name_matches("Neff Middle School", PAT_NEFF)


def test_methodist_church_is_not_the_baptist_church():
    """A different denomination must not be accepted as the plan's shelter."""
    assert not name_matches("St. John's United Methodist Church", ST_JOHNS)
    assert name_matches("St. John's Baptist Church", ST_JOHNS)


def test_unknown_provenance_tier_is_rejected():
    with pytest.raises(ValueError):
        DatasetRecord(key="k", title="t", provenance="TRUST_ME", publisher="p", source_url="u",
                      licence="l", path="p", sha256="0", retrieved_at="now")


def test_manifest_serialisation_converts_numpy_values():
    out = _plain({"a": np.float64(1.5), "b": (np.int64(2), 3), "c": np.array([1, 2])})
    assert out == {"a": 1.5, "b": [2, 3], "c": [1, 2]}
    assert type(out["a"]) is float
