"""Human review: the rules, the append-only audit log, location placement and the candidate matcher."""

import sqlite3

import geopandas as gpd
import pytest
from fastapi.testclient import TestClient
from shapely.geometry import Point, box

from crisisforge_api.main import create_app
from crisisforge_core.assumptions import gates, queries
from crisisforge_core.ingest import store
from crisisforge_core.review import actions, locate

PID_PAGES = [[(72, 700, "Pat Neff Middle School and St. John's Baptist Church are the primary shelters."),
              (72, 680, "Fire Station 6300 El Verde Rd. is a critical facility."),
              (72, 660, "Close roads; Poss Road and Evers Road.")]]
AREA = box(-98.70, 29.45, -98.60, 29.55)     # analysis area
CITY = box(-98.68, 29.47, -98.62, 29.53)     # city inside it
INSIDE_CITY, INSIDE_AREA_ONLY, OUTSIDE = (-98.65, 29.50), (-98.605, 29.46), (-98.50, 29.50)


@pytest.fixture()
def gpkg(tmp_path):
    path = tmp_path / "area.gpkg"
    gpd.GeoDataFrame(geometry=[AREA], crs=4326).to_file(path, layer="analysis_area")
    gpd.GeoDataFrame({"NAME": ["Testville"]}, geometry=[CITY], crs=4326).to_file(path, layer="city_boundary")
    gpd.GeoDataFrame({
        "name": ["Neff Middle School", "St. John's United Methodist Church", "Freedom Baptist Church",
                 "Leon Valley Fire Department", "Faraway School"],
        "amenity": ["school", "place_of_worship", "place_of_worship", "fire_station", "school"],
        "addr:housenumber": [None, None, None, "6300", None],
        "addr:street": [None, None, None, "El Verde Road", None],
        "osm_ref": ["way/1", "way/2", "way/3", "node/4", "way/5"],
    }, geometry=[Point(-98.65, 29.50), Point(-98.64, 29.49), Point(-98.63, 29.48), Point(-98.66, 29.51),
                 Point(-98.30, 29.30)], crs=4326).to_file(path, layer="osm_features_points")
    gpd.GeoDataFrame({"FLD_ZONE": ["AE"], "ZONE_SUBTY": [None], "SFHA_TF": ["T"]},
                     geometry=[box(-98.66, 29.49, -98.64, 29.51)], crs=4326).to_file(path, layer="flood_zones")
    from shapely.geometry import LineString

    gpd.GeoDataFrame({"name": ["Poss Road"], "highway": ["secondary"], "bridge": [None]},
                     geometry=[LineString([(-98.66, 29.50), (-98.64, 29.50)])], crs=4326).to_file(path, layer="roads_edges")
    return path


@pytest.fixture()
def db(tmp_path, make_pdf):
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(make_pdf(PID_PAGES))
    conn = store.connect(tmp_path / "r.sqlite")
    pid = store.ingest_plan(conn, pdf).plan_id

    def add(**kw):
        base = dict(plan_id=pid, page=1)
        out = gates.submit(conn, {**base, **kw})
        assert out.accepted, out
        return out.assumption_id

    ids = {
        "neff": add(kind="shelter", subject="Pat Neff Middle School", statement="Pat Neff Middle School is a primary shelter.",
                    quote="Pat Neff Middle School and St. John's Baptist Church are the primary shelters",
                    places=["Pat Neff Middle School", "St. John's Baptist Church"]),
        "stjohns": add(kind="shelter", subject="St. John's Baptist Church", statement="St. John's Baptist Church is a primary shelter.",
                       quote="Pat Neff Middle School and St. John's Baptist Church are the primary shelters",
                       places=["St. John's Baptist Church"]),
        "fire": add(kind="critical_facility", subject="Leon Valley Fire Station", statement="The fire station is a critical facility.",
                    quote="Fire Station 6300 El Verde Rd. is a critical facility", places=["6300 El Verde Rd"]),
        "closure": add(kind="road_closure", subject="Poss and Evers closed", statement="Poss Road and Evers Road are closed.",
                       quote="Close roads; Poss Road and Evers Road.", places=["Poss Road", "Evers Road"]),
    }
    yield conn, pid, ids
    conn.close()


def get(conn, pid, aid):
    return queries.get_assumption(conn, pid, aid)


