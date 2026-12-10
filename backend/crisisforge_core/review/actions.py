"""Human review actions. Every action and its audit record are written in one transaction.

Rules (enforced here, not only in the UI):
  * a reviewer name is required for every action;
  * rejecting needs a reason; a correction is only allowed when verifying;
  * the AI's original statement is never overwritten: a correction is stored beside it;
  * a location can only be placed for kinds that have one, and only inside the analysis area,
    because nothing outside it has the data to be checked;
  * placing a location does not verify the assumption (they are separate decisions).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from shapely.geometry import Point

from crisisforge_core.assumptions.schema import EMAIL, PHONE, Kind

PLACEABLE_KINDS = {"shelter", "critical_facility", "staging_area"}
STATUS_FOR = {"verified": "HUMAN_VERIFIED", "rejected": "HUMAN_REJECTED"}
LOCATION_METHODS = {"osm_candidate", "geocoder_candidate", "manual"}


class ReviewError(ValueError):
    """The request breaks a review rule; the message says which."""


class NotFound(LookupError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _clean(text: str | None, field: str, max_len: int, required: bool = False) -> str | None:
    text = (text or "").strip()
    if required and not text:
        raise ReviewError(f"{field} is required")
    if len(text) > max_len:
        raise ReviewError(f"{field} must be at most {max_len} characters")
    return text or None


def _assumption(conn: sqlite3.Connection, plan_id: str, assumption_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM assumptions WHERE plan_id = ? AND assumption_id = ?",
                       (plan_id, assumption_id)).fetchone()
    if row is None:
        raise NotFound(f"no assumption {assumption_id} in plan {plan_id}")
    return row


def _audit(conn: sqlite3.Connection, plan_id: str, assumption_id: int | None, action: str, actor: str,
           detail: dict) -> None:
    conn.execute("INSERT INTO audit_log (plan_id, assumption_id, action, actor, detail_json, at) VALUES (?,?,?,?,?,?)",
                 (plan_id, assumption_id, action, actor, json.dumps(detail, sort_keys=True), _now()))


def review(conn: sqlite3.Connection, plan_id: str, assumption_id: int, *, decision: str, reviewer: str,
           note: str | None = None, corrected_statement: str | None = None,
           corrected_kind: str | None = None) -> dict:
    row = _assumption(conn, plan_id, assumption_id)
    if decision not in STATUS_FOR:
        raise ReviewError("decision must be 'verified' or 'rejected'")
    reviewer = _clean(reviewer, "reviewer", 80, required=True)
    note = _clean(note, "note", 1000, required=(decision == "rejected"))
    corrected_statement = _clean(corrected_statement, "corrected_statement", 400)
    corrected_kind = _clean(corrected_kind, "corrected_kind", 40)
    if decision == "rejected" and (corrected_statement or corrected_kind):
        raise ReviewError("a correction can only be given when verifying")
    if corrected_kind is not None and corrected_kind not in {k.value for k in Kind}:
        raise ReviewError(f"unknown kind {corrected_kind!r}")
    if corrected_kind == row["kind"]:
        corrected_kind = None
    if corrected_statement == row["statement"]:
        corrected_statement = None
    if corrected_statement and (EMAIL.search(corrected_statement) or PHONE.search(corrected_statement)):
        raise ReviewError("the corrected statement contains an email address or phone number")
    previous = conn.execute("SELECT * FROM reviews WHERE assumption_id = ?", (assumption_id,)).fetchone()
    with conn:
        conn.execute("INSERT OR REPLACE INTO reviews VALUES (?,?,?,?,?,?,?)",
                     (assumption_id, decision, corrected_statement, corrected_kind, note, reviewer, _now()))
        conn.execute("UPDATE assumptions SET status = ? WHERE assumption_id = ?", (STATUS_FOR[decision], assumption_id))
        _audit(conn, plan_id, assumption_id, f"review.{decision}", reviewer,
               {"note": note, "corrected_statement": corrected_statement, "corrected_kind": corrected_kind,
                "previous_status": row["status"], "previous_decision": previous["decision"] if previous else None})
    return {"assumption_id": assumption_id, "status": STATUS_FOR[decision]}


def reopen(conn: sqlite3.Connection, plan_id: str, assumption_id: int, *, reviewer: str, note: str | None = None) -> dict:
    row = _assumption(conn, plan_id, assumption_id)
    reviewer = _clean(reviewer, "reviewer", 80, required=True)
    if row["status"] == "AI_EXTRACTED":
        raise ReviewError("this assumption has not been reviewed")
    with conn:
        conn.execute("DELETE FROM reviews WHERE assumption_id = ?", (assumption_id,))
        conn.execute("UPDATE assumptions SET status = 'AI_EXTRACTED' WHERE assumption_id = ?", (assumption_id,))
        _audit(conn, plan_id, assumption_id, "review.reopen", reviewer,
               {"note": _clean(note, "note", 1000), "previous_status": row["status"]})
    return {"assumption_id": assumption_id, "status": "AI_EXTRACTED"}


def place(conn: sqlite3.Connection, plan_id: str, assumption_id: int, *, lon: float, lat: float, method: str,
          reviewer: str, area_geom, city_geom, source_ref: str | None = None, label: str | None = None,
          note: str | None = None) -> dict:
    row = _assumption(conn, plan_id, assumption_id)
    kind = conn.execute("SELECT COALESCE(corrected_kind, ?) FROM reviews WHERE assumption_id = ?",
                        (row["kind"], assumption_id)).fetchone()
    kind = kind[0] if kind else row["kind"]
    if kind not in PLACEABLE_KINDS:
        raise ReviewError(f"a {kind} assumption has no single location to place")
    if method not in LOCATION_METHODS:
        raise ReviewError(f"method must be one of {sorted(LOCATION_METHODS)}")
    reviewer = _clean(reviewer, "reviewer", 80, required=True)
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ReviewError("longitude/latitude out of range")
    point = Point(lon, lat)
    if not area_geom.contains(point):
        raise ReviewError("the point is outside the analysis area (city plus 2 km), so it could not be checked")
    previous = conn.execute("SELECT lon, lat, method FROM locations WHERE assumption_id = ?", (assumption_id,)).fetchone()
    values = (assumption_id, round(lon, 7), round(lat, 7), method, _clean(source_ref, "source_ref", 120),
              _clean(label, "label", 200), int(area_geom.contains(point)), int(city_geom.contains(point)),
              _clean(note, "note", 1000), reviewer, _now())
    with conn:
        conn.execute("INSERT OR REPLACE INTO locations VALUES (?,?,?,?,?,?,?,?,?,?,?)", values)
        _audit(conn, plan_id, assumption_id, "location.place", reviewer,
               {"lon": values[1], "lat": values[2], "method": method, "source_ref": values[4], "label": values[5],
                "previous": dict(previous) if previous else None})
    return {"assumption_id": assumption_id, "lon": values[1], "lat": values[2], "inside_city": bool(values[7])}


def unplace(conn: sqlite3.Connection, plan_id: str, assumption_id: int, *, reviewer: str) -> dict:
    _assumption(conn, plan_id, assumption_id)
    reviewer = _clean(reviewer, "reviewer", 80, required=True)
    previous = conn.execute("SELECT lon, lat, method FROM locations WHERE assumption_id = ?", (assumption_id,)).fetchone()
    if previous is None:
        raise ReviewError("no location to remove")
    with conn:
        conn.execute("DELETE FROM locations WHERE assumption_id = ?", (assumption_id,))
        _audit(conn, plan_id, assumption_id, "location.remove", reviewer, {"previous": dict(previous)})
    return {"assumption_id": assumption_id, "removed": True}


def history(conn: sqlite3.Connection, plan_id: str, assumption_id: int | None = None, limit: int = 200) -> list[dict]:
    sql, args = "SELECT * FROM audit_log WHERE plan_id = ?", [plan_id]
    if assumption_id is not None:
        sql += " AND assumption_id = ?"
        args.append(assumption_id)
    rows = conn.execute(sql + " ORDER BY event_id DESC LIMIT ?", [*args, limit])
    return [{**dict(r), "detail": json.loads(r["detail_json"])} for r in rows]


def summary(conn: sqlite3.Connection, plan_id: str) -> dict:
    status = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) n FROM assumptions WHERE plan_id = ? GROUP BY status", (plan_id,))}
    rows = conn.execute(
        "SELECT a.status, COALESCE(r.corrected_kind, a.kind) kind, l.assumption_id IS NOT NULL placed "
        "FROM assumptions a LEFT JOIN reviews r USING (assumption_id) LEFT JOIN locations l USING (assumption_id) "
        "WHERE a.plan_id = ?", (plan_id,)).fetchall()
    placeable = [r for r in rows if r["kind"] in PLACEABLE_KINDS and r["status"] != "HUMAN_REJECTED"]
    ready = [r for r in placeable if r["status"] == "HUMAN_VERIFIED" and r["placed"]]
    return {"by_status": status, "total": len(rows), "reviewed": len(rows) - status.get("AI_EXTRACTED", 0),
            "placeable": len(placeable), "placed": sum(1 for r in placeable if r["placed"]),
            "ready_for_checks": len(ready)}
