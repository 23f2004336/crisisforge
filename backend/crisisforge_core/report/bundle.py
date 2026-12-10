"""Per-finding reproducibility bundle, and the check that re-derives a finding from scratch.

A bundle is a zip anyone can open without CrisisForge:
    README.md            what the finding says, where it comes from, and how to reproduce or inspect it
    finding.json         the stored finding, byte for byte as the engine wrote it
    run_basis.json       everything the run id hashes: engine and check versions, the plan's SHA-256, the verified
                         assumptions exactly as used, the scenario, the data hashes and the parameters
    datasets.json        the manifest entries (source URL, licence, SHA-256, retrieval date) of the data the run used
    evidence.geojson     the finding's evidence geometry (open in QGIS or geojson.io)
    hazard_nearby.geojson the run's hazard polygons clipped to the evidence area, to inspect the overlap independently
    reproduce.py         re-runs the engine from the repository and compares the result with finding.json
    SHA256SUMS           hashes of every file above

`reproduce(...)` rebuilds the run's context from the database and the pinned data, checks that the recomputed basis
gives the same run id, re-evaluates every check and compares this finding byte for byte. It writes nothing.
"""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from pathlib import Path

import shapely
import yaml
from pyproj import Transformer
from shapely.geometry import mapping, shape

from crisisforge_core.checks import engine
from crisisforge_core.checks.schema import canonical_json
from crisisforge_core.config import DATA_DIR

MARGIN_M = 300


class BundleError(ValueError):
    pass


def _stored(conn: sqlite3.Connection, run_id: str, number: int) -> tuple[sqlite3.Row, str]:
    run = conn.execute("SELECT * FROM check_runs WHERE run_id = ?", (run_id,)).fetchone()
    if run is None:
        raise BundleError(f"no run {run_id!r}")
    row = conn.execute("SELECT finding_json FROM findings WHERE run_id = ? AND number = ?", (run_id, number)).fetchone()
    if row is None:
        raise BundleError(f"run {run_id} has no finding F-{number:02d}")
    return run, row[0]


def reproduce(conn: sqlite3.Connection, run_id: str, number: int, *, gpkg: Path, model_dir: Path,
              manifest_path: Path) -> dict:
    """Recompute the run from scratch and compare this finding with the stored one. Read-only."""
    run, stored = _stored(conn, run_id, number)
    basis = json.loads(run["basis_json"])
    scenario = basis["scenario"]
    version = run["plan_version"] if "plan_version" in run.keys() else None
    out = {"run_id": run_id, "finding": f"F-{number:02d}", "engine_then": run["engine_version"],
           "engine_now": engine.ENGINE_VERSION}
    if run["engine_version"] != engine.ENGINE_VERSION:
        return {**out, "status": "different engine",
                "detail": f"the run was made by {run['engine_version']}; this code is {engine.ENGINE_VERSION}. "
                          "Check out the matching version of the code to reproduce it."}
    ctx, config = engine.build_context(conn, run["plan_id"], scenario["kind"], scenario.get("stage_m"), gpkg=gpkg,
                                       model_dir=model_dir, manifest_path=manifest_path,
                                       params=basis.get("params"), version_no=version)
    now = engine.basis(ctx, config)
    if canonical_json(now) != canonical_json(basis):
        changed = sorted(k for k in set(now) | set(basis) if canonical_json(now.get(k)) != canonical_json(basis.get(k)))
        why = ("the review state changed since the run (it was not run on a frozen plan version)"
               if "assumptions" in changed and version is None else "inputs differ")
        return {**out, "status": "inputs changed", "changed": changed, "detail": why}
    new_run_id, findings = engine.evaluate(ctx, config)
    match = [f for f in findings if f.number == number]
    same = new_run_id == run_id and bool(match) and canonical_json(match[0]) == stored
    all_same = engine.findings_sha256(findings) == run["findings_sha256"]
    return {**out, "status": "reproduced" if same else "DIFFERENT", "run_id_recomputed": new_run_id,
            "finding_identical": same, "whole_run_identical": all_same}


def _datasets(basis: dict, manifest_path: Path) -> dict:
    manifest = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8")) if Path(manifest_path).exists() else {}
    keys = set(basis.get("data", {}))
    return {k: {f: v for f, v in d.items() if f in ("title", "publisher", "provenance", "source_url", "licence",
                                                     "path", "sha256", "retrieved_at", "notes")}
            for k, d in manifest.get("datasets", {}).items() if k in keys}


def _hazard_nearby(evidence: dict | None, scenario: dict, *, gpkg: Path, model_dir: Path, crs: str) -> dict | None:
    if not evidence or not evidence.get("features"):
        return None
    from crisisforge_core.checks.hazard import fema_hazard, synthetic_hazard

    to_m = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    to_ll = Transformer.from_crs(crs, "EPSG:4326", always_xy=True)
    geoms = [shapely.transform(shape(f["geometry"]), to_m.transform, interleaved=False) for f in evidence["features"]
             if f.get("geometry") and (f.get("properties") or {}).get("role") != "hazard"]
    if not geoms:
        return None
    area = shapely.box(*shapely.union_all(geoms).bounds).buffer(MARGIN_M)
    if scenario["kind"] == "synthetic_hand":
        from crisisforge_core.config import DEFAULT_AOI
        from crisisforge_core.scenario.model import ModelPaths as MP

        hazard = synthetic_hazard(MP.for_area(Path(model_dir), DEFAULT_AOI.area_id).tif, scenario["stage_m"])
    else:
        hazard = fema_hazard(gpkg, scenario["kind"], crs)
    clipped = shapely.intersection(hazard.geometry, area)
    if clipped.is_empty:
        return {"type": "FeatureCollection", "features": []}
    return {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {
        "role": "hazard", "scenario": scenario["kind"], "stage_m": scenario.get("stage_m"),
        "clipped_to": f"evidence bounding box + {MARGIN_M} m"},
        "geometry": mapping(shapely.transform(shapely.set_precision(clipped, 0.01), to_ll.transform, interleaved=False))}]}


