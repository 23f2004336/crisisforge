"""The verification engine: run every registered check for one plan and one hazard scenario, and store the result.

* Only HUMAN_VERIFIED assumptions are read (see context.py).
* The run id is the SHA-256 of everything the result depends on: engine and check versions, the plan's hash, a
  snapshot of the verified assumptions and their locations, the scenario configuration (which holds the hashes of
  the hazard data), the hashes of the other data layers, and the parameters. There is no random seed.
* Findings carry no timestamps, so re-running the same inputs gives byte-identical findings. When a run id already
  exists, the stored findings are compared with the fresh ones and a mismatch is an error, not a silent overwrite.
* Runs and findings can never be edited or deleted (SQLite triggers). Only this module writes them; the MCP server
  has no tool that can.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from crisisforge_core.checks import confidence, registry
from crisisforge_core.checks.common import Draft
from crisisforge_core.checks.context import Context, load_verified
from crisisforge_core.checks.hazard import fema_hazard, synthetic_hazard
from crisisforge_core.checks.schema import Evidence, Finding, InputRecord, Severity, canonical_json
from crisisforge_core.config import DEFAULT_AOI, AreaOfInterest
from crisisforge_core.scenario import store as scenario_store
from crisisforge_core.scenario.model import ModelPaths

ENGINE_VERSION = "engine-4"  # engine-4: headlines name the site an accepted amendment moved a place to
SEVERITY_ORDER = [Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM, Severity.INFO]
DEFAULT_PARAMS = {
    "shift_m": 15.0,             # robustness: location moved this far north, east, south and west
    "hazard_buffer_m": 10.0,     # robustness: hazard edge moved out and in by this much
    "stage_delta_m": 0.25,       # robustness: synthetic stage raised and lowered by this much
    "near_m": 50.0,              # C1: "near" the hazard
    "window_m": 300.0,           # hazard clip around one facility for its robustness variants
    "city_margin_m": 200.0,      # hazard clip around the city for the city-wide checks (C3, C8)
    "building_snap_m": 15.0,     # C1: nearest building accepted as the footprint
    "fallback_radius_m": 25.0,   # C1: circle used when no building is mapped
    "co_location_m": 500.0,      # C10: command facilities this close are "co-located"
    "road_min_length_m": 50.0,   # C8: a road "runs through" the hazard with at least this length inside it
    "shelter_seeking_rates": [0.05, 0.10, 0.20],   # C3: USER-ASSUMED illustrations, not research values
    "min_flooded_m": 1.0,        # network: an edge with at least this much (or half its length) in the hazard is cut
    "detour_min_s": 60.0,        # C4/C2: a detour counts if it adds at least this many seconds ...
    "detour_share": 0.25,        # ... and at least this share of the baseline time
    "slower_s": 120.0,           # C5: residents whose trip grows by more than this are "slower"
}
DATA_KEYS = ("flood_zones", "census_blocks_2020", "city_boundary", "osm_roads_drive", "osm_basemap", "osm_features")

SQL = """
CREATE TABLE IF NOT EXISTS check_runs (
    run_id          TEXT PRIMARY KEY,
    plan_id         TEXT NOT NULL,
    scenario_id     TEXT NOT NULL,
    engine_version  TEXT NOT NULL,
    basis_json      TEXT NOT NULL,
    skipped_json    TEXT NOT NULL,
    findings_sha256 TEXT NOT NULL,
    n_findings      INTEGER NOT NULL,
    duration_s      REAL NOT NULL,
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
    finding_id   TEXT PRIMARY KEY,
    run_id       TEXT NOT NULL REFERENCES check_runs(run_id),
    number       INTEGER NOT NULL,
    check_id     TEXT NOT NULL,
    severity     TEXT NOT NULL,
    finding_json TEXT NOT NULL,
    UNIQUE (run_id, number)
);
CREATE TRIGGER IF NOT EXISTS check_runs_no_update BEFORE UPDATE ON check_runs
BEGIN SELECT RAISE(ABORT, 'check runs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS check_runs_no_delete BEFORE DELETE ON check_runs
BEGIN SELECT RAISE(ABORT, 'check runs are immutable'); END;
CREATE TRIGGER IF NOT EXISTS findings_no_update BEFORE UPDATE ON findings
BEGIN SELECT RAISE(ABORT, 'findings are immutable'); END;
CREATE TRIGGER IF NOT EXISTS findings_no_delete BEFORE DELETE ON findings
BEGIN SELECT RAISE(ABORT, 'findings are immutable'); END;
"""


def migrate(conn: sqlite3.Connection) -> None:
    """M7: runs record the plan version they checked (NULL = the review state at run time)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(check_runs)")}
    if "plan_version" not in cols:
        conn.execute("ALTER TABLE check_runs ADD COLUMN plan_version INTEGER")
        conn.commit()


class RunError(ValueError):
    """The run cannot be made from the data at hand; the message says why."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_context(conn: sqlite3.Connection, plan_id: str, kind: str, stage_m: float | None, *, gpkg: Path,
                  model_dir: Path, manifest_path: Path, aoi: AreaOfInterest = DEFAULT_AOI,
                  params: dict | None = None, version_no: int | None = None) -> tuple[Context, dict]:
    """version_no None = the current review state; N = the frozen assumptions of plan version N (plans.versions)."""
    plan = conn.execute("SELECT plan_id, sha256, title, page_count FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    if plan is None:
        raise RunError(f"no plan {plan_id!r}")
    if not Path(gpkg).exists():
        raise RunError("the analysis GeoPackage is missing: run scripts/fetch_data.py")
    manifest = yaml.safe_load(Path(manifest_path).read_text(encoding="utf-8"))
    datasets = manifest["datasets"]
    paths = ModelPaths.for_area(Path(model_dir), aoi.area_id)
    hand_meta = json.loads(paths.meta.read_text(encoding="utf-8")) if paths.meta.exists() else None
    try:
        config, _, _ = scenario_store.build_config(kind, aoi.area_id, stage_m=stage_m,
                                                   flood_sha256=datasets.get("flood_zones", {}).get("sha256"),
                                                   hand_meta=hand_meta)
    except scenario_store.ScenarioError as e:
        raise RunError(str(e)) from e
    hazard = (synthetic_hazard(paths.tif, config["stage_m"]) if kind == "synthetic_hand"
              else fema_hazard(gpkg, kind, aoi.measure_crs))
    pages = conn.execute("SELECT page_no, text, kind FROM pages WHERE plan_id = ? ORDER BY page_no", (plan_id,)).fetchall()
    if version_no is None:
        assumptions = load_verified(conn, plan_id)
    else:
        from crisisforge_core.plans import versions

        try:
            assumptions = versions.assumptions_of(conn, plan_id, version_no)
        except versions.AmendError as e:
            raise RunError(str(e)) from e
    ctx = Context(plan=dict(plan), pages={r["page_no"]: r["text"] for r in pages},
                  page_kinds={r["page_no"]: r["kind"] for r in pages}, assumptions=assumptions,
                  hazard=hazard, gpkg=Path(gpkg), aoi=aoi, datasets=datasets, params={**DEFAULT_PARAMS, **(params or {})},
                  plan_version=version_no)
    return ctx, config


def basis(ctx: Context, scenario_config: dict) -> dict:
    return {"engine": ENGINE_VERSION, "checks": registry.versions(), "plan_sha256": ctx.plan["sha256"],
            "assumptions": [a.snapshot() for a in ctx.assumptions], "scenario": scenario_config,
            "data": {k: ctx.datasets[k]["sha256"] for k in DATA_KEYS if k in ctx.datasets},
            "params": ctx.params, "plan_version": ctx.plan_version}


def _dedupe(inputs: list[InputRecord]) -> list[InputRecord]:
    seen, out = set(), []
    for i in inputs:
        if (i.layer, i.sha256) not in seen:
            seen.add((i.layer, i.sha256))
            out.append(i)
    return out


def finalise(d: Draft, *, number: int, run_id: str, check_id: str, plan_id: str, scenario: dict,
             plan_version: int | None = None) -> Finding:
    mod = registry.CHECKS[check_id]
    conf = confidence.assess(_dedupe(d.decisive), d.downgrades, d.robustness)
    headline = d.headline
    tiers = {i.provenance for i in d.inputs}
    if "SYNTHETIC" in tiers and not headline.startswith("SYNTHETIC"):
        headline = "SYNTHETIC scenario: " + headline
    if "USER_ASSUMED" in {i.provenance for i in d.decisive} and "USER-ASSUMED" not in headline:
        headline += " (depends on a USER-ASSUMED value)"
    stage = f" --stage {scenario['stage_m']}" if scenario.get("stage_m") is not None else ""
    if plan_version is not None:
        stage += f" --version {plan_version}"
    return Finding(
        finding_id=_sha(f"{run_id}|{d.key}")[:12], number=number, key=d.key, check_id=check_id,
        check_title=mod.TITLE, check_version=mod.VERSION, run_id=run_id, severity=d.severity, verdict=d.verdict,
        headline=headline, source_assumptions=[a.source() for a in d.sources],
        evidence=Evidence(measurements=d.measurements, geometry=d.geometry, pages=sorted(set(d.pages))),
        method=d.method, inputs=_dedupe(d.inputs), confidence=conf, robustness=d.robustness,
        limitations=d.limitations,
        reproduce={"command": f"python scripts/run_checks.py --plan {plan_id} --kind {scenario['kind']}{stage}",
                   "run_id": run_id, "engine": ENGINE_VERSION,
                   "note": "The same verified assumptions and data give the same run id and byte-identical findings."})


def evaluate(ctx: Context, scenario_config: dict) -> tuple[str, list[Finding]]:
    run_id = _sha(canonical_json(basis(ctx, scenario_config)))[:16]
    drafts: list[tuple[str, Draft]] = []
    for cid, mod in registry.CHECKS.items():
        drafts += [(cid, d) for d in mod.run(ctx)]
    order = list(registry.CHECKS)
    drafts.sort(key=lambda t: (SEVERITY_ORDER.index(t[1].severity), order.index(t[0]), t[1].key))
    keys = [d.key for _, d in drafts]
    if len(keys) != len(set(keys)):
        raise RuntimeError(f"duplicate finding keys: {sorted(k for k in keys if keys.count(k) > 1)}")
    findings = [finalise(d, number=i + 1, run_id=run_id, check_id=cid, plan_id=ctx.plan["plan_id"],
                         scenario=scenario_config, plan_version=ctx.plan_version) for i, (cid, d) in enumerate(drafts)]
    return run_id, findings


def findings_sha256(findings: list[Finding]) -> str:
    return _sha("\n".join(canonical_json(f) for f in findings))


def execute(conn: sqlite3.Connection, plan_id: str, kind: str, stage_m: float | None, *, created_by: str,
            gpkg: Path, model_dir: Path, manifest_path: Path, aoi: AreaOfInterest = DEFAULT_AOI,
            params: dict | None = None, version_no: int | None = None) -> dict:
    created_by = (created_by or "").strip()[:80]
    if not created_by:
        raise RunError("created_by is required")
    started = time.perf_counter()
    ctx, config = build_context(conn, plan_id, kind, stage_m, gpkg=gpkg, model_dir=model_dir,
                                manifest_path=manifest_path, aoi=aoi, params=params,
                                version_no=version_no)
    run_id, findings = evaluate(ctx, config)
    digest = findings_sha256(findings)
    existing = conn.execute("SELECT findings_sha256 FROM check_runs WHERE run_id = ?", (run_id,)).fetchone()
    if existing:
        if existing["findings_sha256"] != digest:
            raise RuntimeError(f"run {run_id} was stored with different findings: the engine is not deterministic")
        return {**get_run(conn, run_id, with_findings=False), "reused": True}
    hand_meta = None
    if kind == "synthetic_hand":
        hand_meta = json.loads(ModelPaths.for_area(Path(model_dir), aoi.area_id).meta.read_text(encoding="utf-8"))
    scenario = scenario_store.save(conn, kind, aoi.area_id, created_by=created_by, stage_m=config.get("stage_m"),
                                   flood_sha256=ctx.datasets.get("flood_zones", {}).get("sha256"), hand_meta=hand_meta)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    skipped = {"skipped": ctx.skipped, "not_yet_implemented": registry.NOT_YET,
               "verified_assumptions": len(ctx.assumptions)}
    with conn:
        conn.execute("INSERT INTO check_runs (run_id, plan_id, scenario_id, engine_version, basis_json, skipped_json, "
                     "findings_sha256, n_findings, duration_s, created_by, created_at, plan_version) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                     (run_id, plan_id, scenario["scenario_id"], ENGINE_VERSION, canonical_json(basis(ctx, config)),
                      canonical_json(skipped), digest, len(findings), round(time.perf_counter() - started, 2),
                      created_by, now, version_no))
        conn.executemany("INSERT INTO findings VALUES (?,?,?,?,?,?)",
                         [(f.finding_id, run_id, f.number, f.check_id, f.severity.value, canonical_json(f))
                          for f in findings])
    return {**get_run(conn, run_id, with_findings=False), "reused": False}


def _run_row(r: sqlite3.Row) -> dict:
    counts = {}
    return {"run_id": r["run_id"], "plan_id": r["plan_id"], "scenario_id": r["scenario_id"],
            "engine_version": r["engine_version"], "findings_sha256": r["findings_sha256"],
            "n_findings": r["n_findings"], "duration_s": r["duration_s"], "created_by": r["created_by"],
            "created_at": r["created_at"], "plan_version": r["plan_version"] if "plan_version" in r.keys() else None, **json.loads(r["skipped_json"]), "severity_counts": counts}


def get_run(conn: sqlite3.Connection, run_id: str, with_findings: bool = True) -> dict | None:
    r = conn.execute("SELECT * FROM check_runs WHERE run_id = ?", (run_id,)).fetchone()
    if r is None:
        return None
    out = _run_row(r)
    sc = scenario_store.get(conn, r["scenario_id"])
    out["scenario"] = {k: sc[k] for k in ("scenario_id", "kind", "provenance", "label")} | {
        "stage_m": sc["config"].get("stage_m")} if sc else None
    for sev, n in conn.execute("SELECT severity, COUNT(*) FROM findings WHERE run_id = ? GROUP BY severity", (run_id,)):
        out["severity_counts"][sev] = n
    if with_findings:
        out["findings"] = [json.loads(x[0]) for x in conn.execute(
            "SELECT finding_json FROM findings WHERE run_id = ? ORDER BY number", (run_id,))]
    return out


def list_runs(conn: sqlite3.Connection, plan_id: str) -> list[dict]:
    rows = conn.execute("SELECT run_id FROM check_runs WHERE plan_id = ? ORDER BY created_at DESC, run_id",
                        (plan_id,)).fetchall()
    return [get_run(conn, r["run_id"], with_findings=False) for r in rows]
