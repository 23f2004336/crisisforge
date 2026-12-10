"""Scenario model end to end on a small synthetic area: build, raster-vector alignment, determinism, store, API."""

import json
import sqlite3

import geopandas as gpd
import numpy as np
import pytest
import rasterio
from fastapi.testclient import TestClient
from PIL import Image
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.geometry import LineString, box

from crisisforge_api.main import create_app
from crisisforge_core.ingest import store as ingest_store
from crisisforge_core.scenario import model
from crisisforge_core.scenario import store as scenarios

X0, Y_TOP, CELL, NR, NC, MID = 537000.0, 3263000.0, 2.0, 80, 101, 50
CRS = "EPSG:32614"
TO_LL = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
XC = X0 + (MID + 0.5) * CELL                       # x of the channel's centre line


def cell_centre(r, c):
    return X0 + (c + 0.5) * CELL, Y_TOP - (r + 0.5) * CELL


@pytest.fixture(scope="module")
def area(tmp_path_factory):
    d = tmp_path_factory.mktemp("area")
    r, c = np.mgrid[0:NR, 0:NC]
    dem = (230 + np.abs(c - MID) * 0.2 + (NR - 1 - r) * 0.01).astype(np.float32)  # valley draining south
    dem_path = d / "dem.tif"
    with rasterio.open(dem_path, "w", driver="GTiff", height=NR, width=NC, count=1, dtype="float32", crs=CRS,
                       transform=from_origin(X0, Y_TOP, CELL, CELL), nodata=-9999) as dst:
        dst.write(dem, 1)
    gpkg = d / "area.gpkg"
    x1, y_bottom = X0 + NC * CELL, Y_TOP - NR * CELL
    gpd.GeoDataFrame(geometry=[box(X0 + 4, y_bottom + 4, x1 - 4, Y_TOP - 4)], crs=CRS).to_file(gpkg, layer="analysis_area")
    gpd.GeoDataFrame({"NAME": ["Toy"]}, geometry=[box(X0 + 40, y_bottom + 40, x1 - 40, Y_TOP - 20)], crs=CRS).to_file(gpkg, layer="city_boundary")
    corridor = box(XC - 10, y_bottom, XC + 10, Y_TOP)        # FEMA-like zone 10 m either side of the channel
    gpd.GeoDataFrame({"FLD_ZONE": ["AE", "X"], "ZONE_SUBTY": [None, "AREA OF MINIMAL FLOOD HAZARD"], "SFHA_TF": ["T", "F"]},
                     geometry=[corridor, box(X0, y_bottom, X0 + 20, Y_TOP)], crs=CRS).to_file(gpkg, layer="flood_zones")
    gpd.GeoDataFrame({"name": ["Toy Creek"], "waterway": ["stream"], "intermittent": [None], "tunnel": [None]},
                     geometry=[LineString([(XC, Y_TOP), (XC, y_bottom)])], crs=CRS).to_file(gpkg, layer="waterways")
    params = model.HandParams(stream_threshold_km2=0.0002, channel_min_area_km2=0.0, display_resolution_m=2.0,
                              stage_max_m=5.0, sensitivity_thresholds_km2=(0.0002, 0.001))
    paths = model.ModelPaths.for_area(d / "model", "toy")
    meta = model.build(dem_path, gpkg, paths, {"dem_3dep_sha256": "toy"}, params, log=lambda *_: None)
    return {"dir": d, "gpkg": gpkg, "dem": dem_path, "paths": paths, "meta": meta, "params": params, "dem_array": dem}


def test_build_writes_labelled_hashed_outputs_on_the_dem_grid(area):
    meta, paths = area["meta"], area["paths"]
    assert meta["provenance"] == "SYNTHETIC" and "not a forecast" in meta["label"].lower()
    assert meta["outputs"]["hand_tif_sha256"] == model.sha256_file(paths.tif)
    assert meta["outputs"]["display_png_sha256"] == model.sha256_file(paths.png)
    with rasterio.open(paths.tif) as t, rasterio.open(area["dem"]) as d:
        assert (t.transform, t.crs, t.shape) == (d.transform, d.crs, d.shape)
        assert t.tags()["CRISISFORGE_PROVENANCE"] == "SYNTHETIC"


def test_fit_finds_the_stage_that_matches_the_zone(area):
    best = area["meta"]["fit_to_fema_1pct"]["best"]
    # the zone reaches 10 m from the channel; the valley rises 0.2 m per 2 m cell, so about 1 m above the channel
    assert 0.8 <= best["stage_m"] <= 1.3 and best["csi"] > 0.8
    assert len(area["meta"]["fit_to_fema_1pct"]["sensitivity"]) == 2


