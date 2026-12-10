"""The scoring logic, on tiny synthetic gold data (the real run is nondeterministic, so its numbers are not asserted)."""

import pytest

from crisisforge_core.assumptions import evaluate as ev

GOLD = {
    "locations": [
        {"id": "s1", "name": "Pat Neff Middle School", "kind": "shelter", "name_patterns": ["pat neff", "neff middle"],
         "citations": [{"page": 5, "quote": "x"}]},
        {"id": "s2", "name": "St. John's Baptist Church", "kind": "shelter", "name_patterns": ["st john", "saint john"],
         "name_must_also_contain": ["baptist"], "citations": [{"page": 5, "quote": "x"}]},
        {"id": "f1", "name": "City Hall", "kind": "critical_facility", "name_patterns": ["city hall", "leon valley"],
         "citations": [{"page": 16, "quote": "x"}]},
    ],
    "road_closures": [{"stage": "minor", "roads": ["Poss Road", "Evers Road"], "page": 9, "quote": "x"}],
    "siren_trigger_roads": [{"roads": ["Poss Road", "Bandera Road"], "page": 6, "quote": "x"}],
}


def a(page, kind, subject, statement="A long enough statement.", places=()):
    return {"assumption_id": 1, "page": page, "kind": kind, "subject": subject, "statement": statement,
            "places": list(places), "ambiguity": None, "quote": "q", "source": "mcp"}


def test_location_captured_by_name_pattern_on_a_cited_page():
    rows = {r["id"]: r for r in ev.score_locations([a(5, "shelter", "Neff Middle School")], GOLD)}
    assert rows["s1"]["captured"] and rows["s1"]["captured_with_expected_kind"]
    assert not rows["s2"]["captured"]


def test_wrong_kind_counts_as_captured_but_not_with_expected_kind():
    rows = {r["id"]: r for r in ev.score_locations([a(5, "other", "Pat Neff Middle School")], GOLD)}
    assert rows["s1"]["captured"] and not rows["s1"]["captured_with_expected_kind"]


def test_right_name_on_the_wrong_page_does_not_count():
    assert not ev.score_locations([a(7, "shelter", "Pat Neff Middle School")], GOLD)[0]["captured"]


def test_a_different_denomination_is_not_the_baptist_church():
    rows = {r["id"]: r for r in ev.score_locations([a(5, "shelter", "St. John's Methodist Church")], GOLD)}
    assert not rows["s2"]["captured"]
    rows = {r["id"]: r for r in ev.score_locations([a(5, "shelter", "St. John's Baptist Church")], GOLD)}
    assert rows["s2"]["captured"]


def test_generic_pattern_alone_cannot_capture_a_facility():
    rows = {r["id"]: r for r in ev.score_locations([a(16, "critical_facility", "Leon Valley fire station")], GOLD)}
    assert not rows["f1"]["captured"]
    rows = {r["id"]: r for r in ev.score_locations([a(16, "critical_facility", "City Hall and Police")], GOLD)}
    assert rows["f1"]["captured"]


def test_road_item_needs_every_named_road_across_the_pages_assumptions():
    rows = {r["id"]: r for r in ev.score_roads([a(9, "road_closure", "Poss Road closed", places=["Poss Road"])], GOLD)}
    assert rows["closure_minor"]["missing_names"] == ["Evers Road"] and not rows["closure_minor"]["captured"]
    both = [a(9, "road_closure", "Poss Road closed", places=["Poss Road"]), a(9, "road_closure", "Evers Road closed", places=["Evers Road"])]
    assert {r["id"]: r for r in ev.score_roads(both, GOLD)}["closure_minor"]["captured"]


def test_road_item_ignores_non_road_kinds_and_other_pages():
    rows = {r["id"]: r for r in ev.score_roads([a(9, "shelter", "Poss Road Evers Road"), a(6, "road_closure", "Poss Road, Bandera Road")], GOLD)}
    assert not rows["closure_minor"]["captured"]
    assert rows["siren_trigger_roads"]["captured"]


def test_markdown_states_what_is_not_measured():
    md = ev.render_markdown({"plan_title": "T", "assumptions_accepted": 0, "rejected_total": 0, "rejected_by_code": {},
                             "recall": dict(locations_captured=0, locations_with_expected_kind=0, locations_total=1,
                                            road_items_captured=0, road_items_total=1),
                             "quote_recheck_pypdf": {"checked": 0, "refound": 0, "not_refound": []}, "pii_in_statements": [],
                             "with_ambiguity_flag": 0, "by_kind": {}, "gold_locations": [], "gold_roads": [],
                             "pages_without_assumptions": []})
    assert "no precision figure is claimed" in md and "single run is a sample" in md
