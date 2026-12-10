"""Plan versions and amendments: the fix-and-re-run loop.

A plan version is an immutable snapshot of the plan's HUMAN-VERIFIED assumptions (with their locations and traced
routes): exactly what the checks read. Version 1 is the review state when the first amendment is proposed.

An amendment proposes one change to the latest version: move a place (`relocate`), reword an assumption and its
figures (`restate`), add a new assumption (`add`) or drop one (`remove`). Claude may propose amendments (MCP tool
`propose_amendment`), and so may a person, but only a person can accept one. Accepting creates version N+1 =
version N with the change applied. Nothing in the original plan text, the review records or earlier versions changes.
An amended assumption keeps its page and the plan's original quote (so it stays traceable) and carries the
amendment id ("A-3"), which every finding citing it shows.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from crisisforge_core.checks.context import Assumption, Location, load_verified
from crisisforge_core.checks.schema import canonical_json

KINDS = {"shelter", "critical_facility", "staging_area", "road_closure", "evacuation_route", "trigger", "timing",
         "capacity", "communication", "other"}
PLACEABLE = {"shelter", "critical_facility", "staging_area"}
ADDED_ID_BASE = 100_000          # ids of assumptions an amendment adds: 100000 + amendment id

SQL = """
CREATE TABLE IF NOT EXISTS plan_versions (
    plan_id         TEXT NOT NULL,
    version_no      INTEGER NOT NULL,
    parent_no       INTEGER,
    amendment_id    INTEGER,
    note            TEXT NOT NULL,
    records_json    TEXT NOT NULL,
    records_sha256  TEXT NOT NULL,
    created_by      TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    PRIMARY KEY (plan_id, version_no)
);
CREATE TRIGGER IF NOT EXISTS plan_versions_no_update BEFORE UPDATE ON plan_versions
BEGIN SELECT RAISE(ABORT, 'plan versions are immutable'); END;
CREATE TRIGGER IF NOT EXISTS plan_versions_no_delete BEFORE DELETE ON plan_versions
BEGIN SELECT RAISE(ABORT, 'plan versions are immutable'); END;
CREATE TABLE IF NOT EXISTS amendments (
    amendment_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id         TEXT NOT NULL,
    base_version    INTEGER NOT NULL,
    run_id          TEXT,
    finding_key     TEXT,
    change_json     TEXT NOT NULL,
    wording         TEXT NOT NULL,
    rationale       TEXT NOT NULL,
    proposed_by     TEXT NOT NULL,
    proposed_at     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'proposed',
    decided_by      TEXT,
    decided_at      TEXT,
    decision_note   TEXT,
    result_version  INTEGER
);
CREATE TRIGGER IF NOT EXISTS amendments_decided_once BEFORE UPDATE ON amendments
WHEN OLD.status != 'proposed' OR NEW.change_json != OLD.change_json OR NEW.wording != OLD.wording
     OR NEW.base_version != OLD.base_version OR NEW.proposed_by != OLD.proposed_by
