"""Score the extraction stored in the database against the gold list and write the M2 report.

Usage: python scripts/eval_extraction.py [plan_id]      (default: the only plan in the database)
"""

from __future__ import annotations

import argparse

from crisisforge_core.assumptions import evaluate as ev
from crisisforge_core.config import DATA_DIR, DB_PATH, DEFAULT_AOI, REPORTS_DIR
from crisisforge_core.ingest import store


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan_id", nargs="?")
    args = parser.parse_args()
    conn = store.connect(DB_PATH)
    plan_id = args.plan_id
    if plan_id is None:
        plans = store.list_plans(conn)
        if len(plans) != 1:
            raise SystemExit(f"{len(plans)} plans in the database; pass a plan_id")
        plan_id = plans[0]["plan_id"]
    plan = store.get_plan(conn, plan_id)
    report = ev.evaluate(conn, plan_id, ev.load_gold(DATA_DIR / DEFAULT_AOI.gold_facts_file),
                         store.resolve_pdf_path(plan["pdf_path"]))
    js, md = ev.write_reports(report, REPORTS_DIR, DEFAULT_AOI.area_id)
    rc = report["recall"]
    print(f"accepted={report['assumptions_accepted']} rejected={report['rejected_total']} "
          f"locations={rc['locations_captured']}/{rc['locations_total']} (expected kind {rc['locations_with_expected_kind']}) "
          f"roads={rc['road_items_captured']}/{rc['road_items_total']} "
          f"quotes re-found={report['quote_recheck_pypdf']['refound']}/{report['quote_recheck_pypdf']['checked']}")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
