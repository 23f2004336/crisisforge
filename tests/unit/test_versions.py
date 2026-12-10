"""M7: plan versions, amendments, re-runs and the findings diff, on the toy town of test_checks (hand-checked)."""

from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient
from test_checks import PID, TO_LL, X0, Y0, _by_key, world  # noqa: F401  (world is a fixture)

from crisisforge_api.main import create_app
from crisisforge_core.checks import diff, engine
from crisisforge_core.plans import versions
from crisisforge_core.plans.versions import AmendError, Change, NewLocation, Number


def _ll(x, y):
    return TO_LL.transform(X0 + x, Y0 + y)


def _run(world, version_no):
    r = engine.execute(world["conn"], PID, "fema_1pct", None, created_by="Tester", version_no=version_no, **world["kw"])
    return r, engine.get_run(world["conn"], r["run_id"])


def _amend(conn, change, run_id=None, key=None, by="Tester"):
    a = versions.propose(conn, PID, change=change, wording="New plan text.", rationale="Answers the finding.",
                         proposed_by=by, run_id=run_id, finding_key=key)
    return versions.decide(conn, PID, a["amendment_id"], accept=True, reviewer="Tester")


def test_fix_and_rerun_loop_classifies_every_change(world):
    conn = world["conn"]
    v1 = versions.snapshot_review(conn, PID, "Tester")
    assert (v1["version_no"], v1["assumptions"]) == (1, 13)           # 13 verified; #12 is unverified, never copied
    assert versions.snapshot_review(conn, PID, "Tester")["version_no"] == 1   # nothing changed: no new version
    r1, run1 = _run(world, 1)
    assert run1["plan_version"] == 1
    before = _by_key(run1)
    assert before["C5:timing:a13:a14"]["verdict"] == "exceeds stated time"
    assert before["C7:a6"]["verdict"] == "inside hazard"

    # A-1 reword the stated time: the 2.5 min drive now fits -> resolved
    a1 = _amend(conn, Change(action="restate", assumption_id=14, statement="The flood safe route takes 5 minutes.",
                             numbers=[Number(value="5", unit="minutes")]), r1["run_id"], "C5:timing:a13:a14")
    assert (a1["status"], a1["result_version"]) == ("accepted", 2)
    # A-2 move the bus depot west of the zone, onto Main Road
    lon, lat = _ll(600, 520)
    _amend(conn, Change(action="relocate", assumption_id=6, location=NewLocation(lon=lon, lat=lat, label="West lot")))
    # A-3 drop the fire station from the plan -> its findings are "dropped", never "resolved"
    _amend(conn, Change(action="remove", assumption_id=10))
    # A-4 add a second staging area inside the zone -> new problems
    lon, lat = _ll(1100, 900)
    a4 = _amend(conn, Change(action="add", kind="staging_area", subject="East lot", page=4,
                             statement="Stage buses at the east lot.", location=NewLocation(lon=lon, lat=lat, label="East lot")))
    assert a4["result_version"] == 5
    assert [v["version_no"] for v in versions.list_versions(conn, PID)] == [1, 2, 3, 4, 5]
    assert versions.get_version(conn, PID, 1)["records_sha256"] == v1["records_sha256"]   # v1 is untouched

    r5, run5 = _run(world, 5)
    after = _by_key(run5)
    timing = after["C5:timing:a13:a14"]
    assert timing["verdict"] == "fits stated time" and timing["severity"] == "info"
    assert {s["amendment"] for s in timing["source_assumptions"] if s["assumption_id"] == 14} == {"A-1"}
    assert after["C7:a6"]["source_assumptions"][0]["amendment"] == "A-2"

    d = diff.diff_runs(conn, r1["run_id"], r5["run_id"])
    status = {r["key"]: r["status"] for r in d["rows"]}
    assert status["C5:timing:a13:a14"] == "resolved"
    # out of the zone, but it snaps to the fire station's intersection (node 2, 300.7 m): the same hand-computed
    # 2.5 -> 4.7 min detour, so high -> medium: better, not resolved
    assert status["C7:a6"] == "better" and "grows from 2.5 to 4.7 min" in after["C7:a6"]["headline"]
    # the headline names the new site, so "moved" is never mistaken for the plan's original place
    assert ", moved to " in after["C7:a6"]["headline"] and " by A-2 (p." in after["C7:a6"]["headline"]
    assert "moved to" not in _by_key(run1)["C7:a6"]["headline"]
    assert status["C1:a10"] == "dropped" and status["C4:a10"] == "dropped"
    assert status["C7:a100004"] == "new"
    assert all(status[k] == "unchanged" for k in ("C3:capacity", "C9:test-cadence"))
    assert [a["amendment_id"] for a in d["amendments_between"]] == [1, 2, 3, 4]
    assert d["warnings"] == []
    assert sum(d["counts"].values()) == len(d["rows"])

    # reproducible: the same version gives the same run; the review state is a different basis
    assert _run(world, 1)[0] == {**r1, "reused": True}
    assert _run(world, 5)[0]["run_id"] == r5["run_id"]
    assert engine.execute(conn, PID, "fema_1pct", None, created_by="T", **world["kw"])["run_id"] != r1["run_id"]