def test_flooded_area_never_shrinks_as_the_stage_rises(area):
    acres = [r["analysis_area_acres"] for r in area["meta"]["area_curve"]]
    assert acres == sorted(acres) and acres[-1] > acres[0]


def test_rebuilding_gives_byte_identical_files(area, tmp_path):
    again = model.ModelPaths.for_area(tmp_path, "toy")
    meta2 = model.build(area["dem"], area["gpkg"], again, {"dem_3dep_sha256": "toy"}, area["params"], log=lambda *_: None)
    assert meta2["outputs"] == area["meta"]["outputs"]
    assert json.dumps(meta2["area_curve"]) == json.dumps(area["meta"]["area_curve"])


# --- raster-vector alignment -----------------------------------------------------------------------------------

def test_rasterised_zone_has_the_vector_zone_area(area):
    zone = gpd.read_file(area["gpkg"], layer="flood_zones").iloc[[0]]
    with rasterio.open(area["dem"]) as d:
        mask = model._mask(zone, d.shape, d.transform, d.crs)
    assert abs(mask.sum() * CELL * CELL - zone.to_crs(CRS).area.iloc[0]) / zone.to_crs(CRS).area.iloc[0] < 0.02


def test_point_lookup_hits_the_right_cell(area):
    m = model.load(area["paths"])
    for r, c in [(40, MID), (40, MID + 10), (30, MID - 20)]:
        lon, lat = TO_LL.transform(*cell_centre(r, c))
        expected = abs(c - MID) * 0.2
        assert m.hand_at(lon, lat) == pytest.approx(expected, abs=0.25), (r, c)
    outside_lon, outside_lat = TO_LL.transform(X0 - 500, Y_TOP + 500)
    assert m.hand_at(outside_lon, outside_lat) is None


def test_map_image_pixels_sit_over_the_cells_they_encode(area):
    """Every display pixel decodes to the HAND of the DEM cell under the same ground point (to within one cell)."""
    meta = area["meta"]
    code = np.array(Image.open(area["paths"].png))
    assert code.shape == (meta["display"]["height"], meta["display"]["width"])
    t = rasterio.Affine(*meta["display"]["transform"])
    to_merc = Transformer.from_crs(CRS, "EPSG:3857", always_xy=True)
    with rasterio.open(area["paths"].tif) as src:
        hand = src.read(1)
    diffs = []
    for r in range(25, 70, 3):
        for c in range(10, NC - 10, 4):
            if not np.isfinite(hand[r, c]):
                continue
            px, py = to_merc.transform(*cell_centre(r, c))
            row, col = rasterio.transform.rowcol(t, px, py)
            diffs.append(int(code[row, col]) - int(np.ceil((hand[r, c] - 1e-6) / 0.05)))
    diffs = np.abs(diffs)
    assert len(diffs) > 100
    assert np.median(diffs) == 0 and diffs.max() <= 4     # one 2 m cell of 0.2 m slope is 4 codes
    outside = to_merc.transform(X0 + 1, Y_TOP - 1)          # corner cell, outside the inset analysis area
    assert code[rasterio.transform.rowcol(t, *outside)] == model.ENCODING["outside"]


def test_display_corners_enclose_the_grid(area):
    (w, n), (e, _), (_, s), _ = area["meta"]["display"]["coordinates"]
    for x, y in [(X0, Y_TOP), (X0 + NC * CELL, Y_TOP - NR * CELL)]:
        lon, lat = TO_LL.transform(x, y)
        assert w - 1e-6 <= lon <= e + 1e-6 and s - 1e-6 <= lat <= n + 1e-6


# --- saved scenarios ---------------------------------------------------------------------------------------------

@pytest.fixture()
def db(tmp_path):
    conn = ingest_store.connect(tmp_path / "s.sqlite")
    yield conn
    conn.close()


def test_scenarios_are_content_addressed_and_immutable(db, area):
    meta = area["meta"]
    a = scenarios.save(db, "synthetic_hand", "toy", created_by="A", stage_m=1.0, hand_meta=meta)
    b = scenarios.save(db, "synthetic_hand", "toy", created_by="B", stage_m=1.0, hand_meta=meta)
    c = scenarios.save(db, "synthetic_hand", "toy", created_by="A", stage_m=1.5, hand_meta=meta)
    f = scenarios.save(db, "fema_1pct", "toy", created_by="A", flood_sha256="abc")
    assert a["scenario_id"] == b["scenario_id"] and b["created_by"] == "A"      # first save wins; same id
    assert c["scenario_id"] != a["scenario_id"] and a["provenance"] == "SYNTHETIC" and f["provenance"] == "AUTHORITATIVE"
    assert a["config"]["inputs"]["hand_tif_sha256"] == meta["outputs"]["hand_tif_sha256"]
    assert len(scenarios.list_all(db, "toy")) == 3
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.execute("UPDATE scenarios SET created_by = 'x'")
    with pytest.raises(sqlite3.DatabaseError, match="immutable"):
        db.execute("DELETE FROM scenarios")


