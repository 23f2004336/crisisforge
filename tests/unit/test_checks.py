"""Verification engine on a toy town whose answers are known by construction.

Toy town (UTM 14N, metres from the origin): a 2 km square city; a FEMA 1% corridor x = 1000..1200 running north-south,
with a 0.2% strip x = 1200..1300 beside it. A school building x = 1150..1250 sits half in the 1% corridor; the city hall
is fully inside it; the fire station is far away. Census: the eastern block (x = 1000..2000, 500 people) has a fifth of
its area in the corridor, so 100 people are at risk.

Road network (two-way, 10 m/s everywhere, so a 1 km road takes 100 s). Main Road (y = 500) crosses the corridor at
grade; Bridge Street (y = 1700) crosses it on a bridge; West, North and East Streets join them in a ring. Evers Road
runs inside the corridor. Dry Lane is an island that is not connected to anything.

        W2(300,1700) --North St 650-- N(950,1700) ==Bridge St 300== E2(1250,1700)
            |                                                            |
       West St 1200                                                East St 650
            |                                                            |
            |                                                       S(1250,1050)  <- Half School's intersection
            |                                                            |
            |                                                       East St 550
            |                                                            |
  A(0,500) -- W1(300,500) --650-- P(950,500) -150- X(1100,500) -150- E1(1250,500) --750-- B(2000,500)
                                                   | Evers Rd (400 m each way, inside the corridor)

Fire station -> W1, City Hall -> N, Half School -> S. With the corridor's roads cut, W1 -> S goes round the ring by the
bridge: 280 s instead of 150 s (a detour); with the bridge closed too there is no route at all.
"""

import json
import sqlite3

import geopandas as gpd
import pytest
import yaml
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError
from pyproj import Transformer
from shapely.geometry import LineString, Point, box

from crisisforge_api.main import create_app
from crisisforge_core.checks import confidence, engine, robustness
from crisisforge_core.checks.common import exposure
from crisisforge_core.checks.hazard import Hazard
from crisisforge_core.checks.schema import Finding, InputRecord, Level, SourceAssumption, Trial, canonical_json
from crisisforge_core.ingest import store

CRS = "EPSG:32614"
X0, Y0 = 537000.0, 3260000.0
TO_LL = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
PID = "toyplan00001"
NOW = "2026-01-01T00:00:00+00:00"

PAGES = {
    1: "Toy Flood Plan\nVersion 1",
    2: ("1.1 Roles, Responsibilities, and Authorities\nFlood Coordinator: The Flood Coordinator leads the response.\n"
        "Shelter Manager: runs the shelters.\n1.2 Preparedness\nAn annual test of the plan is required.\n"
        "Confirm the contact information is current on the Flood Event Notification List."),
    3: "Yellow\nMinor Stage Flood Event\nClose roads; Evers Road.",
    4: "Red\nMajor Stage Flood Event\nStage buses at the depot on Evers.\nGo to Notification Flow Chart\n"
       "Shelter Manager – 210-555-0100",
    5: "Shelters: Half School is primary. The route goes to Half Schol. The flood safe route takes 2 minutes.",
    6: "9.0 Annual Test Log\nDate Evaluator\n01/15/2015 one\n03/01/2020 two\n02/01/2021 three",
    7: "Toy Fire Station – 1 Main Road\nToy City Hall – 2 Main Road\nUnverified Shelter is also used.",
}

