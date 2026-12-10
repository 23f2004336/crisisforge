"""The built Leon Valley HAND model (skipped until scripts/build_hand.py has run).

These pin what the M4 report claims: the files are the ones the metadata hashes, the fit to FEMA is reported as numbers,
the elevation-derived drainage lines up with the mapped creeks, and the map image agrees with the acreage figures."""

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from PIL import Image

from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR
from crisisforge_core.data.manifest import Manifest
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.scenario import fema, model

pytestmark = pytest.mark.data
PATHS = model.ModelPaths.for_area(PROCESSED_DIR, DEFAULT_AOI.area_id)
GPKG = gpkg_path(DEFAULT_AOI)


@pytest.fixture(scope="module")
def built():
    m = model.load(PATHS)
    if m is None:
        pytest.skip("HAND model not built: run scripts/build_hand.py")
    with rasterio.open(PATHS.tif) as src:
        return m, src.read(1), src.transform, src.crs


def test_files_match_their_recorded_hashes_and_inputs(built):
    m, *_ = built
    assert model.sha256_file(PATHS.tif) == m.meta["outputs"]["hand_tif_sha256"]
    assert model.sha256_file(PATHS.png) == m.meta["outputs"]["display_png_sha256"]
    manifest = Manifest.load(MANIFEST_PATH, DEFAULT_AOI.area_id)
    assert m.meta["inputs"]["dem_3dep_sha256"] == manifest.records["dem_3dep"].sha256
    assert manifest.records["hand_model"].provenance == "SYNTHETIC"


def test_fit_to_fema_is_reported_as_numbers(built):
    best = built[0].meta["fit_to_fema_1pct"]["best"]
    assert 0 < best["csi"] < 1 and 0 < best["stage_m"] < built[0].meta["params"]["stage_max_m"]
    assert "not an independent validation" in built[0].meta["fit_to_fema_1pct"]["caveat"]


def line_values(hand, transform, crs, lines):
    from rasterio.features import rasterize

    mask = rasterize(((g, 1) for g in lines.to_crs(crs).geometry), out_shape=hand.shape, transform=transform,
                     all_touched=True, fill=0, dtype="uint8").astype(bool)
    return hand[mask & np.isfinite(hand)]


@pytest.mark.parametrize("creek", ["Huebner Creek", "Zarzamora Creek"])
def test_mapped_creeks_run_along_the_bottom_of_the_drainage(built, creek):
    _, hand, transform, crs = built
    ww = gpd.read_file(GPKG, layer="waterways")
    values = line_values(hand, transform, crs, ww[ww["name"] == creek])
    assert values.size > 500
    assert np.median(values) < 0.5          # the creek is at (almost) zero height above drainage


def test_fema_floodway_sits_low_on_the_hand_surface(built):
    m, hand, transform, crs = built
    flood = gpd.read_file(GPKG, layer="flood_zones")
    floodway = flood[flood.apply(fema.zone_class, axis=1) == "floodway"]
    from rasterio.features import rasterize

    mask = rasterize(((g, 1) for g in floodway.to_crs(crs).geometry), out_shape=hand.shape, transform=transform,
                     fill=0, dtype="uint8").astype(bool)
    values = hand[mask & np.isfinite(hand)]
    assert values.size > 1000 and np.median(values) < m.meta["fit_to_fema_1pct"]["best"]["stage_m"]


def test_nearly_all_of_the_city_has_a_value(built):
    assert built[0].meta["quality"]["undetermined_share_city"] < 0.01


def test_map_image_agrees_with_the_acreage_curve(built):
    m, *_ = built
    code = np.array(Image.open(PATHS.png))
    px_m2 = m.meta["params"]["display_resolution_m"] ** 2
    for row in m.meta["area_curve"][::10]:
        k = round(row["stage_m"] / 0.05)
        acres = float(((code <= k) & (code <= 250)).sum()) * px_m2 / model.SQM_PER_ACRE
        assert acres == pytest.approx(row["analysis_area_acres"], rel=0.03, abs=2), row["stage_m"]
