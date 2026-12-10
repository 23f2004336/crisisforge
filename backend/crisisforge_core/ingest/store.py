"""SQLite storage for plans, pages and word boxes (stdlib sqlite3, no ORM).

A plan's identity is the first 12 hex characters of its file's SHA-256, so uploading the same file twice
yields the same plan, and a changed plan is a different plan (versions arrive in milestone 7).
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from crisisforge_core.config import PROJECT_ROOT
from crisisforge_core.ingest.pdf import EXTRACTOR, IngestError, PageData, Word, extract_pages
from crisisforge_core.ingest.search import Match, find_phrase

SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
    plan_id           TEXT PRIMARY KEY,
    sha256            TEXT NOT NULL UNIQUE,
    title             TEXT NOT NULL,
    source_url        TEXT,
    original_filename TEXT,
    pdf_path          TEXT NOT NULL,
    page_count        INTEGER NOT NULL,
    extractor         TEXT NOT NULL,
    ingested_at       TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    plan_id    TEXT NOT NULL REFERENCES plans(plan_id) ON DELETE CASCADE,
    page_no    INTEGER NOT NULL,
    width      REAL NOT NULL,
    height     REAL NOT NULL,
    rotation   INTEGER NOT NULL,
    n_words    INTEGER NOT NULL,
    n_chars    INTEGER NOT NULL,
    n_images   INTEGER NOT NULL,
    n_graphics INTEGER NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('text', 'image', 'blank')),
    text       TEXT NOT NULL,
    PRIMARY KEY (plan_id, page_no)
);
CREATE TABLE IF NOT EXISTS words (
    plan_id TEXT NOT NULL,
    page_no INTEGER NOT NULL,
    idx     INTEGER NOT NULL,
    text    TEXT NOT NULL,
    x0 REAL NOT NULL, top REAL NOT NULL, x1 REAL NOT NULL, bottom REAL NOT NULL,
    PRIMARY KEY (plan_id, page_no, idx),
    FOREIGN KEY (plan_id, page_no) REFERENCES pages(plan_id, page_no) ON DELETE CASCADE
);
"""

# A running header ("Flood Response & Evacuation Plan ... City of Leon Valley, TX", page number) is ~11 words.
BLANK_MAX_WORDS = 15
IMAGE_PAGE_MAX_WORDS = 80


def classify_page(n_words: int, n_images: int, n_graphics: int) -> str:
    """'blank' (header only), 'image' (a map, figure or scan: needs vision), or 'text'.

    Calibrated on the Leon Valley plan: its 4 map pages carry 1-3 raster images and 11-57 words; its one
    blank page has 11 words, no image and one graphic (the header rule).
    """
    if n_images > 0 and n_words < IMAGE_PAGE_MAX_WORDS:
        return "image"
    if n_images == 0 and n_words <= BLANK_MAX_WORDS and n_graphics <= 3:
        return "blank"
    return "text"


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI may create the connection and use it on different pool threads, but
    # each connection serves exactly one request at a time.
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    from crisisforge_core.assumptions.schema_sql import REVIEW_SQL, SQL as ASSUMPTION_SQL  # local: no import cycle

    conn.executescript(ASSUMPTION_SQL)
    conn.executescript(REVIEW_SQL)
    from crisisforge_core.scenario.store import SQL as SCENARIO_SQL

    conn.executescript(SCENARIO_SQL)
    from crisisforge_core.checks.engine import SQL as CHECKS_SQL, migrate

    conn.executescript(CHECKS_SQL)
    migrate(conn)
    from crisisforge_core.network.match import SQL as ROUTES_SQL

    conn.executescript(ROUTES_SQL)
    from crisisforge_core.plans.versions import SQL as VERSIONS_SQL
    from crisisforge_core.narrative.store import SQL as NARRATIVE_SQL

    conn.executescript(VERSIONS_SQL)
    conn.executescript(NARRATIVE_SQL)
    return conn


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _stored_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        return resolved.relative_to(PROJECT_ROOT).as_posix()  # portable if the project folder moves
    except ValueError:
        return str(resolved)


def resolve_pdf_path(stored: str) -> Path:
    path = Path(stored)
    return path if path.is_absolute() else PROJECT_ROOT / path


@dataclass(frozen=True)
class IngestResult:
    plan_id: str
    created: bool