# id, page, kind, subject, quote, places, verified, location (x, y offsets in metres) or None
ASSUMPTIONS = [
    (1, 2, "communication", "Flood Coordinator", "The Flood Coordinator leads the response.", [], True, None),
    (2, 2, "communication", "Shelter Manager", "Shelter Manager: runs the shelters.", [], True, None),
    (3, 2, "timing", "Annual plan test", "An annual test of the plan is required.", [], True, None),
    (4, 2, "communication", "Notification list current",
     "Confirm the contact information is current on the Flood Event Notification List.", [], True, None),
    (5, 3, "road_closure", "Close Evers Road", "Close roads; Evers Road.", ["Evers Road"], True, None),
    (6, 4, "staging_area", "Depot on Evers", "Stage buses at the depot on Evers.", ["depot on Evers"], True, (1100, 280)),
    (7, 4, "communication", "Notification flow chart", "Go to Notification Flow Chart", [], True, None),
    (8, 5, "shelter", "Half School", "Half School is primary.", ["Half School"], True, (1200, 1050)),
    (9, 5, "shelter", "Half Schol", "The route goes to Half Schol.", ["Half Schol"], True, None),
    (10, 7, "critical_facility", "Toy Fire Station", "Toy Fire Station – 1 Main Road", [], True, (320, 320)),
    (11, 7, "critical_facility", "Toy City Hall", "Toy City Hall – 2 Main Road", [], True, (1070, 1520)),
    (12, 7, "shelter", "Unverified Shelter", "Unverified Shelter is also used.", [], False, (1100, 1100)),
    (13, 5, "evacuation_route", "Flood safe route", "The route goes to Half Schol.", [], True, None),
    (14, 5, "timing", "Route takes 2 minutes", "The flood safe route takes 2 minutes.", [], True, None),
]
N_FINDINGS = 18
NUMBERS = {14: [{"value": "2", "unit": "minutes"}]}
# the reviewer's tracing of route 13: W1 -> P -> X -> E1 -> S along Main Road and East Street (200 m in the corridor)
ROUTE_13 = ["2-3-0", "3-4-0", "4-5-0", "5-12-0"]


def _write_world(d):
    gpkg = d / "toy.gpkg"
    city = box(X0, Y0, X0 + 2000, Y0 + 2000)
    gpd.GeoDataFrame({"NAME": ["Toy"]}, geometry=[city], crs=CRS).to_file(gpkg, layer="city_boundary")
    gpd.GeoDataFrame({"area_id": ["toy"]}, geometry=[city.buffer(500)], crs=CRS).to_file(gpkg, layer="analysis_area")
    gpd.GeoDataFrame(
        {"FLD_ZONE": ["AE", "X"], "ZONE_SUBTY": [None, "0.2 PCT ANNUAL CHANCE FLOOD HAZARD"], "SFHA_TF": ["T", "F"]},
        geometry=[box(X0 + 1000, Y0, X0 + 1200, Y0 + 2000), box(X0 + 1200, Y0, X0 + 1300, Y0 + 2000)],
        crs=CRS).to_file(gpkg, layer="flood_zones")
    gpd.GeoDataFrame({"POP100": [1000, 500]}, geometry=[box(X0, Y0, X0 + 1000, Y0 + 2000),
                                                       box(X0 + 1000, Y0, X0 + 2000, Y0 + 2000)],
                     crs=CRS).to_file(gpkg, layer="census_blocks_2020")
    gpd.GeoDataFrame({"osm_ref": ["way/1", "way/2", "way/3"], "building": ["school", "fire_station", "townhall"]},
                     geometry=[box(X0 + 1150, Y0 + 1000, X0 + 1250, Y0 + 1100),
                               box(X0 + 300, Y0 + 300, X0 + 340, Y0 + 340),
                               box(X0 + 1050, Y0 + 1500, X0 + 1090, Y0 + 1540)], crs=CRS).to_file(gpkg, layer="buildings")
    gpd.GeoDataFrame({"osm_ref": ["way/9"]}, geometry=[box(X0 + 1, Y0 + 1, X0 + 2, Y0 + 2)],
                     crs=CRS).to_file(gpkg, layer="osm_features_polygons")
    _write_roads(gpkg)
    rec = lambda tier: {"provenance": tier, "sha256": tier.lower() * 2, "publisher": "toy", "source_url": "toy",  # noqa: E731
                        "licence": "test", "retrieved_at": NOW}
    manifest = d / "manifest.yaml"
    manifest.write_text(yaml.safe_dump({"area_id": "toy", "datasets": {
        "flood_zones": rec("AUTHORITATIVE_MIRROR"), "census_blocks_2020": rec("AUTHORITATIVE"),
        "city_boundary": rec("AUTHORITATIVE"), "osm_roads_drive": rec("COMMUNITY"), "osm_basemap": rec("COMMUNITY"),
        "osm_features": rec("COMMUNITY")}}), encoding="utf-8")
    return gpkg, manifest