def test_amendment_rules(world):
    conn = world["conn"]
    with pytest.raises(AmendError, match="has no location"):
        versions.propose(conn, PID, change=Change(action="relocate", assumption_id=14,
                                                  location=NewLocation(lon=0, lat=0, label="x")),
                         wording="w", rationale="r", proposed_by="Tester")
    with pytest.raises(AmendError, match="not in this version"):
        versions.propose(conn, PID, change=Change(action="remove", assumption_id=12), wording="w", rationale="r",
                         proposed_by="Tester")                       # #12 was never verified
    with pytest.raises(AmendError, match="must name the finding"):
        versions.propose(conn, PID, change=Change(action="remove", assumption_id=10), wording="w", rationale="r",
                         proposed_by="Claude via MCP")
    with pytest.raises(ValueError):
        Change(action="restate", assumption_id=14)                   # restate needs a statement
    with pytest.raises(ValueError):
        Change(action="add", statement="x", subject="y", kind="bogus", page=1)
    r1, run1 = _run(world, 1)
    key = "C5:timing:a13:a14"
    fid = next(f"F-{f['number']:02d}" for f in run1["findings"] if f["key"] == key)
    change = Change(action="restate", assumption_id=14, statement="The flood safe route takes 5 minutes.",
                    numbers=[Number(value="5", unit="minutes")])
    with pytest.raises(versions.LintRejected) as e:              # Gate 3 on Claude's rationale
        versions.propose(conn, PID, change=change, wording="It takes 5 minutes.", proposed_by="Claude via MCP",
                         rationale="About 4,200 residents depend on this route.", run_id=r1["run_id"], finding_key=key)
    assert e.value.problems[0]["token"] == "4200"
    ok = versions.propose(conn, PID, change=change, wording="It takes an estimated 5 minutes to drive the route.",
                          rationale=f"Driving it takes 2.5 min but the plan allows 2 min [{fid}]; 5 minutes leaves room.",
                          proposed_by="Claude via MCP", run_id=r1["run_id"], finding_key=key)
    other = versions.propose(conn, PID, change=Change(action="remove", assumption_id=14), wording="w", rationale="r",
                             proposed_by="Tester")                   # also changes #14: conflicts once ok is accepted
    unrelated = versions.propose(conn, PID, change=Change(action="remove", assumption_id=10), wording="w",
                                 rationale="r", proposed_by="Tester")
    with pytest.raises(AmendError, match="only a person"):
        versions.decide(conn, PID, ok["amendment_id"], accept=True, reviewer="Claude")
    versions.decide(conn, PID, ok["amendment_id"], accept=True, reviewer="Tester")
    with pytest.raises(AmendError, match="already accepted"):
        versions.decide(conn, PID, ok["amendment_id"], accept=False, reviewer="Tester")
    with pytest.raises(AmendError, match="has changed since"):   # #14 was amended meanwhile: no silent override
        versions.decide(conn, PID, other["amendment_id"], accept=True, reviewer="Tester")
    assert versions.decide(conn, PID, other["amendment_id"], accept=False, reviewer="Tester")["status"] == "rejected"
    late = versions.decide(conn, PID, unrelated["amendment_id"], accept=True, reviewer="Tester")
    assert late["result_version"] == 3                               # v2 (#14 reworded) + #10 removed
    recs = {r["id"]: r for r in versions.get_version(conn, PID, 3)["records"]}
    assert 10 not in recs and recs[14]["amendment"] == "A-1"
    for sql in ("UPDATE plan_versions SET note = 'x'", "DELETE FROM plan_versions", "DELETE FROM amendments",
                "UPDATE amendments SET wording = 'x'"):
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(sql)
    actions = [r[0] for r in conn.execute("SELECT action FROM audit_log WHERE action LIKE 'amendment.%' OR "
                                          "action LIKE 'version.%' ORDER BY rowid")]
    assert actions == ["version.snapshot", "amendment.propose", "amendment.propose", "amendment.propose",
                       "amendment.accept", "amendment.reject", "amendment.accept"]


