"""Narratives about a run: every submission is linted (Gate 3) and kept, accepted or rejected, so the gate's
decisions can be audited. Narratives are separate from findings and can never change one."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone

from crisisforge_core.checks import engine
from crisisforge_core.narrative.lint import lint, run_findings

SQL = """
CREATE TABLE IF NOT EXISTS narratives (
    narrative_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    author        TEXT NOT NULL,
    text          TEXT NOT NULL,
    status        TEXT NOT NULL CHECK (status IN ('accepted', 'rejected')),
    cited_json    TEXT NOT NULL,
    problems_json TEXT NOT NULL,
    lint_version  TEXT NOT NULL,
    created_at    TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS narratives_no_update BEFORE UPDATE ON narratives
BEGIN SELECT RAISE(ABORT, 'narratives are immutable'); END;
CREATE TRIGGER IF NOT EXISTS narratives_no_delete BEFORE DELETE ON narratives
BEGIN SELECT RAISE(ABORT, 'narratives are immutable'); END;
"""


class NarrativeError(ValueError):
    pass


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["cited"] = json.loads(d.pop("cited_json"))
    d["problems"] = json.loads(d.pop("problems_json"))
    d["ai_written"] = d["author"].lower().startswith("claude")
    return d


def submit(conn: sqlite3.Connection, run_id: str, text: str, author: str, gazetteer: Iterable[str] = ()) -> dict:
    author = (author or "").strip()[:80]
    if not author:
        raise NarrativeError("an author is required")
    run = engine.get_run(conn, run_id)
    if run is None:
        raise NarrativeError(f"no run {run_id!r}")
    result = lint(text, run_findings(run), gazetteer=gazetteer)
    with conn:
        cur = conn.execute(
            "INSERT INTO narratives (run_id, author, text, status, cited_json, problems_json, lint_version, created_at) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (run_id, author, (text or "")[:20000], "accepted" if result.accepted else "rejected",
             json.dumps(result.cited), json.dumps([p.as_dict() for p in result.problems]), result.lint_version,
             datetime.now(timezone.utc).replace(microsecond=0).isoformat()))
    return {**get(conn, cur.lastrowid), "accepted": result.accepted}


def get(conn: sqlite3.Connection, narrative_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM narratives WHERE narrative_id = ?", (narrative_id,)).fetchone()
    return None if r is None else _row(r)


def for_run(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    return [_row(r) for r in conn.execute("SELECT * FROM narratives WHERE run_id = ? ORDER BY narrative_id DESC",
                                          (run_id,))]