NODES = {1: (0, 500), 2: (300, 500), 3: (950, 500), 4: (1100, 500), 5: (1250, 500), 6: (2000, 500), 7: (1100, 100),
         8: (1100, 900), 9: (300, 1700), 10: (950, 1700), 11: (1250, 1700), 12: (1250, 1050), 13: (100, 1800),
         14: (500, 1800)}
ROADS = [  # u, v, name, bridge
    (1, 2, "Main Road", None), (2, 3, "Main Road", None), (3, 4, "Main Road", None), (4, 5, "Main Road", None),
    (5, 6, "Main Road", None), (4, 7, "Evers Road", None), (4, 8, "Evers Road", None), (2, 9, "West Street", None),
    (9, 10, "North Street", None), (10, 11, "Bridge Street", "yes"), (5, 12, "East Street", None),
    (12, 11, "East Street", None), (13, 14, "Dry Lane", None)]


def _write_roads(gpkg):
    rows, geoms = [], []
    for u, v, name, bridge in ROADS:
        for a, b in ((u, v), (v, u)):           # every road is two-way
            line = LineString([(X0 + NODES[a][0], Y0 + NODES[a][1]), (X0 + NODES[b][0], Y0 + NODES[b][1])])
            rows.append({"u": a, "v": b, "key": 0, "name": name, "bridge": bridge, "highway": "residential",
                         "length": line.length, "travel_time": line.length / 10.0, "oneway": False})
            geoms.append(line)
    gpd.GeoDataFrame(rows, geometry=geoms, crs=CRS).to_file(gpkg, layer="roads_edges")
    gpd.GeoDataFrame({"osmid": list(NODES)}, geometry=[Point(X0 + x, Y0 + y) for x, y in NODES.values()],
                     crs=CRS).to_file(gpkg, layer="roads_nodes")


