"""Invariants of whatever extraction is stored in the local database (skipped if none; Claude's output varies by run,
so these assert properties that must hold for any run, never specific counts)."""

import pytest

from crisisforge_core.assumptions import evaluate as ev
from crisisforge_core.assumptions import queries
from crisisforge_core.assumptions.schema import EMAIL, PHONE
from crisisforge_core.config import DB_PATH
from crisisforge_core.ingest import store

pytestmark = pytest.mark.data


@pytest.fixture(scope="module")
def stored():
    if not DB_PATH.exists():
        pytest.skip("no database: run scripts/ingest_plan.py and an extraction")
    conn = store.connect(DB_PATH)
    plans = store.list_plans(conn)
    if len(plans) != 1 or not queries.list_assumptions(conn, plans[0]["plan_id"]):
        pytest.skip("no extraction stored")
    plan = store.get_plan(conn, plans[0]["plan_id"])
    yield conn, plan, queries.list_assumptions(conn, plan["plan_id"])
    conn.close()


def test_every_stored_quote_is_found_by_an_independent_parser(stored):
    conn, plan, assumptions = stored
    result = ev.recheck_quotes_with_pypdf(store.resolve_pdf_path(plan["pdf_path"]), assumptions)
    assert result["not_refound"] == [], result


def test_only_a_recorded_human_review_changes_a_status_and_no_contact_details_are_stored(stored):
    _, _, assumptions = stored
    for a in assumptions:
        assert a["status"] in {"AI_EXTRACTED", "HUMAN_VERIFIED", "HUMAN_REJECTED"}
        assert (a["status"] == "AI_EXTRACTED") == (a["review"] is None), a["assumption_id"]
    for a in assumptions:
        assert not EMAIL.search(a["subject"] + a["statement"]) and not PHONE.search(a["subject"] + a["statement"]), a["assumption_id"]


def test_every_listed_place_and_number_is_in_its_quote(stored):
    from crisisforge_core.ingest.search import tokens_of

    _, _, assumptions = stored
    for a in assumptions:
        q = " ".join(tokens_of(a["quote"]))
        for item in a["places"] + [n["value"] for n in a["numbers"]]:
            assert " ".join(tokens_of(item)) in q, (a["assumption_id"], item)


def test_every_assumption_has_a_highlight_on_its_page(stored):
    _, _, assumptions = stored
    assert all(a["rects"] and a["quote"] for a in assumptions)
