"""Run the Milestone-0 acceptance checks and write data/reports/<area>_m0_report.{md,json}."""

from __future__ import annotations

from crisisforge_core.config import DEFAULT_AOI, MANIFEST_PATH, REPORTS_DIR
from crisisforge_core.data.manifest import Manifest
from crisisforge_core.data.validate import run_all


def main() -> int:
    aoi = DEFAULT_AOI
    manifest = Manifest.load(MANIFEST_PATH, aoi.area_id)
    results = run_all(aoi, manifest)
    for name, result in results.items():
        print(f"{result['status'].upper():<5} {name}")
    print(f"report: {REPORTS_DIR / (aoi.area_id + '_m0_report.md')}")
    return 1 if any(r["status"] == "fail" for r in results.values()) else 0


if __name__ == "__main__":
    raise SystemExit(main())