def _write_db(path):
    conn = store.connect(path)
    conn.execute("INSERT INTO plans VALUES (?,?,?,?,?,?,?,?,?)",
                 (PID, "ab" * 32, "Toy Flood Plan", None, "toy.pdf", "toy.pdf", len(PAGES), "test", NOW))
    for p, text in PAGES.items():
        conn.execute("INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                     (PID, p, 612, 792, 0, len(text.split()), len(text), 0, 0, "text", text))
    for aid, page, kind, subject, quote, places, verified, loc in ASSUMPTIONS:
        conn.execute("INSERT INTO assumptions (assumption_id, plan_id, page_no, kind, subject, statement, quote, "
                     "quote_key, start_word, end_word, match_count, places_json, numbers_json, checks_json, status, "
                     "source, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (aid, PID, page, kind, subject, f"The plan says: {quote}", quote, quote.lower(), 0, 1, 1,
                      json.dumps(places), json.dumps(NUMBERS.get(aid, [])), "[]",
                      "HUMAN_VERIFIED" if verified else "AI_EXTRACTED", "test", NOW))
        if verified:
            conn.execute("INSERT INTO reviews VALUES (?,?,?,?,?,?,?)", (aid, "verified", None, None, None, "Tester", NOW))
        if loc:
            lon, lat = TO_LL.transform(X0 + loc[0], Y0 + loc[1])
            conn.execute("INSERT INTO locations VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                         (aid, lon, lat, "osm_candidate", None, subject, 1, 1, None, "Tester", NOW))
    conn.execute("INSERT INTO routes VALUES (?,?,?,?,?,?,?,?,?,?)",
                 (13, "[]", json.dumps(ROUTE_13), json.dumps(["Main Road", "East Street"]), 1500.0, 150.0,
                  "community" * 2, None, "Tester", NOW))
    conn.commit()
    return conn


@pytest.fixture()
def world(tmp_path):
    gpkg, manifest = _write_world(tmp_path)
    conn = _write_db(tmp_path / "db.sqlite")
    kw = dict(gpkg=gpkg, model_dir=tmp_path / "no_model", manifest_path=manifest)
    yield {"conn": conn, "kw": kw, "dir": tmp_path}
    conn.close()


def _run(world, kind="fema_1pct"):
    r = engine.execute(world["conn"], PID, kind, None, created_by="Tester", **world["kw"])
    return r, engine.get_run(world["conn"], r["run_id"])


def _by_key(run):
    return {f["key"]: f for f in run["findings"]}


def _measure(f, name):
    return next(x["value"] for x in f["evidence"]["measurements"] if x["name"] == name)


# ---- golden results ------------------------------------------------------------------------------------------

def test_square_shelter_half_inside_a_square_zone_is_50_percent(world):
    f = _by_key(_run(world)[1])["C1:a8"]
    assert f["verdict"] == "inside" and f["severity"] == "critical"
    assert _measure(f, "share of footprint inside hazard") == pytest.approx(50.0, abs=0.01)
    assert _measure(f, "footprint area inside hazard") == pytest.approx(5000.0, abs=0.5)
    assert f["robustness"]["status"] == "stable"          # 50 m deep inside: no 15 m / 10 m nudge changes it


def test_other_facilities_and_the_0_2_percent_scenario(world):
    fema = _by_key(_run(world)[1])
    assert fema["C1:a11"]["verdict"] == "inside" and fema["C1:a11"]["severity"] == "high"
    assert fema["C1:a10"]["verdict"] == "outside" and _measure(fema["C1:a10"], "distance from footprint to hazard edge") == pytest.approx(660.0, abs=0.01)
    wide = _by_key(_run(world, "fema_0_2pct")[1])
    assert _measure(wide["C1:a8"], "share of footprint inside hazard") == pytest.approx(100.0, abs=0.01)


def test_population_at_risk_by_areal_weighting(world):
    f = _by_key(_run(world)[1])["C3:capacity"]
    assert f["verdict"] == "no_capacity_stated" and f["severity"] == "high"
    assert _measure(f, "residents in the hazard area inside the city (areal-weighted 2020 Census)") == 100
    assert _measure(f, "residents of the city (same method, for scale)") == 1500
    assert "USER-ASSUMED" in json.dumps(f["evidence"]["measurements"])


def test_command_facilities(world):
    f = _by_key(_run(world)[1])["C10:command"]
    assert f["verdict"] == "exposed: Toy City Hall" and f["severity"] == "high"


def test_contacts_roles_and_lists(world):
    keys = _by_key(_run(world)[1])
    assert "C6:role:flood coordinator" in keys          # duties, but no phone/email under that title
    assert "C6:role:shelter manager" not in keys       # listed with a number on p.4
    lst = keys["C6:list:flood event notification list"]
    assert lst["severity"] == "high" and "210-555" not in json.dumps(keys)   # numbers are never copied


def test_closures(world):
    keys = _by_key(_run(world)[1])
    c = keys["C8:conflict:a6:evers"]
    assert c["severity"] == "high" and "Minor stage" in c["headline"] and "Major stage" in c["headline"]
    u = keys["C8:unlisted"]
    assert u["verdict"] == "missing: Main Road"
    assert _measure(u, "Evers Road: length in hazard") == pytest.approx(800.0, abs=0.01)
    assert _measure(u, "Main Road: length in hazard") == pytest.approx(200.0, abs=0.01)
    assert _measure(u, "roads touching the hazard only on bridges (needs local knowledge)") == "Bridge Street"


def test_document_integrity(world):
    keys = _by_key(_run(world)[1])
    gap = keys["C9:test-cadence"]
    assert gap["verdict"] == "gap_61_months" and "5 years 1 month" in gap["headline"]
    assert "C9:ref:notification flow chart" in keys
    assert "C9:name:half schol|half school" in keys


def test_route_uses_flooded_roads(world):
    f = _by_key(_run(world)[1])["C2:a13"]
    assert f["verdict"] == "uses flooded roads" and f["severity"] == "high"
    assert _measure(f, "route length inside the hazard (flooded segments)") == pytest.approx(200.0, abs=0.01)
    assert _measure(f, "flooded streets") == "Main Road"
    assert _measure(f, "start → end, quickest drive on the baseline network") == 2.5        # 1500 m at 10 m/s
    assert _measure(f, "start → end, quickest drive with flooded roads removed") == 4.7    # 2800 m round by the bridge
    assert f["robustness"]["status"] == "stable"
    assert any("traced by hand" in r for r in f["confidence"]["reasons"])


def test_facility_detour_and_bridge_dependence(world):
    keys = _by_key(_run(world)[1])
    fire = keys["C4:a10"]
    assert fire["verdict"] == "detour" and fire["severity"] == "medium"
    assert _measure(fire, "drive to Half School: baseline / flooded") == "2.5 / 4.7"
    assert _measure(fire, "drive from Half School: baseline / flooded") == "2.5 / 4.7"
    assert _measure(fire, "verdict if those bridges are closed") == "cut off"    # never silently assumed open
    assert _measure(fire, "bridges crossing the hazard (kept open in the main result)") == "Bridge Street"
    assert any("bridges" in r for r in fire["confidence"]["reasons"])
    assert fire["robustness"]["status"] == "stable"
    hall = keys["C4:a11"]                                     # its way to the school is over the bridge: 95 s either way
    assert hall["verdict"] == "reachable" and _measure(hall, "drive to Half School: baseline / flooded") == "1.6 / 1.6"
    assert _measure(hall, "verdict if those bridges are closed") == "cut off"


def test_evacuation_times_and_stated_timing(world):
    keys = _by_key(_run(world)[1])
    res = keys["C5:residents"]
    assert res["verdict"] == "no material change"
    assert _measure(res, "residents in the hazard area inside the city (areal-weighted 2020 Census)") == 100
    timing = keys["C5:timing:a13:a14"]
    assert timing["verdict"] == "exceeds stated time" and "2.5 min" in timing["headline"] and "2 min" in timing["headline"]


def test_staging_area_in_the_hazard(world):
    f = _by_key(_run(world)[1])["C7:a6"]
    assert f["verdict"] == "inside hazard" and f["severity"] == "high"
    assert _measure(f, "plan stage that activates it (read from the page)") == "major"
    assert _measure(f, "road access verdict (C4 method)") == "cut off"   # its nearest intersection is on Evers Road


# ---- rules -----------------------------------------------------------------------------------------------------

def test_every_finding_has_all_three_keys_and_validates(world):
    run = _run(world)[1]
    assert len(run["findings"]) == N_FINDINGS
    for f in run["findings"]:
        Finding.model_validate(f)
        assert f["source_assumptions"] and all(s["status"] == "HUMAN_VERIFIED" for s in f["source_assumptions"])
        assert f["evidence"]["measurements"] and f["method"]["summary"] and f["check_version"]
        assert f["inputs"] and f["confidence"]["reasons"] and f["limitations"] and f["reproduce"]["command"]


def test_unverified_assumptions_never_reach_a_check(world):
    run = _run(world)[1]
    assert "Unverified Shelter" not in json.dumps(run)
    assert all(s["assumption_id"] != 12 for f in run["findings"] for s in f["source_assumptions"])


def test_rerun_is_byte_identical_and_stored_once(world):
    r1, run1 = _run(world)
    r2, run2 = _run(world)
    assert r2["reused"] and r1["run_id"] == r2["run_id"] and run1["findings"] == run2["findings"]
    ctx_a, cfg = engine.build_context(world["conn"], PID, "fema_1pct", None, **world["kw"])
    ctx_b, _ = engine.build_context(world["conn"], PID, "fema_1pct", None, **world["kw"])
    a, b = engine.evaluate(ctx_a, cfg), engine.evaluate(ctx_b, cfg)
    assert [canonical_json(f) for f in a[1]] == [canonical_json(f) for f in b[1]]
    assert engine.findings_sha256(a[1]) == r1["findings_sha256"]


def test_a_changed_input_gives_a_new_run(world):
    r1, _ = _run(world)
    world["conn"].execute("UPDATE locations SET lon = lon + 0.001 WHERE assumption_id = 10")
    world["conn"].commit()
    r2, _ = _run(world)
    assert r2["run_id"] != r1["run_id"] and not r2["reused"]


def test_runs_and_findings_are_immutable(world):
    _run(world)
    for sql in ("UPDATE findings SET severity = 'info'", "DELETE FROM findings", "DELETE FROM check_runs"):
        with pytest.raises(sqlite3.DatabaseError):
            world["conn"].execute(sql)


def test_skipped_assumptions_are_reported(world):
    r, _ = _run(world)
    assert {"check_id": "C1", "assumption_id": 9, "subject": "Half Schol",
            "reason": "verified, but no location has been placed for it"} in r["skipped"]
    assert r["not_yet_implemented"] == {}


def test_http_routes(world):
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    r = client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "Tester"})
    assert r.status_code == 200, r.text
    run = client.get(f"/runs/{r.json()['run_id']}").json()
    assert run["n_findings"] == N_FINDINGS and run["scenario"]["kind"] == "fema_1pct"
    assert client.get(f"/plans/{PID}/runs").json()["count"] == 1
    assert client.post(f"/plans/{PID}/runs", json={"kind": "synthetic_hand", "stage_m": 1.0,
                                                   "created_by": "Tester"}).status_code == 422   # no model built
    assert client.post(f"/plans/{PID}/runs", json={"kind": "bogus", "created_by": "Tester"}).status_code == 422
    assert client.post("/plans/nope/runs", json={"kind": "fema_1pct", "created_by": "Tester"}).status_code == 404
    assert client.post(f"/plans/{PID}/runs", json={"kind": "fema_1pct", "created_by": "T", "findings": []}).status_code == 422
    assert client.get("/runs/nope").status_code == 404