# --- review rules ------------------------------------------------------------------------------------------------

def test_verify_records_reviewer_and_status(db):
    conn, pid, ids = db
    actions.review(conn, pid, ids["neff"], decision="verified", reviewer="Analyst A")
    a = get(conn, pid, ids["neff"])
    assert a["status"] == "HUMAN_VERIFIED" and a["review"]["reviewer"] == "Analyst A"


def test_correction_is_stored_beside_the_ai_text_never_over_it(db):
    conn, pid, ids = db
    actions.review(conn, pid, ids["closure"], decision="verified", reviewer="A",
                   corrected_statement="At the minor stage Poss Road and Evers Road are closed.", corrected_kind="road_closure")
    a = get(conn, pid, ids["closure"])
    assert a["statement"] == "Poss Road and Evers Road are closed."          # the AI's text, untouched
    assert a["effective_statement"].startswith("At the minor stage")
    assert a["review"]["corrected_kind"] is None                             # same kind is not a correction


def test_rejecting_requires_a_reason_and_allows_no_correction(db):
    conn, pid, ids = db
    with pytest.raises(actions.ReviewError, match="note is required"):
        actions.review(conn, pid, ids["neff"], decision="rejected", reviewer="A")
    with pytest.raises(actions.ReviewError, match="only be given when verifying"):
        actions.review(conn, pid, ids["neff"], decision="rejected", reviewer="A", note="wrong", corrected_statement="x" * 20)
    actions.review(conn, pid, ids["neff"], decision="rejected", reviewer="A", note="Not what the page says")
    assert get(conn, pid, ids["neff"])["status"] == "HUMAN_REJECTED"


@pytest.mark.parametrize("kwargs,message", [
    ({"decision": "verified", "reviewer": "  "}, "reviewer is required"),
    ({"decision": "maybe", "reviewer": "A"}, "decision must be"),
    ({"decision": "verified", "reviewer": "A", "corrected_kind": "flood_forecast"}, "unknown kind"),
    ({"decision": "verified", "reviewer": "A", "corrected_statement": "Call the chief on 210-555-0142 now."}, "phone"),
    ({"decision": "verified", "reviewer": "A" * 81}, "at most 80"),
])
def test_invalid_reviews_are_refused_and_change_nothing(db, kwargs, message):
    conn, pid, ids = db
    with pytest.raises(actions.ReviewError, match=message):
        actions.review(conn, pid, ids["neff"], **kwargs)
    assert get(conn, pid, ids["neff"])["status"] == "AI_EXTRACTED"
    assert actions.history(conn, pid) == []


def test_reopen_returns_to_ai_extracted_and_history_keeps_both(db):
    conn, pid, ids = db
    with pytest.raises(actions.ReviewError, match="not been reviewed"):
        actions.reopen(conn, pid, ids["neff"], reviewer="A")
    actions.review(conn, pid, ids["neff"], decision="verified", reviewer="A")
    actions.reopen(conn, pid, ids["neff"], reviewer="B", note="second look")
    a = get(conn, pid, ids["neff"])
    assert a["status"] == "AI_EXTRACTED" and a["review"] is None
    assert [e["action"] for e in actions.history(conn, pid, ids["neff"])] == ["review.reopen", "review.verified"]


def test_unknown_assumption(db):
    conn, pid, _ = db
    with pytest.raises(actions.NotFound):
        actions.review(conn, pid, 999, decision="verified", reviewer="A")


# --- audit log ---------------------------------------------------------------------------------------------------

def test_audit_log_cannot_be_edited_or_deleted(db):
    conn, pid, ids = db
    actions.review(conn, pid, ids["neff"], decision="verified", reviewer="A")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("UPDATE audit_log SET actor = 'someone else'")
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        conn.execute("DELETE FROM audit_log")
    assert actions.history(conn, pid)[0]["actor"] == "A"


