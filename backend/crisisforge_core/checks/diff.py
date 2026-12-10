"""Compare two stored runs finding by finding (the "prove the fix" step).

Findings are matched by key (e.g. "C7:a64": check C7 on assumption 64), which does not change when an amendment
moves or rewords that assumption. Each key gets one status:

    resolved   a problem before (critical/high/medium), and the same check now reports no problem (info)
    new        a problem after that was not a problem before (no finding, or info)
    worse      a problem both times, more severe after
    better     a problem both times, less severe after
    changed    same severity, different verdict
    unchanged  same severity and verdict (measured values may still differ: `measurements_changed`)
    dropped    no finding after: the assumption was removed or the check skipped it. NOT shown to be fixed.
    added      a finding after only, with no problem (e.g. a check of a newly added assumption that passes)

The diff reads only stored, immutable findings, so the same two runs always give the same diff.
"""

from __future__ import annotations

import json
import sqlite3

from crisisforge_core.checks import engine

DIFF_VERSION = "diff-1"
RANK = {"critical": 3, "high": 2, "medium": 1, "info": 0}
ORDER = ["resolved", "new", "worse", "better", "changed", "dropped", "added", "unchanged"]


class DiffError(ValueError):
    pass


def _brief(f: dict) -> dict:
    return {"number": f["number"], "id": f"F-{f['number']:02d}", "severity": f["severity"], "verdict": f["verdict"],
            "headline": f["headline"], "confidence": f["confidence"]["level"],
            "robustness": f["robustness"]["status"],
            "amendments": sorted({s["amendment"] for s in f["source_assumptions"] if s.get("amendment")})}


def _measures(f: dict) -> dict[str, str]:
    return {m["name"]: f"{m['value']} {m['unit']}".strip() for m in f["evidence"]["measurements"]}


def classify(before: dict | None, after: dict | None) -> str:
    if before is None and after is None:
        raise ValueError("nothing to classify")
    if after is None:
        return "dropped"
    a = RANK[after["severity"]]
    if before is None:
        return "new" if a > 0 else "added"
    b = RANK[before["severity"]]
    if b > 0 and a == 0:
        return "resolved"
    if b == 0 and a > 0:
        return "new"
    if a > b:
        return "worse"
    if a < b:
        return "better"
    return "unchanged" if before["verdict"] == after["verdict"] else "changed"


def compare(findings_a: list[dict], findings_b: list[dict]) -> list[dict]:
    """Pure: two lists of finding dicts -> one row per key, in a fixed order."""
    a = {f["key"]: f for f in findings_a}
    b = {f["key"]: f for f in findings_b}
    rows = []
    for key in sorted(set(a) | set(b)):
        fa, fb = a.get(key), b.get(key)
        status = classify(fa, fb)
        changed = []
        if fa and fb:
            ma, mb = _measures(fa), _measures(fb)
            changed = [{"name": n, "before": ma.get(n), "after": mb.get(n)}
                       for n in sorted(set(ma) | set(mb)) if ma.get(n) != mb.get(n)]
        ref = fb or fa
        rows.append({"key": key, "check_id": ref["check_id"], "check_title": ref["check_title"], "status": status,
                     "before": _brief(fa) if fa else None, "after": _brief(fb) if fb else None,
                     "measurements_changed": changed})
    rows.sort(key=lambda r: (ORDER.index(r["status"]),
                             -max(RANK[x["severity"]] for x in (r["before"], r["after"]) if x), r["key"]))
    return rows


def diff_runs(conn: sqlite3.Connection, run_a: str, run_b: str) -> dict:
    ra, rb = engine.get_run(conn, run_a), engine.get_run(conn, run_b)
    for rid, r in ((run_a, ra), (run_b, rb)):
        if r is None:
            raise DiffError(f"no run {rid!r}")
    if ra["plan_id"] != rb["plan_id"]:
        raise DiffError("the runs are for different plans")
    basis = {rid: json.loads(conn.execute("SELECT basis_json FROM check_runs WHERE run_id = ?",
                                                        (rid,)).fetchone()[0]) for rid in (run_a, run_b)}
    warnings = []
    if ra["scenario_id"] != rb["scenario_id"]:
        warnings.append("The two runs use different hazard scenarios, so differences are not only due to the plan.")
    if ra["engine_version"] != rb["engine_version"] or basis[run_a]["checks"] != basis[run_b]["checks"]:
        warnings.append("The two runs used different engine or check versions.")
    if basis[run_a]["data"] != basis[run_b]["data"] or basis[run_a]["params"] != basis[run_b]["params"]:
        warnings.append("The two runs used different data layers or parameters.")
    rows = compare(ra["findings"], rb["findings"])
    counts = {s: sum(r["status"] == s for r in rows) for s in ORDER}
    amendments = []
    va, vb = ra.get("plan_version"), rb.get("plan_version")
    if va is not None and vb is not None and vb > va:
        amendments = [dict(r) for r in conn.execute(
            "SELECT amendment_id, wording, decided_by, result_version FROM amendments WHERE plan_id = ? "
            "AND status = 'accepted' AND result_version > ? AND result_version <= ? ORDER BY result_version",
            (ra["plan_id"], va, vb))]
    elif va is None or vb is None:
        warnings.append("At least one run checked the live review state rather than a plan version.")
    strip = ("findings",)
    return {"diff_version": DIFF_VERSION, "before": {k: v for k, v in ra.items() if k not in strip},
            "after": {k: v for k, v in rb.items() if k not in strip}, "counts": counts, "warnings": warnings,
            "amendments_between": amendments, "rows": rows}
