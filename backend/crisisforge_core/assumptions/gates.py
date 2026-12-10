"""The trust gates between Claude's output and the database.

Gate 1  schema            (schema.py)
Gate 2a the quote must exist, word for word, on the page it cites (token-level; case and punctuation ignored)
Gate 2b every place and number the submission names must appear in the quote
Gate 2c the statement and subject must not carry personal contact details (emails, phone numbers)

Nothing is trusted because Claude said it; a submission is accepted only if the page itself bears it out. Even
accepted assumptions are only AI_EXTRACTED: a human confirms them in the workbench (milestone 3).
Whether Claude *understood* the quote correctly is not something code can prove, which is why the quote is
always shown beside the statement.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import ValidationError

from crisisforge_core.ingest import store
from crisisforge_core.ingest.pdf import Word
from crisisforge_core.ingest.search import find_phrase, tokens_of
from crisisforge_core.assumptions.schema import EMAIL, PHONE, AssumptionSubmission


@dataclass
class Outcome:
    accepted: bool
    status: str  # accepted | duplicate | rejected
    gate: int | None = None
    code: str | None = None
    detail: str | None = None
    errors: list[dict] = field(default_factory=list)
    assumption_id: int | None = None
    hint: str | None = None

    def as_dict(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if v not in (None, [])} | {"accepted": self.accepted}


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _contains(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return n > 0 and any(haystack[i:i + n] == needle for i in range(len(haystack) - n + 1))


def closest_text(words: list[Word], phrase: str, max_words: int = 40) -> str | None:
    """The stretch of page text sharing the most words with the phrase: a hint for a rejected quote."""
    wanted = set(tokens_of(phrase))
    if not wanted or not words:
        return None
    window = min(max(len(tokens_of(phrase)), 5), max_words)
    best_score, best_start = 0, 0
    for i in range(max(1, len(words) - window + 1)):
        score = len(wanted & {t for w in words[i:i + window] for t in tokens_of(w.text)})
        if score > best_score:
            best_score, best_start = score, i
    if best_score < max(2, len(wanted) // 4):
        return None
    return " ".join(w.text for w in words[best_start:best_start + window])


def _reject(conn: sqlite3.Connection, plan_id: str, payload, gate: int, code: str, detail: str,
            errors: list[dict] | None = None, hint: str | None = None) -> Outcome:
    with conn:
        conn.execute("INSERT INTO rejected_submissions (plan_id, gate, code, detail, payload_json, created_at) "
                     "VALUES (?,?,?,?,?,?)", (plan_id, gate, code, detail, json.dumps(payload, default=str)[:4000], _now()))
    return Outcome(False, "rejected", gate, code, detail, errors or [], hint=hint)


def submit(conn: sqlite3.Connection, payload: dict, source: str = "api") -> Outcome:
    plan_id = str(payload.get("plan_id", ""))[:64] if isinstance(payload, dict) else ""
    # Gate 1: shape
    try:
        sub = AssumptionSubmission.model_validate(payload)
    except ValidationError as exc:
        errors = [{"field": ".".join(str(p) for p in e["loc"]), "problem": e["msg"]} for e in exc.errors()]
        return _reject(conn, plan_id, payload, 1, "SCHEMA", "the submission does not match the schema", errors)

    if store.get_plan(conn, sub.plan_id) is None:
        return Outcome(False, "rejected", 1, "PLAN_NOT_FOUND", f"no plan {sub.plan_id!r}")
    page = store.get_page(conn, sub.plan_id, sub.page)
    if page is None:
        return Outcome(False, "rejected", 1, "PAGE_NOT_FOUND", f"plan {sub.plan_id} has no page {sub.page}")

    # Gate 2a: the quote is on the cited page
    words = store.get_words(conn, sub.plan_id, sub.page)
    matches = find_phrase(words, sub.quote, page_no=sub.page)
    if not matches:
        elsewhere = [m.page_no for m in store.search_plan(conn, sub.plan_id, sub.quote, limit=3)]
        detail = "the quote does not appear on this page, word for word"
        if elsewhere:
            detail += f"; it does appear on page(s) {sorted(set(elsewhere))}: cite the right page"
        elif page["kind"] == "image":
            detail += "; this page is a map or figure, so only its printed caption text can be quoted"
        return _reject(conn, sub.plan_id, payload, 2, "QUOTE_NOT_ON_PAGE", detail,
                       hint=closest_text(words, sub.quote))

    # Gate 2b: places and numbers must come from the quote
    quote_tokens = tokens_of(sub.quote)
    missing_places = [p for p in sub.places if not _contains(quote_tokens, tokens_of(p))]
    if missing_places:
        return _reject(conn, sub.plan_id, payload, 2, "PLACE_NOT_IN_QUOTE",
                       f"these places are not in the quote: {missing_places}. Extend the quote to include them "
                       "or remove them", hint=None)
    missing_numbers = [n.value for n in sub.numbers if not _contains(quote_tokens, tokens_of(n.value))]
    if missing_numbers:
        return _reject(conn, sub.plan_id, payload, 2, "NUMBER_NOT_IN_QUOTE",
                       f"these numbers are not in the quote: {missing_numbers}")

    # Gate 2c: no personal contact details in what we restate
    for label, text in (("subject", sub.subject), ("statement", sub.statement)):
        if EMAIL.search(text) or PHONE.search(text):
            return _reject(conn, sub.plan_id, payload, 2, "PII_IN_STATEMENT",
                           f"the {label} contains an email address or phone number; refer to the role instead")

    first = matches[0]
    quote_key = hashlib.sha256(" ".join(quote_tokens).encode()).hexdigest()[:16]
    existing = conn.execute("SELECT assumption_id FROM assumptions WHERE plan_id=? AND page_no=? AND kind=? "
                            "AND subject=? AND quote_key=?",
                            (sub.plan_id, sub.page, sub.kind.value, sub.subject, quote_key)).fetchone()
    if existing:
        return Outcome(False, "duplicate", detail="already recorded", assumption_id=existing["assumption_id"])
    with conn:
        cur = conn.execute(
            "INSERT INTO assumptions (plan_id, page_no, kind, subject, statement, quote, quote_key, start_word, "
            "end_word, match_count, places_json, numbers_json, checks_json, ambiguity, source, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (sub.plan_id, sub.page, sub.kind.value, sub.subject, sub.statement, first.text, quote_key,
             first.start_word, first.end_word, len(matches), json.dumps(sub.places),
             json.dumps([n.model_dump() for n in sub.numbers]), json.dumps(sub.checks), sub.ambiguity,
             source, _now()))
    return Outcome(True, "accepted", assumption_id=cur.lastrowid,
                   detail=("quote appears more than once on the page; the first occurrence is highlighted"
                           if len(matches) > 1 else None))
