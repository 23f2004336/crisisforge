"""Reading assumptions back, with the highlight rectangles that show where each quote sits on its page."""

from __future__ import annotations

import json
import sqlite3

from crisisforge_core.ingest import store
from crisisforge_core.ingest.search import line_rects


def _row_to_dict(conn: sqlite3.Connection, row: sqlite3.Row, size: tuple[float, float]) -> dict:
    words = [w for w in store.get_words(conn, row["plan_id"], row["page_no"])
             if row["start_word"] <= w.idx <= row["end_word"]]
    width, height = size
    rects = [{"points": {"x0": r.x0, "top": r.top, "x1": r.x1, "bottom": r.bottom},
              "fraction": {"left": round(r.x0 / width, 5), "top": round(r.top / height, 5),
                           "right": round(r.x1 / width, 5), "bottom": round(r.bottom / height, 5)}}
             for r in line_rects(words)]
    return {"assumption_id": row["assumption_id"], "plan_id": row["plan_id"], "page": row["page_no"],
            "kind": row["kind"], "subject": row["subject"], "statement": row["statement"], "quote": row["quote"],
            "places": json.loads(row["places_json"]), "numbers": json.loads(row["numbers_json"]),
            "checks": json.loads(row["checks_json"]), "ambiguity": row["ambiguity"], "status": row["status"],
            "quote_occurrences_on_page": row["match_count"], "source": row["source"],
            "created_at": row["created_at"], "rects": rects, **_review_fields(conn, row)}


def _review_fields(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    """The human layer: review decision, correction and location. The AI's own text is never replaced."""
    review = conn.execute("SELECT decision, corrected_statement, corrected_kind, note, reviewer, reviewed_at "
                          "FROM reviews WHERE assumption_id = ?", (row["assumption_id"],)).fetchone()
    loc = conn.execute("SELECT lon, lat, method, source_ref, label, inside_analysis_area, inside_city, note, reviewer, "
                       "placed_at FROM locations WHERE assumption_id = ?", (row["assumption_id"],)).fetchone()
    review = dict(review) if review else None
    loc = dict(loc) if loc else None
    if loc:
        loc["inside_analysis_area"], loc["inside_city"] = bool(loc["inside_analysis_area"]), bool(loc["inside_city"])
    return {"review": review, "location": loc,
            "effective_kind": (review or {}).get("corrected_kind") or row["kind"],
            "effective_statement": (review or {}).get("corrected_statement") or row["statement"]}


def list_assumptions(conn: sqlite3.Connection, plan_id: str, page: int | None = None, kind: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM assumptions WHERE plan_id = ?", [plan_id]
    if page is not None:
        sql += " AND page_no = ?"
        args.append(page)
    if kind is not None:
        sql += " AND kind = ?"
        args.append(kind)
    sizes = {r["page_no"]: (r["width"], r["height"]) for r in conn.execute(
        "SELECT page_no, width, height FROM pages WHERE plan_id = ?", (plan_id,))}
    rows = conn.execute(sql + " ORDER BY page_no, start_word, assumption_id", args).fetchall()
    return [_row_to_dict(conn, r, sizes[r["page_no"]]) for r in rows]


def get_assumption(conn: sqlite3.Connection, plan_id: str, assumption_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM assumptions WHERE plan_id = ? AND assumption_id = ?",
                       (plan_id, assumption_id)).fetchone()
    if row is None:
        return None
    page = store.get_page(conn, plan_id, row["page_no"])
    return _row_to_dict(conn, row, (page["width"], page["height"]))


def coverage(conn: sqlite3.Connection, plan_id: str) -> list[dict]:
    """Per page: its kind, size and how many assumptions cite it. Tells a reader what is still unread."""
    counts = {r["page_no"]: r["n"] for r in conn.execute(
        "SELECT page_no, COUNT(*) AS n FROM assumptions WHERE plan_id = ? GROUP BY page_no", (plan_id,))}
    return [{"page": r["page_no"], "kind": r["kind"], "words": r["n_words"], "assumptions": counts.get(r["page_no"], 0)}
            for r in conn.execute("SELECT page_no, kind, n_words FROM pages WHERE plan_id = ? ORDER BY page_no", (plan_id,))]


def list_rejections(conn: sqlite3.Connection, plan_id: str, limit: int = 100) -> list[dict]:
    rows = conn.execute("SELECT gate, code, detail, created_at FROM rejected_submissions WHERE plan_id = ? "
                        "ORDER BY rejection_id DESC LIMIT ?", (plan_id, limit))
    return [dict(r) for r in rows]


def rejection_summary(conn: sqlite3.Connection, plan_id: str) -> dict[str, int]:
    return {r["code"]: r["n"] for r in conn.execute(
        "SELECT code, COUNT(*) AS n FROM rejected_submissions WHERE plan_id = ? GROUP BY code", (plan_id,))}
