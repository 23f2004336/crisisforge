"""Serve the API and the verification workbench (http://127.0.0.1:<port>/app/).

    python scripts/serve.py                 # real database: your reviews are recorded
    python scripts/serve.py --demo-copy     # a throwaway copy in data/state_demo: safe for demos and testing

Build the UI first:  cd frontend && npm install && npm run build
"""

from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=8731)
    parser.add_argument("--demo-copy", action="store_true",
                        help="copy the real database to data/state_demo and serve the copy")
    args = parser.parse_args()
    if args.demo_copy:
        state = ROOT / "data" / "state_demo"
        real = ROOT / "data" / "db" / "crisisforge.sqlite"
        if not real.exists():
            raise SystemExit("no database yet: run scripts/ingest_plan.py first")
        (state / "db").mkdir(parents=True, exist_ok=True)
        shutil.copy2(real, state / "db" / "crisisforge.sqlite")
        os.environ["CRISISFORGE_STATE_DIR"] = str(state)  # must be set before crisisforge_core.config is imported
        print(f"demo copy: {state} (the real database is not touched)")
    if not (ROOT / "frontend" / "dist" / "index.html").exists():
        print("warning: frontend/dist is missing; only the API will be served")
    import uvicorn

    print(f"workbench: http://127.0.0.1:{args.port}/app/")
    uvicorn.run("crisisforge_api.main:app", host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