def ingest_plan(conn: sqlite3.Connection, pdf_path: Path, *, title: str | None = None,
                source_url: str | None = None, original_filename: str | None = None,
                force: bool = False) -> IngestResult:
    """Extract and store a plan. Idempotent: the same bytes are never stored twice (unless ``force``)."""
    digest = sha256_of(pdf_path)
    plan_id = digest[:12]
    exists = conn.execute("SELECT 1 FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    if exists and not force:
        return IngestResult(plan_id, created=False)

    pages = extract_pages(pdf_path)  # raises IngestError before anything is written
    plan_title = (title or "").strip() or _title_from(pages) or pdf_path.stem
    with conn:  # one transaction: all of the plan or none of it
        if exists:
            conn.execute("DELETE FROM plans WHERE plan_id = ?", (plan_id,))
        conn.execute(
            "INSERT INTO plans VALUES (?,?,?,?,?,?,?,?,?)",
            (plan_id, digest, plan_title, source_url, original_filename, _stored_path(pdf_path), len(pages),
             EXTRACTOR, datetime.now(timezone.utc).replace(microsecond=0).isoformat()))
        for page in pages:
            conn.execute(
                "INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (plan_id, page.page_no, page.width, page.height, page.rotation, len(page.words), len(page.text),
                 page.n_images, page.n_graphics, classify_page(len(page.words), page.n_images, page.n_graphics),
                 page.text))
            conn.executemany(
                "INSERT INTO words VALUES (?,?,?,?,?,?,?,?)",
                [(plan_id, page.page_no, w.idx, w.text, w.x0, w.top, w.x1, w.bottom) for w in page.words])
    return IngestResult(plan_id, created=True)


def _title_from(pages: list[PageData]) -> str | None:
    """First substantial line of page 1, skipping running-header lines (lines that also open page 2)."""
    squash = lambda s: " ".join(s.split())  # noqa: E731
    headers = {squash(line) for line in pages[1].text.splitlines()} if len(pages) > 1 else set()
    for line in pages[0].text.splitlines():
        line = squash(line)
        if line not in headers and len(line) >= 8 and any(c.isalpha() for c in line):
            return line[:200]
    return None


def list_plans(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute("SELECT plan_id, title, page_count, ingested_at FROM plans ORDER BY ingested_at DESC")
    return [dict(r) for r in rows]


def get_plan(conn: sqlite3.Connection, plan_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
    if row is None:
        return None
    plan = dict(row)
    plan["pages"] = [dict(r) for r in conn.execute(
        "SELECT page_no, width, height, rotation, n_words, n_chars, n_images, n_graphics, kind "
        "FROM pages WHERE plan_id = ? ORDER BY page_no", (plan_id,))]
    return plan


def get_page(conn: sqlite3.Connection, plan_id: str, page_no: int) -> dict | None:
    row = conn.execute("SELECT * FROM pages WHERE plan_id = ? AND page_no = ?", (plan_id, page_no)).fetchone()
    return dict(row) if row else None


def get_words(conn: sqlite3.Connection, plan_id: str, page_no: int) -> list[Word]:
    rows = conn.execute("SELECT idx, text, x0, top, x1, bottom FROM words WHERE plan_id = ? AND page_no = ? "
                        "ORDER BY idx", (plan_id, page_no))
    return [Word(r["idx"], r["text"], r["x0"], r["top"], r["x1"], r["bottom"]) for r in rows]


def search_plan(conn: sqlite3.Connection, plan_id: str, phrase: str, page_no: int | None = None,
                limit: int = 50) -> list[Match]:
    """Find a phrase in one page or across the whole plan (page order, then reading order)."""
    if page_no is not None:
        page_numbers = [page_no]
    else:
        page_numbers = [r["page_no"] for r in conn.execute(
            "SELECT page_no FROM pages WHERE plan_id = ? ORDER BY page_no", (plan_id,))]
    found: list[Match] = []
    for number in page_numbers:
        found.extend(find_phrase(get_words(conn, plan_id, number), phrase, page_no=number, limit=limit - len(found)))
        if len(found) >= limit:
            break
    return found


__all__ = ["IngestError", "IngestResult", "classify_page", "connect", "get_page", "get_plan", "get_words",
           "ingest_plan", "list_plans", "resolve_pdf_path", "search_plan", "sha256_of"]
