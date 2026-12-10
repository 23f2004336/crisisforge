"""The network checks on the real Leon Valley plan and road network, using a throwaway copy of the database.

Like the M5 data test, assumptions are verified and places located in the copy only. The plan's flood-safe route
(p.18) is traced through the intersections where the red route on the plan's map turns: Evers Road at Poss Road,
Wurzbach Road, Babcock Road, Eckhert Road, then Bluebird to the school. That tracing is this test's reading of the
drawing; in real use a reviewer traces and confirms it in the workbench.
"""

import sqlite3

import pytest
import yaml
from pyproj import Transformer

from crisisforge_core.checks import engine
from crisisforge_core.checks.schema import canonical_json
from crisisforge_core.config import MANIFEST_PATH, PROCESSED_DIR
from crisisforge_core.network import match
from crisisforge_core.network.graph import RoadNetwork

from test_m5_checks import GPKG, KW, PID, REAL_DB, copy  # noqa: F401 - the shared throwaway copy fixture

pytestmark = pytest.mark.data
RED_ROUTE = [(-98.614625, 29.501785), (-98.599739, 29.490215), (-98.584086, 29.504372), (-98.595008, 29.517598),
             (-98.60458, 29.518956), (-98.620892, 29.514969), (-98.616146, 29.513488)]


@pytest.fixture(scope="module")
def traced(copy):  # noqa: F811
    sha = yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8"))["datasets"]["osm_roads_drive"]["sha256"]
    net = RoadNetwork.from_gpkg(GPKG, "EPSG:32614", sha)
    res = match.match(net, RED_ROUTE, Transformer.from_crs("EPSG:4326", "EPSG:32614", always_xy=True),
                      Transformer.from_crs("EPSG:32614", "EPSG:4326", always_xy=True))
    match.save(copy, PID, 86, "evacuation_route", RED_ROUTE, res, "Test Reviewer")
    copy.execute("INSERT OR REPLACE INTO reviews VALUES (87, 'verified', NULL, NULL, NULL, 'Test Reviewer', '2026-01-01')")
    copy.execute("UPDATE assumptions SET status = 'HUMAN_VERIFIED' WHERE assumption_id = 87")
    copy.commit()
    return res


@pytest.fixture(scope="module")
def run(copy, traced):  # noqa: F811
    r = engine.execute(copy, PID, "fema_1pct", None, created_by="Test", **KW)
    return r, {f["key"]: f for f in engine.get_run(copy, r["run_id"])["findings"]}


def test_the_traced_route_follows_the_plans_streets(traced):
    for street in ("Evers Road", "Wurzbach Road", "Babcock Road", "Eckhert Road"):
        assert street in traced["streets"]
    assert 9000 < traced["length_m"] < 10500


def test_the_flood_safe_route_crosses_the_fema_zone(run):
    f = run[1]["C2:a86"]
    assert f["verdict"] == "uses flooded roads" and f["severity"] == "high"
    flooded = next(m["value"] for m in f["evidence"]["measurements"] if m["name"] == "flooded streets")
    assert "Evers Road" in flooded
    assert f["source_assumptions"][0]["page"] == 18


def test_the_floodplain_facilities_lose_their_roads(run):
    for key in ("C4:a79", "C4:a80"):
        assert run[1][key]["verdict"] == "cut off" and run[1][key]["robustness"]["status"] == "stable"


def test_residents_and_stated_timing(run):
    assert run[1]["C5:residents"]["verdict"] == "cut off"
    t = run[1]["C5:timing:a86:a87"]
    assert t["verdict"] == "exceeds stated time" and "5 min" in t["headline"]


def test_network_findings_are_byte_identical_on_rerun(copy, run):  # noqa: F811
    r1, _ = run
    ctx, cfg = engine.build_context(copy, PID, "fema_1pct", None, **KW)
    run_id, findings = engine.evaluate(ctx, cfg)
    assert run_id == r1["run_id"] and engine.findings_sha256(findings) == r1["findings_sha256"]
    assert all(canonical_json(f) for f in findings)


def test_the_real_database_has_no_routes(copy):  # noqa: F811
    real = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    has = real.execute("SELECT 1 FROM sqlite_master WHERE name = 'routes'").fetchone()
    assert has is None or real.execute("SELECT COUNT(*) FROM routes").fetchone()[0] == 0
    real.close()