BEGIN SELECT RAISE(ABORT, 'an amendment is decided once and its proposal never changes'); END;
CREATE TRIGGER IF NOT EXISTS amendments_no_delete BEFORE DELETE ON amendments
BEGIN SELECT RAISE(ABORT, 'amendments are kept'); END;
"""


class AmendError(ValueError):
    pass


class NewLocation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lon: float = Field(ge=-180, le=180)
    lat: float = Field(ge=-90, le=90)
    label: str = Field(min_length=1, max_length=200)
    source_ref: str | None = Field(default=None, max_length=80, description="OSM reference of the mapped feature")


class Number(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=40)
    unit: str = Field(default="", max_length=40)


class Change(BaseModel):
    """One change to the verified assumptions."""
    model_config = ConfigDict(extra="forbid")
    action: Literal["relocate", "restate", "add", "remove"]
    assumption_id: int | None = None
    statement: str | None = Field(default=None, min_length=1, max_length=1000)
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    kind: str | None = None
    page: int | None = Field(default=None, ge=1)
    places: list[str] | None = None
    numbers: list[Number] | None = None
    location: NewLocation | None = None

    @model_validator(mode="after")
    def _shape(self):
        a = self.action
        if a in ("relocate", "restate", "remove") and self.assumption_id is None:
            raise ValueError(f"{a} needs assumption_id")
        if a == "relocate" and self.location is None:
            raise ValueError("relocate needs location")
        if a == "restate" and self.statement is None:
            raise ValueError("restate needs statement")
        if a == "add":
            if not (self.statement and self.subject and self.kind and self.page):
                raise ValueError("add needs kind, subject, statement and page (where it belongs in the plan)")
            if self.kind not in KINDS:
                raise ValueError(f"kind must be one of {sorted(KINDS)}")
        if a == "remove" and any(v is not None for v in (self.statement, self.subject, self.location, self.places,
                                                         self.numbers)):
            raise ValueError("remove takes only assumption_id")
        return self


# ---- records: the JSON form of an Assumption -------------------------------------------------------------------

def to_record(a: Assumption) -> dict:
    loc = a.location
    return {"id": a.id, "page": a.page, "kind": a.kind, "subject": a.subject, "statement": a.statement,
            "ai_statement": a.ai_statement, "quote": a.quote, "places": list(a.places),
            "numbers": [list(n) for n in a.numbers], "corrected": a.corrected, "reviewer": a.reviewer,
            "location": None if loc is None else {"lon": loc.lon, "lat": loc.lat, "method": loc.method,
                                                  "source_ref": loc.source_ref, "label": loc.label,
                                                  "reviewer": loc.reviewer,
                                                  **({"moved_by": loc.moved_by} if loc.moved_by else {})},
            "route": a.route, "amendment": a.amendment}


def from_record(r: dict) -> Assumption:
    loc = r["location"]
    return Assumption(id=r["id"], page=r["page"], kind=r["kind"], subject=r["subject"], statement=r["statement"],
                      ai_statement=r["ai_statement"], quote=r["quote"], places=tuple(r["places"]),
                      numbers=tuple(tuple(n) for n in r["numbers"]), corrected=r["corrected"], reviewer=r["reviewer"],
                      location=None if loc is None else Location(loc["lon"], loc["lat"], loc["method"],
                                                                 loc["source_ref"], loc["label"], loc["reviewer"],
                                                                 loc.get("moved_by")),
                      route=r["route"], amendment=r.get("amendment"))


def _sha(records: list[dict]) -> str:
    return hashlib.sha256(canonical_json(records).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def apply_change(records: list[dict], change: Change, amendment_id: int, accepted_by: str) -> list[dict]:
    """Version N records + one change -> version N+1 records (pure)."""
    tag = f"A-{amendment_id}"
    out = [dict(r) for r in records]
    if change.action == "add":
        new = {"id": ADDED_ID_BASE + amendment_id, "page": change.page, "kind": change.kind, "subject": change.subject,
               "statement": change.statement, "ai_statement": change.statement,
               "quote": f"Amendment {tag}: {change.statement}", "places": list(change.places or []),
               "numbers": [[n.value, n.unit] for n in change.numbers or []], "corrected": False,
               "reviewer": accepted_by, "location": None, "route": None, "amendment": tag}
        if change.location is not None:
            if change.kind not in PLACEABLE:
                raise AmendError(f"a {change.kind} assumption has no location")
            new["location"] = _location(change.location, accepted_by)
        return sorted(out + [new], key=lambda r: r["id"])
    idx = next((i for i, r in enumerate(out) if r["id"] == change.assumption_id), None)
    if idx is None:
        raise AmendError(f"assumption {change.assumption_id} is not in this version (only verified assumptions are)")
    if change.action == "remove":
        return out[:idx] + out[idx + 1:]
    r = dict(out[idx])
    if change.action == "relocate":
        if r["kind"] not in PLACEABLE:
            raise AmendError(f"a {r['kind']} assumption has no location to move")
        r["location"] = {**_location(change.location, accepted_by), "moved_by": tag}
    if change.statement is not None:
        r["statement"] = change.statement
    if change.subject is not None:
        r["subject"] = change.subject
    if change.places is not None:
        r["places"] = list(change.places)
    if change.numbers is not None:
        r["numbers"] = [[n.value, n.unit] for n in change.numbers]
    r["reviewer"] = accepted_by
    r["amendment"] = tag
    out[idx] = r
    return out


def _location(loc: NewLocation, by: str) -> dict:
    return {"lon": round(loc.lon, 7), "lat": round(loc.lat, 7), "method": "osm_candidate" if loc.source_ref else "manual",
            "source_ref": loc.source_ref, "label": loc.label, "reviewer": by}


# ---- versions ---------------------------------------------------------------------------------------------------

def _version_row(r: sqlite3.Row, with_records: bool = False) -> dict:
    out = {k: r[k] for k in ("plan_id", "version_no", "parent_no", "amendment_id", "note", "records_sha256",
                             "created_by", "created_at")}
    records = json.loads(r["records_json"])
    out["assumptions"] = len(records)
    if with_records:
        out["records"] = records
    return out


def list_versions(conn: sqlite3.Connection, plan_id: str) -> list[dict]:
    return [_version_row(r) for r in conn.execute(
        "SELECT * FROM plan_versions WHERE plan_id = ? ORDER BY version_no", (plan_id,))]


def get_version(conn: sqlite3.Connection, plan_id: str, version_no: int) -> dict | None:
    r = conn.execute("SELECT * FROM plan_versions WHERE plan_id = ? AND version_no = ?", (plan_id, version_no)).fetchone()
    return None if r is None else _version_row(r, with_records=True)


def latest(conn: sqlite3.Connection, plan_id: str) -> dict | None:
    r = conn.execute("SELECT * FROM plan_versions WHERE plan_id = ? ORDER BY version_no DESC LIMIT 1",
                     (plan_id,)).fetchone()
    return None if r is None else _version_row(r, with_records=True)


def assumptions_of(conn: sqlite3.Connection, plan_id: str, version_no: int) -> list[Assumption]:
    v = get_version(conn, plan_id, version_no)
    if v is None:
        raise AmendError(f"plan {plan_id} has no version {version_no}")
    return [from_record(r) for r in v["records"]]


def _insert(conn, plan_id: str, parent: int | None, amendment_id: int | None, note: str, records: list[dict],
            by: str) -> int:
    no = (conn.execute("SELECT MAX(version_no) FROM plan_versions WHERE plan_id = ?", (plan_id,)).fetchone()[0] or 0) + 1
    conn.execute("INSERT INTO plan_versions VALUES (?,?,?,?,?,?,?,?,?)",
                 (plan_id, no, parent, amendment_id, note, canonical_json(records), _sha(records), by, _now()))
    return no


def _accepted_changes(conn, plan_id: str) -> list[tuple[int, Change]]:
    return [(r["amendment_id"], Change.model_validate_json(r["change_json"])) for r in conn.execute(
        "SELECT amendment_id, change_json FROM amendments WHERE plan_id = ? AND status = 'accepted' "
        "ORDER BY result_version", (plan_id,))]


def snapshot_review(conn: sqlite3.Connection, plan_id: str, by: str) -> dict:
    """The current review state with every accepted amendment re-applied in order. Becomes a new version only if
    it differs from the latest one (e.g. more assumptions were verified since)."""
    by = _who(by)
    records = [to_record(a) for a in load_verified(conn, plan_id)]
    for aid, change in _accepted_changes(conn, plan_id):
        decided = conn.execute("SELECT decided_by FROM amendments WHERE amendment_id = ?", (aid,)).fetchone()[0]
        try:
            records = apply_change(records, change, aid, decided)
        except AmendError:
            continue          # its target is no longer verified: the amendment no longer applies
    top = latest(conn, plan_id)
    if top is not None and top["records_sha256"] == _sha(records):
        return {k: v for k, v in top.items() if k != "records"}
    with conn:
        no = _insert(conn, plan_id, None if top is None else top["version_no"], None,
                     "review state" + ("" if top is None else " (refreshed, accepted amendments re-applied)"),
                     records, by)
        _audit(conn, plan_id, "version.snapshot", by, {"version": no, "assumptions": len(records)})
    return {k: v for k, v in get_version(conn, plan_id, no).items() if k != "records"}


# ---- amendments -------------------------------------------------------------------------------------------------

def _who(name: str) -> str:
    name = (name or "").strip()[:80]
    if not name:
        raise AmendError("a name is required")
    return name


def _amendment_row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["change"] = json.loads(d.pop("change_json"))
    d["id"] = f"A-{d['amendment_id']}"
    return d


def get_amendment(conn: sqlite3.Connection, amendment_id: int) -> dict | None:
    r = conn.execute("SELECT * FROM amendments WHERE amendment_id = ?", (amendment_id,)).fetchone()
    return None if r is None else _amendment_row(r)


def list_amendments(conn: sqlite3.Connection, plan_id: str, finding_key: str | None = None) -> list[dict]:
    sql, args = "SELECT * FROM amendments WHERE plan_id = ?", [plan_id]
    if finding_key:
        sql, args = sql + " AND finding_key = ?", args + [finding_key]
    return [_amendment_row(r) for r in conn.execute(sql + " ORDER BY amendment_id", args)]


def is_claude(name: str) -> bool:
    return (name or "").strip().lower().startswith("claude")


class LintRejected(AmendError):
    def __init__(self, problems: list[dict]):
        super().__init__("the rationale failed the citation check (Gate 3): " +
                         "; ".join(p["reason"] for p in problems[:5]))
        self.problems = problems


def propose(conn: sqlite3.Connection, plan_id: str, *, change: Change, wording: str, rationale: str,
            proposed_by: str, run_id: str | None = None, finding_key: str | None = None,
            gazetteer: tuple[str, ...] = ()) -> dict:
    """Store a proposal against the latest version (version 1 is made from the review state if none exists).
    The change is tried on that version now, so a proposal that could never apply is refused at once.
    A proposal from Claude must answer a finding, and its rationale must pass Gate 3 against that finding: every
    number and place in it must be in the finding or in the proposed change itself."""
    proposed_by = _who(proposed_by)
    if is_claude(proposed_by) and not (run_id and finding_key):
        raise AmendError("an amendment Claude proposes must name the finding it answers (run_id and finding)")
    wording, rationale = (wording or "").strip(), (rationale or "").strip()
    if not wording or not rationale:
        raise AmendError("give the amendment wording (as it would read in the plan) and the rationale")
    if latest(conn, plan_id) is None:
        if not load_verified(conn, plan_id):
            raise AmendError("the plan has no verified assumptions yet: verify assumptions before amending")
        snapshot_review(conn, plan_id, proposed_by)
    top = latest(conn, plan_id)
    if not top["records"]:
        raise AmendError("the plan has no verified assumptions yet: verify assumptions before amending")
    if run_id is not None:
        run = conn.execute("SELECT plan_id FROM check_runs WHERE run_id = ?", (run_id,)).fetchone()
        if run is None or run["plan_id"] != plan_id:
            raise AmendError(f"no run {run_id!r} for this plan")
        if finding_key and not conn.execute(
                "SELECT 1 FROM findings WHERE run_id = ? AND json_extract(finding_json, '$.key') = ?",
                (run_id, finding_key)).fetchone():
            raise AmendError(f"run {run_id} has no finding {finding_key!r}")
    apply_change(top["records"], change, 0, proposed_by)          # dry run: raises if it cannot apply
    if is_claude(proposed_by):
        from crisisforge_core.checks import engine
        from crisisforge_core.narrative.lint import lint, run_findings

        findings = run_findings(engine.get_run(conn, run_id))
        fid = next(k for k, f in findings.items() if f["key"] == finding_key)
        extra = " ".join(filter(None, [wording, change.statement, change.subject,
                                       change.location.label if change.location else None,
                                       *(change.places or []), *(n.value for n in change.numbers or [])]))
        result = lint(rationale, findings, gazetteer=gazetteer, implicit=[fid], extra_text=extra)
        if not result.accepted:
            raise LintRejected([p.as_dict() for p in result.problems])
    with conn:
        cur = conn.execute(
            "INSERT INTO amendments (plan_id, base_version, run_id, finding_key, change_json, wording, rationale, "
            "proposed_by, proposed_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (plan_id, top["version_no"], run_id, finding_key, change.model_dump_json(exclude_none=True),
             wording[:2000], rationale[:2000], proposed_by, _now()))
        _audit(conn, plan_id, "amendment.propose", proposed_by, {"amendment": f"A-{cur.lastrowid}",
                                                                 "action": change.action, "finding": finding_key})
    return get_amendment(conn, cur.lastrowid)


def decide(conn: sqlite3.Connection, plan_id: str, amendment_id: int, *, accept: bool, reviewer: str,
           note: str | None = None) -> dict:
    """A person accepts (-> version N+1 = the latest version with the change) or rejects a proposal. If the plan
    has moved on since the proposal, it is accepted only when the assumption it changes is untouched since then,
    so an amendment never silently overrides a later one."""
    reviewer = _who(reviewer)
    a = get_amendment(conn, amendment_id)
    if a is None or a["plan_id"] != plan_id:
        raise AmendError(f"no amendment A-{amendment_id} for this plan")
    if a["status"] != "proposed":
        raise AmendError(f"A-{amendment_id} was already {a['status']}")
    if is_claude(reviewer):
        raise AmendError("only a person can accept or reject an amendment")
    now = _now()
    with conn:
        if not accept:
            conn.execute("UPDATE amendments SET status = 'rejected', decided_by = ?, decided_at = ?, decision_note = ? "
                         "WHERE amendment_id = ?", (reviewer, now, note, amendment_id))
            _audit(conn, plan_id, "amendment.reject", reviewer, {"amendment": f"A-{amendment_id}"})
            return get_amendment(conn, amendment_id)
        top = latest(conn, plan_id)
        change = Change.model_validate(a["change"])
        if top["version_no"] != a["base_version"] and change.assumption_id is not None:
            # the plan moved on since the proposal: fine only if the assumption it changes is exactly as it was then
            was = {r["id"]: r for r in get_version(conn, plan_id, a["base_version"])["records"]}.get(change.assumption_id)
            is_ = {r["id"]: r for r in top["records"]}.get(change.assumption_id)
            if was != is_:
                raise AmendError(f"A-{amendment_id} was written for version {a['base_version']}, and assumption "
                                 f"{change.assumption_id} has changed since (now version {top['version_no']}): "
                                 "propose it again against the latest version")
        records = apply_change(top["records"], change, amendment_id, reviewer)
        no = _insert(conn, plan_id, top["version_no"], amendment_id, f"A-{amendment_id}: {a['wording'][:200]}",
                     records, reviewer)
        conn.execute("UPDATE amendments SET status = 'accepted', decided_by = ?, decided_at = ?, decision_note = ?, "
                     "result_version = ? WHERE amendment_id = ?", (reviewer, now, note, no, amendment_id))
        _audit(conn, plan_id, "amendment.accept", reviewer, {"amendment": f"A-{amendment_id}", "version": no})
    return get_amendment(conn, amendment_id)


def _audit(conn, plan_id: str, action: str, actor: str, detail: dict) -> None:
    from crisisforge_core.review.actions import _audit as audit

    audit(conn, plan_id, None, action, actor, detail)