def test_route_and_road_status_routes(world):
    client = TestClient(create_app(db_path=world["dir"] / "db.sqlite", gpkg=world["kw"]["gpkg"],
                                   model_dir=world["kw"]["model_dir"], manifest_path=world["kw"]["manifest_path"],
                                   frontend_dir=None))
    base = f"/plans/{PID}/assumptions/13/route"
    wps = [list(TO_LL.transform(X0 + x, Y0 + y)) for x, y in ((300, 500), (1250, 500), (1250, 1050))]
    preview = client.post(f"{base}/match", json={"waypoints": wps})
    assert preview.status_code == 200, preview.text
    assert preview.json()["streets"] == ["Main Road", "East Street"] and preview.json()["length_m"] == pytest.approx(1500.0)
    # a client can never hand in a path: only waypoints, and the server recomputes the roads between them
    assert client.put(base, json={"waypoints": wps, "reviewer": "Ann", "edges": ["1-2-0"]}).status_code == 422
    assert client.put(base, json={"waypoints": wps, "reviewer": ""}).status_code == 422
    assert client.post(f"/plans/{PID}/assumptions/8/route/match", json={"waypoints": wps}).status_code == 422  # a shelter
    saved = client.put(base, json={"waypoints": wps, "reviewer": "Ann"}).json()["route"]
    assert saved["edges"] == ROUTE_13 and saved["current_network"] and saved["reviewer"] == "Ann"
    roads = client.get("/map/road-status", params={"kind": "fema_1pct"}).json()
    assert roads["crisisforge"]["flooded"] == 8 and roads["crisisforge"]["hazard_bridges"] == 2   # both directions