REPRODUCE_PY = '''"""Re-derive this finding with the CrisisForge code and compare it byte for byte with finding.json.

    python reproduce.py --repo PATH_TO_CRISISFORGE [--db PATH_TO_DATABASE]

Needs the repository with its data fetched (python scripts/fetch_data.py) and a database that holds the run (the one
the finding came from: for the demo copy that is data/state_demo/db/crisisforge.sqlite). It writes nothing.
"""
import argparse, json, sqlite3, sys
from pathlib import Path

RUN_ID, NUMBER = {run_id!r}, {number}

ap = argparse.ArgumentParser()
ap.add_argument("--repo", type=Path, required=True)
ap.add_argument("--db", type=Path)
a = ap.parse_args()
sys.path.insert(0, str(a.repo / "backend"))
from crisisforge_core.config import DB_PATH, DEFAULT_AOI, MANIFEST_PATH, PROCESSED_DIR  # noqa: E402
from crisisforge_core.data.process import gpkg_path  # noqa: E402
from crisisforge_core.report.bundle import reproduce  # noqa: E402

db = a.db or DB_PATH
conn = sqlite3.connect(f"file:{{db}}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row
result = reproduce(conn, RUN_ID, NUMBER, gpkg=gpkg_path(DEFAULT_AOI), model_dir=PROCESSED_DIR,
                   manifest_path=MANIFEST_PATH)
print(json.dumps(result, indent=2))
sys.exit(0 if result["status"] == "reproduced" else 1)
'''


def build(conn: sqlite3.Connection, run_id: str, number: int, *, gpkg: Path, model_dir: Path, manifest_path: Path,
          measure_crs: str) -> bytes:
    run, stored = _stored(conn, run_id, number)
    f = json.loads(stored)
    basis = json.loads(run["basis_json"])
    scenario = basis["scenario"]
    datasets = _datasets(basis, manifest_path)
    evidence = f["evidence"].get("geometry")
    hazard = _hazard_nearby(evidence, scenario, gpkg=gpkg, model_dir=model_dir, crs=measure_crs)
    fid = f"F-{number:02d}"
    sources = "\n".join(f"* p.{s['page']}, assumption #{s['assumption_id']} (verified by {s['reviewer']}"
                        + (f", amended by {s['amendment']}" if s.get("amendment") else "") + f"): \"{s['quote']}\""
                        for s in f["source_assumptions"])
    data_lines = "\n".join(f"* `{k}`: {d.get('title', k)}. {d.get('source_url', '')} · licence: {d.get('licence', '')} · "
                           f"SHA-256 `{d.get('sha256', '')}`" for k, d in sorted(datasets.items()))
    readme = f"""# Reproducibility bundle: {fid} of run {run_id}

**{f['headline']}**

{f['check_id']} {f['check_title']} ({f['check_version']}) · severity {f['severity']} · {f['confidence']['level']} confidence ·
robustness {f['robustness']['status']} · engine {run['engine_version']} · scenario {scenario['kind']}
{'' if scenario.get('stage_m') is None else f"(SYNTHETIC water stage {scenario['stage_m']} m) "}· plan version {run['plan_version'] if 'plan_version' in run.keys() and run['plan_version'] else 'none (review state)'}

A screening finding computed by deterministic code from human-verified plan assumptions. Not a flood forecast and not
a certified emergency-management review.

## Where it comes from
{sources}

Plan PDF SHA-256: `{basis['plan_sha256']}`

## Method
{f['method']['summary']}

`{f['method']['formula']}`

## Data
{data_lines}

## How to check it
1. **Inspect** `evidence.geojson` and `hazard_nearby.geojson` in QGIS or https://geojson.io: the geometry the finding
   measured and the hazard around it. `finding.json` lists every measurement.
2. **Re-derive** it with the code: `python reproduce.py --repo PATH_TO_CRISISFORGE --db PATH_TO_DATABASE`.
   That rebuilds the run from the pinned data and the assumptions in `run_basis.json`, checks the run id, re-runs every
   check and compares this finding with `finding.json` byte for byte. Same inputs always give the same bytes.
3. **Check the files**: `SHA256SUMS` lists the hash of every file in this bundle; `datasets.json` the hash of every
   dataset (re-download from its source URL and compare).

## Limitations
{chr(10).join('* ' + x for x in f['limitations'])}
"""
    files = {"README.md": readme, "finding.json": stored + "\n",
             "run_basis.json": json.dumps(basis, indent=1, ensure_ascii=False) + "\n",
             "datasets.json": json.dumps(datasets, indent=1, ensure_ascii=False) + "\n",
             "reproduce.py": REPRODUCE_PY.format(run_id=run_id, number=number)}
    if evidence:
        files["evidence.geojson"] = json.dumps(evidence, ensure_ascii=False) + "\n"
    if hazard is not None:
        files["hazard_nearby.geojson"] = json.dumps(hazard) + "\n"
    files["SHA256SUMS"] = "".join(f"{hashlib.sha256(v.encode('utf-8')).hexdigest()}  {k}\n" for k, v in sorted(files.items()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            info = zipfile.ZipInfo(f"crisisforge_{run_id}_{fid}/{name}", date_time=(2020, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, text.encode("utf-8"))
    return buf.getvalue()


__all__ = ["build", "reproduce", "BundleError", "DATA_DIR"]
