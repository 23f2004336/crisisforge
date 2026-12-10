"""M7 golden tests: the findings diff (pure) and the Gate 3 citation linter."""

from __future__ import annotations

import pytest

from crisisforge_core.checks.diff import classify, compare
from crisisforge_core.narrative.lint import lint, norm_number, numbers_in, sentences


def F(key, severity, verdict="v", number=1, measures=(), headline=None, check="C1"):
    return {"key": key, "check_id": check, "check_title": "t", "number": number, "severity": severity,
            "verdict": verdict, "headline": headline or f"{key} is {verdict}", "confidence": {"level": "HIGH"},
            "robustness": {"status": "stable"}, "source_assumptions": [],
            "evidence": {"measurements": [{"name": n, "value": v, "unit": u} for n, v, u in measures]}}


@pytest.mark.parametrize("before,after,expected", [
    ("high", "info", "resolved"), ("critical", "info", "resolved"), ("medium", "info", "resolved"),
    ("info", "medium", "new"), (None, "high", "new"), (None, "info", "added"),
    ("medium", "high", "worse"), ("high", "medium", "better"), ("high", None, "dropped"), ("info", None, "dropped"),
    ("info", "info", "unchanged"), ("high", "high", "unchanged"),
])
def test_classify_golden(before, after, expected):
    b = F("k", before) if before else None
    a = F("k", after) if after else None
    assert classify(b, a) == expected


def test_same_severity_new_verdict_is_changed_and_values_are_listed():
    rows = compare([F("k", "high", "cut off", measures=[("time", 5, "min")])],
                   [F("k", "high", "inside hazard", measures=[("time", 7, "min")])])
    assert rows[0]["status"] == "changed"
    assert rows[0]["measurements_changed"] == [{"name": "time", "before": "5 min", "after": "7 min"}]


def test_compare_golden_order_and_counts():
    before = [F("a", "high"), F("b", "medium"), F("c", "info"), F("d", "high"), F("e", "medium")]
    after = [F("a", "info"), F("b", "medium"), F("c", "high"), F("f", "info"), F("e", "high")]
    rows = compare(before, after)
    assert [(r["key"], r["status"]) for r in rows] == [
        ("a", "resolved"), ("c", "new"), ("e", "worse"), ("d", "dropped"), ("f", "added"), ("b", "unchanged")]
    assert compare(before, after) == rows                                   # deterministic


FINDINGS = {
    "F-01": F("C5:residents", "high", "cut off", 1, measures=[("residents with no route", 114, "people"),
                                                             ("residents at risk", 931, "people")],
              headline="About 114 of 931 residents in the FEMA 1% annual-chance flood zone have no road route left to "
                       "John Marshall High School or Pat Neff Middle School"),
    "F-02": F("C5:timing", "medium", "exceeds stated time", 2, measures=[("drive", 9.7, "min"), ("route", 9.6, "km")],
              headline="Driving the traced flood-safe route (p.18, 9.6 km) takes 9.7 min; the plan allows 5 min (p.18)"),
    "F-03": F("C7:a64", "medium", "detour", 3,
              headline="SYNTHETIC scenario: the trip from Pat Neff Middle School grows from 4.4 to 12.7 min"),
}


def test_an_uncited_number_is_rejected():
    r = lint("About 4,200 residents have no road route left [F-01].", FINDINGS)
    assert not r.accepted
    assert [(p.rule, p.token) for p in r.problems] == [("number", "4200")]


def test_a_cited_summary_is_accepted():
    text = ("About 114 of 931 residents in the flood zone have no road route left to John Marshall High School "
            "[F-01]. Driving the traced 9.6 km route takes 9.7 min, but the plan allows 5 minutes (p.18) [F-02]. "
            "These are screening checks, not a forecast.")
    r = lint(text, FINDINGS)
    assert r.accepted, [p.as_dict() for p in r.problems]
    assert r.cited == ["F-01", "F-02"]


@pytest.mark.parametrize("text,rule,token", [
    ("Driving the route takes 9.7 min [F-01].", "number", "9.7"),           # the number is in F-02, not the cited F-01
    ("About 114 residents are stranded on Evers Road [F-01].", "place", "Evers Road"),
    ("The route takes about 10 minutes [F-02].", "number", "10"),            # rounding is a new number
    ("The drive takes twice the time the plan allows [F-02].", "ratio", "twice"),
    ("Three shelters are cut off [F-01].", "number", "3"),                   # number words count
    ("Our forecast: the route floods [F-02].", "wording", "forecast"),
    ("The plan is certified [F-02].", "wording", "certified"),
    ("The route fails [F-09].", "citation", "F-09"),
    ("Residents are stranded.", "citation", ""),
    ("The trip grows from 4.4 to 12.7 min [F-03].", "synthetic", "F-03"),
])
def test_rejections(text, rule, token):
    r = lint(text, FINDINGS)
    assert not r.accepted
    assert (rule, token) in [(p.rule, p.token) for p in r.problems]


def test_known_place_names_must_be_cited_even_without_a_place_word():
    r = lint("Buses use Bandera Road [F-02].", FINDINGS, gazetteer=["Bandera Road", "Babcock"])
    assert [(p.rule, p.token) for p in r.problems] == [("place", "Bandera Road")]
    assert lint("Buses avoid Grass Hill today [F-02].", FINDINGS, gazetteer=["Grass Hill"]).problems[0].token == "Grass Hill"


def test_citations_are_per_sentence_and_implicit_for_amendments():
    r = lint("About 114 residents have no route [F-01]. The plan allows 5 min.", FINDINGS)
    assert [(p.sentence, p.token) for p in r.problems] == [(2, "5")]
    ok = lint("The plan allows 5 min, so allow 15 minutes.", FINDINGS, implicit=["F-02"], extra_text="15 minutes")
    assert ok.accepted


def test_number_and_sentence_helpers():
    assert norm_number("4,200") == "4200" and norm_number("2", ".50") == "2.5" and norm_number("007") == "7"
    assert numbers_in("F-03 says 1,250 m and 0.2% on p.18, five times") == {"1250", "0.2", "18", "5"}
    assert sentences("Go to St. John's Church. Then 9.7 min on p. 18. Next [F-01] here.") == [
        "Go to St. John's Church.", "Then 9.7 min on p. 18.", "Next [F-01] here."]
