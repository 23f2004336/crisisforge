"""Re-derive one stored finding from scratch and compare it byte for byte; optionally write its bundle.

    python scripts/reproduce_finding.py --run <run_id> --finding F-04 [--db PATH] [--bundle out.zip]

Reads the database only (it writes nothing there). Exit code 0 when the finding is reproduced exactly.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from crisisforge_core.config import DB_PATH, DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR  # noqa: E402
from crisisforge_core.data.process import gpkg_path  # noqa: E402
from crisisforge_core.report import bundle  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", required=True)
    ap.add_argument("--finding", required=True, help="F-04 or 4")
    ap.add_argument("--db", type=Path, default=DB_PATH)
    ap.add_argument("--bundle", type=Path, help="also write the reproducibility bundle (zip) here")
    args = ap.parse_args()
    number = int(args.finding.upper().removeprefix("F-"))
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    kw = {"gpkg": gpkg_path(DEFAULT_AOI), "model_dir": PROCESSED_DIR, "manifest_path": MANIFEST_PATH}
    try:
        result = bundle.reproduce(conn, args.run, number, **kw)
        if args.bundle:
            args.bundle.write_bytes(bundle.build(conn, args.run, number, measure_crs=DEFAULT_AOI.measure_crs, **kw))
            result["bundle"] = str(args.bundle)
    except bundle.BundleError as e:
        print(e, file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "reproduced" else 1


if __name__ == "__main__":
    raise SystemExit(main())
