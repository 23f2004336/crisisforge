"""SQL for assumption storage. Kept free of imports so ingest.store.connect can load it without cycles."""

SQL = """
CREATE TABLE IF NOT EXISTS assumptions (
    assumption_id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id       TEXT NOT NULL REFERENCES plans(plan_id) ON DELETE CASCADE,
    page_no       INTEGER NOT NULL,
    kind          TEXT NOT NULL,
    subject       TEXT NOT NULL,
    statement     TEXT NOT NULL,
    quote         TEXT NOT NULL,
    quote_key     TEXT NOT NULL,
    start_word    INTEGER NOT NULL,
    end_word      INTEGER NOT NULL,
    match_count   INTEGER NOT NULL,
    places_json   TEXT NOT NULL,
    numbers_json  TEXT NOT NULL,
    checks_json   TEXT NOT NULL,
    ambiguity     TEXT,
    status        TEXT NOT NULL DEFAULT 'AI_EXTRACTED',
    source        TEXT NOT NULL,
    created_at    TEXT NOT NULL,
    UNIQUE (plan_id, page_no, kind, subject, quote_key)
);
CREATE TABLE IF NOT EXISTS rejected_submissions (
    rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id      TEXT NOT NULL,
    gate         INTEGER NOT NULL,
    code         TEXT NOT NULL,
    detail       TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at   TEXT NOT NULL
);
"""

REVIEW_SQL = """
CREATE TABLE IF NOT EXISTS reviews (
    assumption_id       INTEGER PRIMARY KEY REFERENCES assumptions(assumption_id) ON DELETE CASCADE,
    decision            TEXT NOT NULL CHECK (decision IN ('verified', 'rejected')),
    corrected_statement TEXT,
    corrected_kind      TEXT,
    note                TEXT,
    reviewer            TEXT NOT NULL,
    reviewed_at         TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS locations (
    assumption_id        INTEGER PRIMARY KEY REFERENCES assumptions(assumption_id) ON DELETE CASCADE,
    lon                  REAL NOT NULL,
    lat                  REAL NOT NULL,
    method               TEXT NOT NULL CHECK (method IN ('osm_candidate', 'geocoder_candidate', 'manual')),
    source_ref           TEXT,
    label                TEXT,
    inside_analysis_area INTEGER NOT NULL,
    inside_city          INTEGER NOT NULL,
    note                 TEXT,
    reviewer             TEXT NOT NULL,
    placed_at            TEXT NOT NULL
);
-- Append-only history of every human action. The triggers make edits and deletions impossible through SQL.
-- No foreign key: the history must outlive the rows it describes.
CREATE TABLE IF NOT EXISTS audit_log (
    event_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id       TEXT NOT NULL,
    assumption_id INTEGER,
    action        TEXT NOT NULL,
    actor         TEXT NOT NULL,
    detail_json   TEXT NOT NULL,
    at            TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
BEGIN SELECT RAISE(ABORT, 'audit_log is append-only'); END;
"""
