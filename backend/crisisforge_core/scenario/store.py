"""Saved scenario configurations: immutable and content-addressed, so a later check can name exactly what it used.

A scenario's id is the SHA-256 of its canonical configuration (kind, parameters and the hashes of its input data).
Saving the same configuration twice returns the same id; a different stage or different data gives a new id. Rows can
never be edited or deleted (SQLite triggers), like the audit log.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

from crisisforge_core.scenario.fema import SCENARIO_ZONES

KINDS = ("fema_1pct", "fema_0_2pct", "synthetic_hand")

SQL = """
CREATE TABLE IF NOT EXISTS scenarios (
    scenario_id  TEXT PRIMARY KEY,
    area_id      TEXT NOT NULL,
    kind         TEXT NOT NULL CHECK (kind IN ('fema_1pct', 'fema_0_2pct', 'synthetic_hand')),
    config_json  TEXT NOT NULL,
    provenance   TEXT NOT NULL,
    label        TEXT NOT NULL,
    created_by   TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS scenarios_no_update BEFORE UPDATE ON scenarios
BEGIN SELECT RAISE(ABORT, 'scenarios are immutable'); END;
CREATE TRIGGER IF NOT EXISTS scenarios_no_delete BEFORE DELETE ON scenarios
BEGIN SELECT RAISE(ABORT, 'scenarios are immutable'); END;
"""

FEMA_LABEL = ("FEMA regulatory flood zones (AUTHORITATIVE, via the Esri Living Atlas mirror). Annual-chance zones, "
              "not a forecast of a specific storm, no depths.")


class ScenarioError(ValueError):
    pass


def canonical(config: dict) -> str:
    return json.dumps(config, sort_keys=True, separators=(",", ":"))


def build_config(kind: str, area_id: str, *, stage_m: float | None, flood_sha256: str | None,
                 hand_meta: dict | None) -> tuple[dict, str, str]:
    """(config, provenance, label) for a scenario, or ScenarioError if it cannot be defined from the data at hand."""
    if kind not in KINDS:
        raise ScenarioError(f"kind must be one of {', '.join(KINDS)}")
    if kind.startswith("fema"):
        if stage_m is not None:
            raise ScenarioError("FEMA scenarios have no stage")
        if not flood_sha256:
            raise ScenarioError("flood zones are not in the manifest")
        config = {"kind": kind, "area_id": area_id, "zones": list(SCENARIO_ZONES[kind]),
                  "inputs": {"flood_zones_sha256": flood_sha256}}
        return config, "AUTHORITATIVE", FEMA_LABEL
    if hand_meta is None:
        raise ScenarioError("the HAND model is not built: run scripts/build_hand.py")
    if stage_m is None:
        raise ScenarioError("a synthetic scenario needs stage_m")
    p = hand_meta["params"]
    steps = stage_m / 0.05
    if not (0 <= stage_m <= p["stage_max_m"]) or abs(steps - round(steps)) > 1e-6:
        raise ScenarioError(f"stage_m must be a multiple of 0.05 between 0 and {p['stage_max_m']}")
    config = {"kind": kind, "area_id": area_id, "stage_m": round(stage_m, 2), "algorithm": hand_meta["algorithm"],
              "model_params": p, "inputs": {"hand_tif_sha256": hand_meta["outputs"]["hand_tif_sha256"],
                                            **hand_meta["inputs"]}}
    return config, "SYNTHETIC", hand_meta["label"]


def save(conn: sqlite3.Connection, kind: str, area_id: str, *, created_by: str, stage_m: float | None = None,
         flood_sha256: str | None = None, hand_meta: dict | None = None) -> dict:
    created_by = (created_by or "").strip()
    if not created_by:
        raise ScenarioError("created_by is required")
    config, provenance, label = build_config(kind, area_id, stage_m=stage_m, flood_sha256=flood_sha256,
                                             hand_meta=hand_meta)
    sid = hashlib.sha256(canonical(config).encode()).hexdigest()[:16]
    conn.execute(
        "INSERT OR IGNORE INTO scenarios VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (sid, area_id, kind, canonical(config), provenance, label, created_by[:80],
         datetime.now(timezone.utc).isoformat(timespec="seconds")))
    conn.commit()
    return get(conn, sid)


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["config"] = json.loads(d.pop("config_json"))
    return d


def get(conn: sqlite3.Connection, scenario_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM scenarios WHERE scenario_id = ?", (scenario_id,)).fetchone()
    return _row(r) if r else None


def list_all(conn: sqlite3.Connection, area_id: str | None = None) -> list[dict]:
    q, args = "SELECT * FROM scenarios", ()
    if area_id:
        q, args = q + " WHERE area_id = ?", (area_id,)
    return [_row(r) for r in conn.execute(q + " ORDER BY created_at, scenario_id", args)]
