"""Run the verification engine from the command line.

    python scripts/run_checks.py --kind fema_1pct
    python scripts/run_checks.py --kind synthetic_hand --stage 3.5 --markdown data/reports/findings.md

Uses the database the server uses (CRISISFORGE_STATE_DIR selects a demo copy). Only HUMAN_VERIFIED assumptions are
checked, so a plan nobody has reviewed yet gives no findings. Re-running with the same inputs returns the same run id
and byte-identical findings.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from crisisforge_core.checks import engine, report
from crisisforge_core.config import DB_PATH, DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR
from crisisforge_core.data.process import gpkg_path
from crisisforge_core.ingest import store


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--plan", help="plan id (default: the only plan in the database)")
    ap.add_argument("--kind", required=True, choices=["fema_1pct", "fema_0_2pct", "synthetic_hand"])
    ap.add_argument("--stage", type=float, help="synthetic water stage in metres (multiple of 0.05)")
    ap.add_argument("--version", type=int, help="check plan version N (amendments applied) instead of the review state")
    ap.add_argument("--by", default="command line", help="name recorded as the run's creator")
    ap.add_argument("--markdown", type=Path, help="also write the findings as Markdown to this file")
    args = ap.parse_args()

    conn = store.connect(DB_PATH)
    plans = [p["plan_id"] for p in store.list_plans(conn)]
    plan_id = args.plan or (plans[0] if len(plans) == 1 else None)
    if plan_id is None:
        print(f"choose a plan with --plan: {', '.join(plans) or 'none ingested'}", file=sys.stderr)
        return 2
    try:
        r = engine.execute(conn, plan_id, args.kind, args.stage, created_by=args.by, gpkg=gpkg_path(DEFAULT_AOI),
                           model_dir=PROCESSED_DIR, manifest_path=MANIFEST_PATH, version_no=args.version)
    except engine.RunError as e:
        print(f"cannot run: {e}", file=sys.stderr)
        return 2
    run = engine.get_run(conn, r["run_id"])
    print(f"database: {DB_PATH}")
    print(f"run {r['run_id']} ({'identical run already stored' if r['reused'] else 'new'}): {r['n_findings']} findings "
          f"from {r['verified_assumptions']} verified assumptions, {r['duration_s']} s")
    for f in run["findings"]:
        print(f"  F-{f['number']:02d} {f['severity']:<8} {f['confidence']['level']:<6} {f['headline']}")
    if r["verified_assumptions"] == 0:
        print("No assumption has been verified yet: review them in the workbench first.")
    for s in r["skipped"]:
        print(f"  not checked: {s['check_id']} #{s['assumption_id']} {s['subject'] or ''}: {s['reason']}")
    if args.markdown:
        title = store.get_plan(conn, plan_id)["title"]
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(report.markdown(run, title), encoding="utf-8")
        print(f"wrote {args.markdown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