def test_history_outlives_the_deleted_plan(db):
    conn, pid, ids = db
    actions.review(conn, pid, ids["neff"], decision="verified", reviewer="A")
    conn.execute("DELETE FROM plans WHERE plan_id = ?", (pid,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0] == 0
    assert len(actions.history(conn, pid)) == 1


# --- placement ---------------------------------------------------------------------------------------------------

def test_place_inside_city_then_move_then_remove(db):
    conn, pid, ids = db
    actions.place(conn, pid, ids["fire"], lon=INSIDE_CITY[0], lat=INSIDE_CITY[1], method="osm_candidate",
                  reviewer="A", area_geom=AREA, city_geom=CITY, source_ref="node/4", label="Leon Valley Fire Department")
    loc = get(conn, pid, ids["fire"])["location"]
    assert loc["inside_city"] is True and loc["method"] == "osm_candidate"
    actions.place(conn, pid, ids["fire"], lon=INSIDE_AREA_ONLY[0], lat=INSIDE_AREA_ONLY[1], method="manual",
                  reviewer="A", area_geom=AREA, city_geom=CITY, note="moved to the building entrance")
    assert get(conn, pid, ids["fire"])["location"]["inside_city"] is False
    actions.unplace(conn, pid, ids["fire"], reviewer="A")
    assert get(conn, pid, ids["fire"])["location"] is None
    events = actions.history(conn, pid, ids["fire"])
    assert [e["action"] for e in events] == ["location.remove", "location.place", "location.place"]
    assert events[1]["detail"]["previous"]["method"] == "osm_candidate"


def test_points_outside_the_analysis_area_are_refused(db):
    conn, pid, ids = db
    with pytest.raises(actions.ReviewError, match="outside the analysis area"):
        actions.place(conn, pid, ids["fire"], lon=OUTSIDE[0], lat=OUTSIDE[1], method="manual", reviewer="A",
                      area_geom=AREA, city_geom=CITY)


def test_only_place_like_kinds_can_be_placed_and_corrections_count(db):
    conn, pid, ids = db
    kw = dict(lon=INSIDE_CITY[0], lat=INSIDE_CITY[1], method="manual", reviewer="A", area_geom=AREA, city_geom=CITY)
    with pytest.raises(actions.ReviewError, match="no single location"):
        actions.place(conn, pid, ids["closure"], **kw)
    actions.review(conn, pid, ids["neff"], decision="verified", reviewer="A", corrected_kind="other")
    with pytest.raises(actions.ReviewError, match="no single location"):
        actions.place(conn, pid, ids["neff"], **kw)
    with pytest.raises(actions.ReviewError, match="method must be"):
        actions.place(conn, pid, ids["fire"], **{**kw, "method": "gps"})


def test_summary_counts_only_verified_and_placed_as_ready(db):
    conn, pid, ids = db
    kw = dict(lon=INSIDE_CITY[0], lat=INSIDE_CITY[1], method="manual", reviewer="A", area_geom=AREA, city_geom=CITY)
    actions.place(conn, pid, ids["fire"], **kw)                    # placed but not verified
    actions.review(conn, pid, ids["stjohns"], decision="verified", reviewer="A")  # verified but not placed
    s = actions.summary(conn, pid)
    assert s["ready_for_checks"] == 0 and s["placeable"] == 3 and s["placed"] == 1
    actions.review(conn, pid, ids["fire"], decision="verified", reviewer="A")
    assert actions.summary(conn, pid)["ready_for_checks"] == 1
    actions.review(conn, pid, ids["neff"], decision="rejected", reviewer="A", note="duplicate")
    assert actions.summary(conn, pid)["placeable"] == 2            # rejected ones leave the count


# --- candidate matcher -------------------------------------------------------------------------------------------

def cands(conn, pid, aid, gpkg, geocoder=None):
    return locate.candidates(get(conn, pid, aid), gpkg, AREA, CITY, geocoder=geocoder)


def test_partial_name_match_lists_the_missing_words(db, gpkg):
    conn, pid, ids = db
    [c] = cands(conn, pid, ids["neff"], gpkg)
    assert c["label"] == "Neff Middle School" and c["missing_words"] == ["pat"] and c["method"] == "osm_name"


def test_a_different_church_is_not_offered_for_the_baptist_church(db, gpkg):
    conn, pid, ids = db
    assert cands(conn, pid, ids["stjohns"], gpkg) == []   # neither the Methodist St. John's nor another Baptist church


def test_unrelated_place_in_a_shared_quote_is_not_used(db, gpkg):
    conn, pid, ids = db
    labels = {c["label"] for c in cands(conn, pid, ids["neff"], gpkg)}
    assert "St. John's United Methodist Church" not in labels and "Freedom Baptist Church" not in labels


def test_address_match_and_geocoder_results_are_labelled(db, gpkg):
    conn, pid, ids = db
    calls = []

    def fake_geocoder(street=None, name=None):
        calls.append((street, name))
        return [{"display_name": "El Verde Road", "lon": "-98.655", "lat": "29.505", "category": "highway",
                 "osm_type": "way", "osm_id": 9}]

    found = cands(conn, pid, ids["fire"], gpkg, geocoder=fake_geocoder)
    assert found[0]["method"] == "osm_address" and found[0]["source_ref"] == "node/4"
    assert found[-1]["precision"] == "street"                 # street-only geocoder hits rank last
    assert calls == [("6300 El Verde Rd", None)]
    assert cands(conn, pid, ids["fire"], gpkg)[0]["method"] == "osm_address"  # no geocoder unless asked


def test_words_ignore_case_punctuation_and_filler():
    assert locate.words("The St. John's  BAPTIST Church of Leon Valley") == ["johns", "baptist", "church"]


# --- HTTP --------------------------------------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, make_pdf, gpkg):
    app = create_app(db_path=tmp_path / "h.sqlite", plan_dir=tmp_path / "plans", cache_dir=tmp_path / "cache",
                     gpkg=gpkg, geocoder_factory=None, frontend_dir=None)
    c = TestClient(app)
    pid = c.post("/plans", files={"file": ("p.pdf", make_pdf(PID_PAGES), "application/pdf")}).json()["plan_id"]
    aid = c.post(f"/plans/{pid}/assumptions", json=dict(
        page=1, kind="critical_facility", subject="Leon Valley Fire Station", statement="The fire station is a critical facility.",
        quote="Fire Station 6300 El Verde Rd. is a critical facility", places=["6300 El Verde Rd"])).json()["assumption_id"]
    return c, pid, aid


def test_http_review_place_audit_and_locations(client):
    c, pid, aid = client
    base = f"/plans/{pid}/assumptions/{aid}"
    assert c.post(f"{base}/review", json={"decision": "rejected", "reviewer": "A"}).status_code == 422
    assert c.post(f"{base}/review", json={"decision": "verified", "reviewer": "A", "extra": 1}).status_code == 422
    verified = c.post(f"{base}/review", json={"decision": "verified", "reviewer": "A"}).json()
    assert verified["status"] == "HUMAN_VERIFIED"
    cand = c.get(f"{base}/location-candidates").json()["candidates"][0]
    placed = c.put(f"{base}/location", json={**{k: cand[k] for k in ("lon", "lat", "source_ref", "label")},
                                            "method": "osm_candidate", "reviewer": "A"}).json()
    assert placed["location"]["source_ref"] == "node/4"
    assert c.put(f"{base}/location", json={"lon": OUTSIDE[0], "lat": OUTSIDE[1], "method": "manual", "reviewer": "A"}).status_code == 422
    fc = c.get(f"/plans/{pid}/locations").json()
    assert fc["features"][0]["properties"]["status"] == "HUMAN_VERIFIED"
    assert c.get(f"/plans/{pid}/review/summary").json()["ready_for_checks"] == 1
    assert [e["action"] for e in c.get(f"/plans/{pid}/audit").json()["events"]] == ["location.place", "review.verified"]
    assert c.delete(f"{base}/location", params={"reviewer": "A"}).json()["location"] is None
    assert c.post(f"{base}/reopen", json={"reviewer": "A"}).json()["status"] == "AI_EXTRACTED"
    assert c.get(f"/plans/{pid}/assumptions/999/location-candidates").status_code == 404


def test_http_map_layers_carry_their_provenance_and_zone_class(client):
    c, _, _ = client
    flood = c.get("/map/layers/flood_zones").json()
    assert flood["features"][0]["properties"]["zone_class"] == "1pct"
    assert flood["crisisforge"]["layer"] == "flood_zones"
    assert c.get("/map/layers/roads").json()["features"][0]["properties"]["name"] == "Poss Road"
    assert c.get("/map/layers/secret").status_code == 404


def test_http_feature_search_is_limited_to_the_analysis_area(client):
    c, _, _ = client
    labels = [f["label"] for f in c.get("/map/features", params={"q": "school"}).json()["features"]]
    assert labels == ["Neff Middle School"]                     # "Faraway School" is outside the area
