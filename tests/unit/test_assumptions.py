"""The trust gates: what Claude may submit, and what must be refused."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from crisisforge_api.main import create_app
from crisisforge_core.assumptions import gates, queries
from crisisforge_core.ingest import store

PAGE1 = [(72, 700, "Close roads; Poss Road and Evers Road."), (72, 680, "Request transport within 10 minutes."),
         (72, 660, "Call Chief Smith at 210-555-0142 or chief@example.org.")]
PAGE2 = [(72, 700, "Pat Neff Middle School is the primary shelter."), (72, 680, "Poss Road and Evers Road are closed.")]


class Db(sqlite3.Connection):
    """sqlite3.Connection that can carry the plan id used by the tests."""

    plan_id: str = ""


@pytest.fixture()
def conn(tmp_path, make_pdf):
    pdf = tmp_path / "p.pdf"
    pdf.write_bytes(make_pdf([PAGE1, PAGE2]))
    store.connect(tmp_path / "t.sqlite").close()  # creates the schema
    c = sqlite3.connect(tmp_path / "t.sqlite", factory=Db)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys = ON")
    c.plan_id = store.ingest_plan(c, pdf).plan_id
    yield c
    c.close()


def sub(conn, **over):
    base = dict(plan_id=conn.plan_id, page=1, kind="road_closure", subject="Poss and Evers closed",
                statement="Poss Road and Evers Road are closed at the minor stage.",
                quote="Close roads; Poss Road and Evers Road.", places=["Poss Road", "Evers Road"])
    return gates.submit(conn, {**base, **over})


def test_a_verbatim_quote_is_accepted_and_stored_as_ai_extracted(conn):
    out = sub(conn)
    assert out.accepted and out.status == "accepted"
    [row] = queries.list_assumptions(conn, conn.plan_id)
    assert row["status"] == "AI_EXTRACTED" and row["page"] == 1
    assert row["quote"] == "Close roads; Poss Road and Evers Road."
    assert row["rects"] and 0 < row["rects"][0]["fraction"]["left"] < row["rects"][0]["fraction"]["right"] < 1


def test_the_stored_quote_is_the_pages_own_text_not_claudes_rendering(conn):
    sub(conn, quote="close roads poss road and evers road")
    assert queries.list_assumptions(conn, conn.plan_id)[0]["quote"] == "Close roads; Poss Road and Evers Road."


def test_an_invented_quote_is_rejected_with_a_hint(conn):
    out = sub(conn, quote="Close all roads in the floodplain immediately", places=[])
    assert not out.accepted and (out.gate, out.code) == (2, "QUOTE_NOT_ON_PAGE")
    assert queries.rejection_summary(conn, conn.plan_id) == {"QUOTE_NOT_ON_PAGE": 1}


def test_a_paraphrase_of_a_real_sentence_is_rejected(conn):
    assert sub(conn, quote="Roads are closed: Evers Road and Poss Road.", places=[]).code == "QUOTE_NOT_ON_PAGE"


def test_a_quote_on_the_wrong_page_is_rejected_and_names_the_right_page(conn):
    out = sub(conn, page=2, quote="Close roads; Poss Road and Evers Road.")
    assert out.code == "QUOTE_NOT_ON_PAGE" and "[1]" in out.detail


def test_a_close_but_wrong_quote_gets_the_real_text_as_a_hint(conn):
    out = sub(conn, quote="Close roads; Poss Road and Evers Avenue.", places=[])
    assert out.code == "QUOTE_NOT_ON_PAGE" and "Poss Road and Evers Road" in out.hint


def test_a_place_not_in_the_quote_is_rejected(conn):
    out = sub(conn, places=["Poss Road", "Bandera Road"])
    assert (out.gate, out.code) == (2, "PLACE_NOT_IN_QUOTE") and "Bandera Road" in out.detail


def test_a_number_not_in_the_quote_is_rejected(conn):
    q = "Request transport within 10 minutes."
    ok = sub(conn, kind="timing", subject="Transport request time", statement="Transport must be requested within 10 minutes.",
             quote=q, places=[], numbers=[{"value": "10", "unit": "minutes"}])
    assert ok.accepted
    bad = sub(conn, kind="timing", subject="Transport request time", statement="Transport must be requested within 15 minutes.",
              quote=q, places=[], numbers=[{"value": "15", "unit": "minutes"}])
    assert bad.code == "NUMBER_NOT_IN_QUOTE"


def test_personal_contact_details_cannot_be_restated(conn):
    q = "Call Chief Smith at 210-555-0142 or chief@example.org."
    for text in ("Call the chief at 210-555-0142 for road closures.", "Email chief@example.org to report closures."):
        out = sub(conn, kind="communication", subject="Chief contact", statement=text, quote=q, places=[])
        assert out.code == "PII_IN_STATEMENT"
    ok = sub(conn, kind="communication", subject="Chief is the contact", statement="The plan names the chief as the contact for closures.",
             quote=q, places=[])
    assert ok.accepted  # the quote may contain it (it is the plan's own text); the restatement may not


def test_resubmitting_is_a_duplicate_not_a_second_row(conn):
    first, second = sub(conn), sub(conn)
    assert first.accepted and second.status == "duplicate" and second.assumption_id == first.assumption_id
    assert len(queries.list_assumptions(conn, conn.plan_id)) == 1


def test_the_same_quote_can_support_different_subjects(conn):
    assert sub(conn, subject="Poss Road closed", places=["Poss Road"]).accepted
    assert sub(conn, subject="Evers Road closed", places=["Evers Road"]).accepted


@pytest.mark.parametrize("override,field", [
    ({"kind": "flood_forecast"}, "kind"),
    ({"page": 0}, "page"),
    ({"statement": "short"}, "statement"),
    ({"quote": "two words"}, "quote"),
    ({"checks": ["C99"]}, "checks"),
    ({"unexpected": "x"}, "unexpected"),
    ({"places": ["x"]}, "places"),
])
def test_malformed_submissions_fail_gate_1_with_the_field_named(conn, override, field):
    out = sub(conn, **override)
    assert (out.gate, out.code) == (1, "SCHEMA")
    assert any(e["field"].startswith(field) for e in out.errors), out.errors


def test_missing_required_fields_are_all_reported(conn):
    out = gates.submit(conn, {"plan_id": conn.plan_id})
    assert {e["field"] for e in out.errors} >= {"page", "kind", "subject", "statement", "quote"}


def test_unknown_plan_and_page(conn):
    assert sub(conn, plan_id="nonexistent1").code == "PLAN_NOT_FOUND"
    assert sub(conn, page=9).code == "PAGE_NOT_FOUND"


def test_non_dict_payload_does_not_crash(conn):
    assert gates.submit(conn, ["not", "a", "dict"]).code == "SCHEMA"


def test_repeated_quote_on_a_page_is_flagged(tmp_path, make_pdf):
    pdf = tmp_path / "r.pdf"
    pdf.write_bytes(make_pdf([[(72, 700, "Evers Road is closed."), (72, 680, "Evers Road is closed.")]]))
    c = store.connect(tmp_path / "r.sqlite")
    pid = store.ingest_plan(c, pdf).plan_id
    out = gates.submit(c, dict(plan_id=pid, page=1, kind="road_closure", subject="Evers closed",
                               statement="Evers Road is closed in the plan.", quote="Evers Road is closed."))
    assert out.accepted and "more than once" in out.detail
    assert queries.list_assumptions(c, pid)[0]["quote_occurrences_on_page"] == 2


def test_image_page_rejection_explains_why(tmp_path, make_pdf):
    pdf = tmp_path / "i.pdf"
    pdf.write_bytes(make_pdf([[(72, 700, "Route map caption only here")]]))
    c = store.connect(tmp_path / "i.sqlite")
    pid = store.ingest_plan(c, pdf).plan_id
    c.execute("UPDATE pages SET kind = 'image'")
    out = gates.submit(c, dict(plan_id=pid, page=1, kind="evacuation_route", subject="Route east on Bandera",
                               statement="Evacuees are routed east on Bandera Road.", quote="Route east on Bandera Road to the shelter"))
    assert out.code == "QUOTE_NOT_ON_PAGE" and "map or figure" in out.detail


def test_deleting_the_plan_deletes_its_assumptions(conn):
    sub(conn)
    conn.execute("DELETE FROM plans WHERE plan_id = ?", (conn.plan_id,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM assumptions").fetchone()[0] == 0


def test_coverage_counts_assumptions_per_page(conn):
    sub(conn)
    cov = {p["page"]: p["assumptions"] for p in queries.coverage(conn, conn.plan_id)}
    assert cov == {1: 1, 2: 0}


# --- through HTTP -----------------------------------------------------------------------------------------------

@pytest.fixture()
def client(tmp_path, make_pdf):
    app = create_app(db_path=tmp_path / "a.sqlite", plan_dir=tmp_path / "plans", cache_dir=tmp_path / "cache")
    c = TestClient(app)
    plan = c.post("/plans", files={"file": ("p.pdf", make_pdf([PAGE1, PAGE2]), "application/pdf")}).json()
    c.plan_id = plan["plan_id"]
    return c


BODY = dict(page=1, kind="road_closure", subject="Poss and Evers closed",
            statement="Poss Road and Evers Road are closed at the minor stage.",
            quote="Close roads; Poss Road and Evers Road.", places=["Poss Road", "Evers Road"])


def test_http_submit_list_get_and_rejections(client):
    ok = client.post(f"/plans/{client.plan_id}/assumptions", json=BODY).json()
    assert ok["accepted"] and ok["assumption_id"] == 1
    bad = client.post(f"/plans/{client.plan_id}/assumptions", json={**BODY, "quote": "this text is not in the plan at all"}).json()
    assert not bad["accepted"] and bad["code"] == "QUOTE_NOT_ON_PAGE"
    listing = client.get(f"/plans/{client.plan_id}/assumptions").json()
    assert listing["count"] == 1 and listing["assumptions"][0]["rects"]
    assert client.get(f"/plans/{client.plan_id}/assumptions/1").json()["subject"] == "Poss and Evers closed"
    assert client.get(f"/plans/{client.plan_id}/assumptions/99").status_code == 404
    rej = client.get(f"/plans/{client.plan_id}/rejections").json()
    assert rej["by_code"] == {"QUOTE_NOT_ON_PAGE": 1}
    assert [p["assumptions"] for p in client.get(f"/plans/{client.plan_id}/coverage").json()["pages"]] == [1, 0]
    assert client.get(f"/plans/{client.plan_id}/assumptions", params={"kind": "shelter"}).json()["count"] == 0


def test_http_rejects_a_body_naming_another_plan_and_unknown_plans(client):
    assert client.post(f"/plans/{client.plan_id}/assumptions", json={**BODY, "plan_id": "someoneelse1"}).status_code == 422
    assert client.post("/plans/nope/assumptions", json=BODY).status_code == 404
    assert client.get("/plans/nope/coverage").status_code == 404


def test_http_schema_errors_come_back_as_a_result_not_a_server_error(client):
    out = client.post(f"/plans/{client.plan_id}/assumptions", json={**BODY, "kind": "bogus"})
    assert out.status_code == 200 and out.json()["code"] == "SCHEMA" and out.json()["errors"][0]["field"] == "kind"
