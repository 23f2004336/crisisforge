"""Load the shipped AI extraction into a fresh database (for a clone without data/db).

    python scripts/fetch_data.py && python scripts/ingest_plan.py   # first: the plan PDF must be ingested
    python scripts/load_seed.py

Each assumption is re-submitted through the same gates a live Claude extraction passes (schema, quote found word for
word on the cited page, places and numbers present in the quote, no contact details), so nothing is trusted from the
file itself. Everything loads as AI_EXTRACTED: no human decision is in the seed. To extract afresh with your own
Claude subscription instead, use the plugin's /crisisforge:extract (README, M2).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from crisisforge_core.assumptions import gates  # noqa: E402
from crisisforge_core.config import DB_PATH  # noqa: E402
from crisisforge_core.ingest import store  # noqa: E402

SEED = ROOT / "data" / "seed" / "leon_valley_tx_extraction.json"


def main() -> int:
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    conn = store.connect(DB_PATH)
    plan = store.get_plan(conn, seed["plan_id"])
    if plan is None:
        print(f"Plan {seed['plan_id']} is not ingested. Run scripts/fetch_data.py --only plan_pdf and "
              "scripts/ingest_plan.py first (the seed only matches the same PDF).", file=sys.stderr)
        return 2
    have = conn.execute("SELECT COUNT(*) FROM assumptions WHERE plan_id = ?", (seed["plan_id"],)).fetchone()[0]
    if have:
        print(f"{have} assumptions already loaded for this plan; nothing to do.")
        return 0
    counts: dict[str, int] = {}
    for item in seed["assumptions"]:
        out = gates.submit(conn, item["payload"], source=f"seed:{seed['original_source']}")
        counts[out.status] = counts.get(out.status, 0) + 1
        if out.status == "accepted" and out.assumption_id != item["assumption_id"]:
            print(f"warning: #{item['assumption_id']} loaded as #{out.assumption_id}; scripts/demo_setup.py "
                  "expects the original numbering", file=sys.stderr)
        if out.status == "rejected":
            print(f"rejected #{item['assumption_id']}: {out.code} {out.detail}", file=sys.stderr)
    print(f"loaded into {DB_PATH}: {counts}")
    return 0 if counts.get("accepted") == len(seed["assumptions"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