@pytest.mark.parametrize("kwargs,message", [
    ({"kind": "flood_forecast", "created_by": "A"}, "kind must be"),
    ({"kind": "synthetic_hand", "created_by": "A", "stage_m": 1.03}, "multiple of 0.05"),
    ({"kind": "synthetic_hand", "created_by": "A", "stage_m": 99.0}, "between 0 and"),
    ({"kind": "synthetic_hand", "created_by": "A"}, "needs stage_m"),
    ({"kind": "fema_1pct", "created_by": "A", "stage_m": 1.0, "flood_sha256": "x"}, "no stage"),
    ({"kind": "fema_1pct", "created_by": " "}, "created_by is required"),
])
def test_invalid_scenarios_are_refused(db, area, kwargs, message):
    kind = kwargs.pop("kind")
    with pytest.raises(scenarios.ScenarioError, match=message):
        scenarios.save(db, kind, "toy", hand_meta=area["meta"], **kwargs)


def test_synthetic_scenario_needs_a_built_model(db):
    with pytest.raises(scenarios.ScenarioError, match="not built"):
        scenarios.save(db, "synthetic_hand", "toy", created_by="A", stage_m=1.0, hand_meta=None)


# --- HTTP ---------------------------------------------------------------------------------------------------------

def client_for(tmp_path, area, model_dir):
    import shutil

    # the API names model files after the area of interest; copy the toy model under that name
    from crisisforge_core.config import DEFAULT_AOI

    target = model.ModelPaths.for_area(model_dir, DEFAULT_AOI.area_id)
    if model_dir.name == "with_model":
        model_dir.mkdir(exist_ok=True)
        for src, dst in [(area["paths"].tif, target.tif), (area["paths"].png, target.png), (area["paths"].meta, target.meta)]:
            shutil.copy(src, dst)
    app = create_app(db_path=tmp_path / "a.sqlite", plan_dir=tmp_path / "plans", cache_dir=tmp_path / "cache",
                     gpkg=area["gpkg"], geocoder_factory=None, frontend_dir=None, model_dir=model_dir)
    return TestClient(app)


def test_http_hand_model_and_saved_scenarios(tmp_path, area):
    c = client_for(tmp_path, area, tmp_path / "with_model")
    meta = c.get("/scenarios/hand").json()
    assert meta["provenance"] == "SYNTHETIC" and meta["fit_to_fema_1pct"]["best"]["csi"] > 0.8
    png = c.get("/scenarios/hand/display.png")
    assert png.status_code == 200 and png.headers["content-type"] == "image/png"
    lon, lat = TO_LL.transform(*cell_centre(40, MID + 10))
    at = c.get("/scenarios/hand/at", params={"lon": lon, "lat": lat}).json()
    assert at["hand_m"] == pytest.approx(2.0, abs=0.25) and at["provenance"] == "SYNTHETIC"
    fema = c.get("/scenarios/fema/summary").json()
    assert fema["scenarios"]["fema_1pct"]["city_acres"] > 0 and fema["provenance"] == "AUTHORITATIVE"
    saved = c.post("/scenarios", json={"kind": "synthetic_hand", "stage_m": 1.0, "created_by": "A"}).json()
    assert saved["kind"] == "synthetic_hand" and len(saved["scenario_id"]) == 16
    assert c.post("/scenarios", json={"kind": "synthetic_hand", "stage_m": 1.01, "created_by": "A"}).status_code == 422
    assert c.post("/scenarios", json={"kind": "fema_1pct", "created_by": "A", "x": 1}).status_code == 422
    assert [s["scenario_id"] for s in c.get("/scenarios").json()["scenarios"]] == [saved["scenario_id"]]
    assert c.get("/map/layers/waterways").json()["features"][0]["properties"]["name"] == "Toy Creek"
    assert c.get("/map/layers/buildings").status_code == 404     # not in this area's data


def test_http_without_a_model_explains_how_to_build_it(tmp_path, area):
    c = client_for(tmp_path, area, tmp_path / "empty")
    r = c.get("/scenarios/hand")
    assert r.status_code == 503 and "build_hand.py" in r.json()["detail"]
    assert c.post("/scenarios", json={"kind": "synthetic_hand", "stage_m": 1.0, "created_by": "A"}).status_code == 422
