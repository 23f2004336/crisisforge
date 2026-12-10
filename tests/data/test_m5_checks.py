"""The engine on the real Leon Valley plan and data, using a throwaway copy of the database.

The real database is opened read-only and copied; a fixed set of assumptions is verified and the shelters and
facilities are placed at their top OSM candidate in the copy only. These tests pin the demo findings the M5 report
describes, and that re-running gives byte-identical findings.
"""

import json
import re
import sqlite3

import geopandas as gpd
import pytest

from crisisforge_core.checks import engine
from crisisforge_core.checks.schema import Finding, canonical_json
from crisisforge_core.config import DATA_DIR, DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.ingest import store
from crisisforge_core.review import actions, locate

pytestmark = pytest.mark.data
REAL_DB = DATA_DIR / "db" / "crisisforge.sqlite"
PID = "8da3da70fbda"
GPKG = gpkg_path(DEFAULT_AOI)
VERIFY = [6, 7, 8, 12, 13, 16, 18, 19, 20, 21, 23, 28, 33, 44, 48, 49, 53, 54, 58, 63, 64, 65, 66, 69, 75, 79, 80,
          81, 82, 83, 85, 86, 88, 89]
PLACE = [18, 19, 79, 80]


@pytest.fixture(scope="module")
def copy(tmp_path_factory):
    if not REAL_DB.exists():
        pytest.skip("no plan database")
    src = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    if src.execute("SELECT COUNT(*) FROM assumptions WHERE plan_id = ?", (PID,)).fetchone()[0] < 89:
        pytest.skip("the Leon Valley plan has not been extracted")
    path = tmp_path_factory.mktemp("m5") / "copy.sqlite"
    dst = sqlite3.connect(path)
    src.backup(dst)
    src.close()
    dst.close()
    conn = store.connect(path)
    area = gpd.read_file(GPKG, layer="analysis_area").geometry.iloc[0]
    city = gpd.read_file(GPKG, layer="city_boundary").geometry.iloc[0]
    for i in VERIFY:
        actions.review(conn, PID, i, decision="verified", reviewer="Test Reviewer")
    for i in PLACE:
        row = dict(conn.execute("SELECT * FROM assumptions WHERE assumption_id = ?", (i,)).fetchone())
        row["places"] = json.loads(row["places_json"])
        best = [c for c in locate.candidates(row, GPKG, area, city) if c["inside_analysis_area"]][0]
        actions.place(conn, PID, i, lon=best["lon"], lat=best["lat"], method="osm_candidate", reviewer="Test Reviewer",
                      area_geom=area, city_geom=city, source_ref=best["source_ref"], label=best["label"])
    yield conn
    conn.close()


KW = dict(gpkg=GPKG, model_dir=PROCESSED_DIR, manifest_path=MANIFEST_PATH)


@pytest.fixture(scope="module")
def fema(copy):
    r = engine.execute(copy, PID, "fema_1pct", None, created_by="Test", **KW)
    return {f["key"]: f for f in engine.get_run(copy, r["run_id"])["findings"]}


def test_facilities_the_plan_lists_as_in_the_floodplain_are_in_the_fema_1pct_zone(fema):
    for key in ("C1:a79", "C1:a80"):
        f = fema[key]
        assert f["verdict"] == "inside" and f["robustness"]["status"] == "stable"
        assert f["source_assumptions"][0]["page"] == 16
    assert fema["C10:command"]["severity"] == "critical"


def test_shelters_are_outside_the_fema_1pct_zone(fema):
    assert fema["C1:a18"]["verdict"] == "outside" and fema["C1:a19"]["verdict"] == "outside"


def test_plan_text_findings(fema):
    assert "C8:conflict:a65:evers" in fema                                    # staging on Evers, Evers closed
    assert fema["C9:test-cadence"]["verdict"] == "gap_92_months"              # 02/10/2016 -> 10/30/2023
    assert "C6:list:flood event notification list" in fema
    assert "C9:ref:notification flow chart" in fema
    assert fema["C3:capacity"]["verdict"] == "no_capacity_stated"


def test_findings_validate_and_evidence_is_in_lon_lat(fema):
    for f in fema.values():
        Finding.model_validate(f)
        for feat in (f["evidence"]["geometry"] or {"features": []})["features"]:
            lon, lat = re.findall(r"-?\d+\.?\d*", json.dumps(feat["geometry"]["coordinates"]))[:2]
            assert -99 < float(lon) < -98 and 29 < float(lat) < 30


def test_rerun_is_byte_identical(copy):
    out = []
    for _ in range(2):
        ctx, cfg = engine.build_context(copy, PID, "fema_1pct", None, **KW)
        out.append([canonical_json(f) for f in engine.evaluate(ctx, cfg)[1]])
    assert out[0] == out[1]


def test_synthetic_findings_say_so(copy):
    r = engine.execute(copy, PID, "synthetic_hand", 3.5, created_by="Test", **KW)
    findings = engine.get_run(copy, r["run_id"])["findings"]
    geo = [f for f in findings if any(i["provenance"] == "SYNTHETIC" for i in f["inputs"])]
    assert geo and all(f["headline"].startswith("SYNTHETIC scenario:") for f in geo)
    assert all(f["confidence"]["level"] == "LOW" for f in geo if f["check_id"] == "C1")


def test_real_database_was_not_touched():
    conn = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    has = conn.execute("SELECT COUNT(*) FROM sqlite_master WHERE name = 'check_runs'").fetchone()[0]
    assert not has or conn.execute("SELECT COUNT(*) FROM check_runs WHERE created_by = 'Test'").fetchone()[0] == 0
