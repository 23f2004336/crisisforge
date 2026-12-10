"""The fix-and-re-run loop on the real Leon Valley plan, in a throwaway copy of the database.

Version 1 freezes the copy's verified assumptions (with the DPS office placed and the p.18 route traced, as in the
M6 test). Two amendments follow, written the way Claude would propose them (rationale cites the finding, Gate 3):
  A-1  move the DPS bus staging area to Leon Valley Elementary School (a mapped feature, not coordinates);
  A-2  reword the p.18 route check from 5 to 15 minutes.
A person accepts both. The re-run shows A-2 resolves the timing finding, while A-1 does not resolve the staging
detour: the diff must report that honestly instead of calling the staging finding fixed.
"""

import pytest

from crisisforge_core.checks import diff, engine
from crisisforge_core.narrative import store as narratives
from crisisforge_core.plans import versions
from crisisforge_core.plans.versions import Change, NewLocation, Number
from crisisforge_core.review import actions, locate

from test_m5_checks import GPKG, KW, PID, REAL_DB, copy  # noqa: F401 - the shared throwaway copy fixture
from test_m6_network import traced  # noqa: F401

pytestmark = pytest.mark.data


def _feature(ref):
    feats = locate.features(GPKG)
    row = feats[feats["osm_ref"] == ref].iloc[0]
    return row.geometry.x, row.geometry.y, row["name"]


@pytest.fixture(scope="module")
def loop(copy, traced):  # noqa: F811
    import geopandas as gpd

    area = gpd.read_file(GPKG, layer="analysis_area").geometry.iloc[0]
    city = gpd.read_file(GPKG, layer="city_boundary").geometry.iloc[0]
    lon, lat, label = _feature("relation/20423870")
    actions.place(copy, PID, 64, lon=lon, lat=lat, method="osm_candidate", reviewer="Test Reviewer", area_geom=area,
                  city_geom=city, source_ref="relation/20423870", label=label)
    versions.snapshot_review(copy, PID, "Test Reviewer")
    r1 = engine.execute(copy, PID, "fema_1pct", None, created_by="Test", version_no=1, **KW)
    run1 = engine.get_run(copy, r1["run_id"])
    fid = {f["key"]: f"F-{f['number']:02d}" for f in run1["findings"]}

    lon, lat, label = _feature("way/140065158")
    a1 = versions.propose(copy, PID, change=Change(action="relocate", assumption_id=64, location=NewLocation(
        lon=lon, lat=lat, label=label, source_ref="way/140065158")),
        wording="Request Via Transportation to stage at Leon Valley Elementary School.",
        rationale=f"From the DPS office the trip from Pat Neff Middle School grows from 4.4 to 12.7 min "
                  f"[{fid['C7:a64']}].", proposed_by="Claude via MCP", run_id=r1["run_id"], finding_key="C7:a64")
    versions.decide(copy, PID, a1["amendment_id"], accept=True, reviewer="Test Reviewer")
    a2 = versions.propose(copy, PID, change=Change(action="restate", assumption_id=87, numbers=[Number(value="15", unit="minutes")],
        statement="The plan estimates 15 minutes to verify the route is clear, confirmed open during the Silver stage."),
        wording="It takes an estimated 15 minutes to verify that the route is clear.",
        rationale=f"Driving the traced route takes 9.7 min even at free-flow speed; the plan allows 5 min "
                  f"[{fid['C5:timing:a86:a87']}].", proposed_by="Claude via MCP", run_id=r1["run_id"],
        finding_key="C5:timing:a86:a87")
    versions.decide(copy, PID, a2["amendment_id"], accept=True, reviewer="Test Reviewer")
    r3 = engine.execute(copy, PID, "fema_1pct", None, created_by="Test", version_no=3, **KW)
    return {"r1": r1, "run1": run1, "r3": r3, "d": diff.diff_runs(copy, r1["run_id"], r3["run_id"]), "fid": fid}


def test_each_accepted_amendment_makes_a_version(copy, loop):  # noqa: F811
    vs = versions.list_versions(copy, PID)
    assert [(v["version_no"], v["amendment_id"]) for v in vs] == [(1, None), (2, 1), (3, 2)]
    assert loop["r3"]["plan_version"] == 3


def test_the_diff_reports_what_each_amendment_really_did(loop):
    rows = {r["key"]: r for r in loop["d"]["rows"]}
    timing = rows["C5:timing:a86:a87"]
    assert timing["status"] == "resolved" and timing["after"]["amendments"] == ["A-2"]
    assert "takes 9.7 min, within the 15 min the plan states" in timing["after"]["headline"]
    staging = rows["C7:a64"]
    assert staging["status"] == "unchanged" and staging["after"]["verdict"] == "detour"   # moving it did not fix it
    assert staging["after"]["amendments"] == ["A-1"] and staging["measurements_changed"]
    assert "moved to Leon Valley Elementary School by A-1" in staging["after"]["headline"]
    assert "moved to" not in staging["before"]["headline"]
    others = [r for k, r in rows.items() if k not in ("C5:timing:a86:a87", "C7:a64")]
    assert all(r["status"] == "unchanged" for r in others)
    assert loop["d"]["counts"]["resolved"] == 1 and loop["d"]["warnings"] == []


def test_narratives_pass_or_fail_the_citation_check(copy, loop):  # noqa: F811
    t = loop["fid"]["C5:timing:a86:a87"]
    ok = narratives.submit(copy, loop["r1"]["run_id"], f"Driving the traced 9.6 km route takes 9.7 min, but the "
                           f"plan allows 5 min [{t}]. This is a screening check, not a forecast.", "Claude via MCP")
    assert ok["accepted"], ok["problems"]
    bad = narratives.submit(copy, loop["r1"]["run_id"], f"About 4,200 residents rely on the route [{t}].",
                            "Claude via MCP")
    assert not bad["accepted"] and bad["problems"][0]["token"] == "4200"


def test_the_real_database_has_no_versions(copy):  # noqa: F811
    import sqlite3

    real = sqlite3.connect(f"file:{REAL_DB}?mode=ro", uri=True)
    names = {r[0] for r in real.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    for table in ("plan_versions", "amendments", "narratives"):
        if table in names:
            assert real.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    real.close()