# ---- schema, confidence and robustness properties --------------------------------------------------------------

def test_a_finding_cannot_cite_an_unverified_assumption():
    with pytest.raises(ValidationError):
        SourceAssumption(assumption_id=1, page=1, quote="q", statement="s", status="AI_EXTRACTED", reviewer="x")


TIERS = list(confidence.TIER_LEVEL)


def _inp(tier, n=0):
    return InputRecord(layer=f"layer{n}", provenance=tier, source="s", licence="l", sha256="0" * 64)


@given(st.lists(st.sampled_from(TIERS), min_size=1, max_size=5), st.sampled_from(TIERS),
       st.lists(st.text(min_size=1, max_size=5), max_size=3), st.booleans())
def test_confidence_never_rises_with_a_weaker_input_or_a_downgrade(tiers, extra, downgrades, sensitive):
    base = [_inp(t, i) for i, t in enumerate(tiers)]
    rob = robustness.summarise("a", [Trial(perturbation="p", verdict="b" if sensitive else "a")])
    order = confidence.ORDER.index
    c0 = confidence.assess(base, [])
    assert c0.level == min((confidence.TIER_LEVEL[t] for t in tiers), key=order)
    assert order(confidence.assess(base + [_inp(extra, 99)], []).level) <= order(c0.level)
    c1 = confidence.assess(base, downgrades, rob)
    assert order(c1.level) <= order(c0.level)
    expected = max(0, order(c0.level) - len(downgrades) - int(sensitive))
    assert c1.level == confidence.ORDER[expected] and c1.reasons[-1] == f"result: {c1.level.value}"


