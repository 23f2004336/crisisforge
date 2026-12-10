"""Ingest a plan PDF into the CrisisForge database and print what was stored.

Usage:
    python scripts/ingest_plan.py                      # the fetched Leon Valley plan
    python scripts/ingest_plan.py path/to/plan.pdf [--force]
"""

from __future__ import annotations

import argparse
from pathlib import Path

from crisisforge_core.config import DB_PATH, RAW_DIR
from crisisforge_core.ingest import store

DEFAULT_PLAN = RAW_DIR / "plan" / "leon_valley_tx_ferp.pdf"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", nargs="?", type=Path, default=DEFAULT_PLAN)
    parser.add_argument("--force", action="store_true", help="re-extract even if this exact file is stored")
    args = parser.parse_args()

    conn = store.connect(DB_PATH)
    result = store.ingest_plan(conn, args.pdf, original_filename=args.pdf.name, force=args.force)
    plan = store.get_plan(conn, result.plan_id)
    print(f"{'ingested' if result.created else 'already stored'}: {plan['plan_id']}  {plan['title']!r}  "
          f"({plan['page_count']} pages, {plan['extractor']})")
    for page in plan["pages"]:
        print(f"  p{page['page_no']:>2}  {page['kind']:<5}  {page['n_words']:>3} words  {page['n_images']} img")
    print(f"database: {DB_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
