"""Write the print-ready HTML report of a stored run.

    python scripts/export_report.py --run <run_id> [--compare <later_run_id>] [--no-redact] --out report.html

Open the file in a browser and use Print / Save as PDF. Reads the database only; it changes nothing.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

import yaml  # noqa: E402

from crisisforge_core.checks import diff, engine  # noqa: E402
from crisisforge_core.config import DB_PATH, MANIFEST_PATH  # noqa: E402
from crisisforge_core.narrative import store as narratives  # noqa: E402
from crisisforge_core.plans import versions  # noqa: E402
from crisisforge_core.report.html import render  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--compare", help="a later run to show before/after against")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--no-redact", action="store_true", help="show personal contact details from the plan")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    run = engine.get_run(conn, args.run)
    if run is None:
        print(f"no run {args.run} in {args.db}", file=sys.stderr)
        return 2
    has = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    plan = dict(conn.execute("SELECT plan_id, title, page_count FROM plans WHERE plan_id = ?", (run["plan_id"],)).fetchone())
    html = render(run, plan, yaml.safe_load(MANIFEST_PATH.read_text(encoding="utf-8")),
                  narratives=narratives.for_run(conn, args.run) if "narratives" in has else [],
                  amendments=versions.list_amendments(conn, run["plan_id"]) if "amendments" in has else [],
                  diff=diff.diff_runs(conn, args.run, args.compare) if args.compare else None,
                  redact=not args.no_redact)
    args.out.write_text(html, encoding="utf-8")
    print(f"wrote {args.out} ({len(html):,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