def test_snapshot_reapplies_accepted_amendments(world):
    conn = world["conn"]
    versions.snapshot_review(conn, PID, "Tester")
    _amend(conn, Change(action="remove", assumption_id=10))
    conn.execute("UPDATE reviews SET corrected_statement = 'The shelter manager runs both shelters.' "
                 "WHERE assumption_id = 2")                          # a later review correction
    conn.commit()
    v3 = versions.snapshot_review(conn, PID, "Tester")
    assert v3["version_no"] == 3
    recs = {r["id"]: r for r in versions.get_version(conn, PID, 3)["records"]}
    assert 10 not in recs and recs[2]["statement"] == "The shelter manager runs both shelters."


def test_amend_and_narrative_routes(world):
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    assert client.post(f"/plans/{PID}/versions/snapshot", json={"created_by": "Claude"}).status_code == 422
    assert client.post(f"/plans/{PID}/versions/snapshot", json={"created_by": "Tester"}).json()["version_no"] == 1
    r1 = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester", "version": 1}).json()
    assert r1["plan_version"] == 1
    lon, lat = _ll(600, 520)
    body = {"change": {"action": "relocate", "assumption_id": 6, "location": {"lon": lon, "lat": lat, "label": "West lot"}},
            "wording": "Stage buses at the west lot.", "rationale": "Out of the zone.", "proposed_by": "Tester"}
    far = {**body, "change": {**body["change"], "location": {"lon": lon + 1, "lat": lat, "label": "far"}}}
    assert client.post(f"/plans/{PID}/amendments", json=far).status_code == 422          # outside the analysis area
    claude = {**body, "proposed_by": "Claude via MCP", "run_id": r1["run_id"], "finding_key": "C7:a6"}
    r = client.post(f"/plans/{PID}/amendments", json=claude)
    assert r.status_code == 422 and "cannot propose coordinates" in r.text
    a = client.post(f"/plans/{PID}/amendments", json=body)
    assert a.status_code == 201
    aid = a.json()["amendment_id"]
    assert client.post(f"/plans/{PID}/amendments/{aid}/decision", json={"accept": True, "reviewer": "Claude"}).status_code == 422
    assert client.post(f"/plans/{PID}/amendments/{aid}/decision",
                       json={"accept": True, "reviewer": "Tester"}).json()["result_version"] == 2
    assert client.get(f"/plans/{PID}/versions").json()["count"] == 2
    r2 = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester", "version": 2}).json()
    d = client.get(f"/runs/{r1['run_id']}/diff/{r2['run_id']}").json()
    assert {r["key"]: r["status"] for r in d["rows"]}["C7:a6"] == "better"
    assert client.get(f"/runs/{r1['run_id']}/diff/nope").status_code == 404
    assert client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "T", "version": 9}).status_code == 422

    run1 = client.get(f"/runs/{r1['run_id']}").json()
    f = next(x for x in run1["findings"] if x["key"] == "C5:timing:a13:a14")
    fid = f"F-{f['number']:02d}"
    bad = client.post(f"/runs/{r1['run_id']}/narratives", json={"author": "Claude via MCP",
                                                              "text": f"About 4,200 residents are affected [{fid}]."})
    assert bad.status_code == 422 and bad.json()["status"] == "rejected"
    good = client.post(f"/runs/{r1['run_id']}/narratives", json={
        "author": "Claude via MCP", "text": f"Driving the traced route takes 2.5 min, but the plan allows 2 min [{fid}]."})
    assert good.status_code == 201, good.text
    listed = client.get(f"/runs/{r1['run_id']}/narratives").json()["narratives"]
    assert [n["status"] for n in listed] == ["accepted", "rejected"] and listed[0]["ai_written"]
    with pytest.raises(sqlite3.DatabaseError):
        world["conn"].execute("UPDATE narratives SET status = 'accepted'")