def test_synthetic_or_user_assumed_inputs_give_low():
    assert confidence.assess([_inp("AUTHORITATIVE"), _inp("SYNTHETIC", 1)], []).level == Level.LOW
    assert confidence.assess([_inp("USER_ASSUMED")], []).level == Level.LOW


EDGE = box(0, -1000, 1000, 1000)     # hazard: everything east of x = 0
SHIFT, BUF = 15.0, 10.0


def _robust(x_west_edge, size):
    hz = Hazard("fema_1pct", EDGE, CRS)
    variants = {"+": hz.buffered(BUF), "-": hz.buffered(-BUF)}
    probe = box(x_west_edge, 0, x_west_edge + size, size)
    verdict = lambda g, h: exposure(g, h, 0.0)  # noqa: E731
    return robustness.perturb(verdict(probe, hz), verdict, probe, hz, variants, SHIFT)


@settings(max_examples=60, deadline=None)
@given(st.floats(min_value=-500, max_value=500, allow_nan=False), st.floats(min_value=1, max_value=100))
def test_robustness_flips_only_near_the_hazard_edge(x, size):
    """A verdict can only change when the footprint is within shift + buffer of the edge; a footprint that is outside
    but within the buffer distance always flips under the outward buffer."""
    r = _robust(x, size)
    east = x + size                                  # footprint spans [x, east]; hazard edge at 0
    far = east < -(SHIFT + BUF) - 0.01 or x > SHIFT + BUF + 0.01
    if far:
        assert r.status == robustness.STABLE
    if -BUF + 0.01 < east < -0.01:
        assert r.status == robustness.SENSITIVE
        assert any(t.perturbation == "+" and t.verdict == "inside" for t in r.trials)
