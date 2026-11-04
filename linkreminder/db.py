"""SQLite storage. Every table carries user_id so multi-user support can be added later;
the first version runs as a single user (id 1)."""
import sqlite3
from contextlib import contextmanager

from . import config
from .timeutil import iso, utcnow

DEFAULT_USER_ID = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id          INTEGER PRIMARY KEY,
    name        TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    user_id                INTEGER PRIMARY KEY REFERENCES users(id),
    notification_email     TEXT NOT NULL DEFAULT '',
    timezone               TEXT NOT NULL DEFAULT 'Asia/Dhaka',
    default_interval       INTEGER NOT NULL DEFAULT 15,
    default_start_offset   INTEGER NOT NULL DEFAULT 0,
    default_snooze         INTEGER NOT NULL DEFAULT 30,
    overdue_after          INTEGER NOT NULL DEFAULT 60,
    email_enabled          INTEGER NOT NULL DEFAULT 1,
    daily_summary_enabled  INTEGER NOT NULL DEFAULT 0,
    daily_summary_time     TEXT NOT NULL DEFAULT '09:00',
    weekend_days           TEXT NOT NULL DEFAULT '6,7',
    weekend_mode           TEXT NOT NULL DEFAULT 'same',
    weekend_interval       INTEGER,
    weekend_email          TEXT,
    global_paused          INTEGER NOT NULL DEFAULT 0,
    updated_at             TEXT
);

CREATE TABLE IF NOT EXISTS profiles (
    id                INTEGER PRIMARY KEY,
    user_id           INTEGER NOT NULL REFERENCES users(id),
    name              TEXT NOT NULL,
    platform          TEXT NOT NULL,
    url               TEXT,
    notes             TEXT,
    reminders_paused  INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL,
    updated_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id                  INTEGER PRIMARY KEY,
    user_id             INTEGER NOT NULL REFERENCES users(id),
    title               TEXT NOT NULL,
    platform            TEXT NOT NULL,
    profile_id          INTEGER REFERENCES profiles(id) ON DELETE SET NULL,
    profile_name        TEXT NOT NULL,
    post_at_utc         TEXT NOT NULL,
    timezone            TEXT NOT NULL,
    link_url            TEXT NOT NULL,
    post_url            TEXT,
    reminder_start_utc  TEXT NOT NULL,
    interval_min        INTEGER NOT NULL DEFAULT 15,
    notify_email        TEXT,
    notes               TEXT,
    recurrence          TEXT NOT NULL DEFAULT 'none',
    recurrence_spawned  INTEGER NOT NULL DEFAULT 0,
    recurrence_parent_id INTEGER,
    state               TEXT NOT NULL DEFAULT 'active',   -- active | completed | cancelled
    reminders_enabled   INTEGER NOT NULL DEFAULT 1,
    snoozed_until_utc   TEXT,
    next_reminder_utc   TEXT,
    last_reminder_utc   TEXT,
    reminder_count      INTEGER NOT NULL DEFAULT 0,
    completed_at        TEXT,
    cancelled_at        TEXT,
    created_at          TEXT NOT NULL,
    updated_at          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(state, reminders_enabled, next_reminder_utc);

CREATE TABLE IF NOT EXISTS unavailable_periods (
    id                 INTEGER PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES users(id),
    label              TEXT,
    start_utc          TEXT NOT NULL,
    end_utc            TEXT NOT NULL,
    timezone           TEXT NOT NULL,
    alt_email          TEXT,
    interval_override  INTEGER,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL,
    task_id     INTEGER,
    type        TEXT NOT NULL,
    message     TEXT NOT NULL,
    meta        TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(task_id, created_at);
CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);

-- One row per email attempt. dedupe_key is UNIQUE, so a scheduled notification slot can only
-- ever be emailed once, even if two scheduler processes run at the same moment.
CREATE TABLE IF NOT EXISTS email_log (
    id           INTEGER PRIMARY KEY,
    user_id      INTEGER NOT NULL,
    task_id      INTEGER,
    kind         TEXT NOT NULL,          -- reminder | summary | test
    dedupe_key   TEXT NOT NULL UNIQUE,
    recipient    TEXT,
    subject      TEXT,
    status       TEXT NOT NULL,          -- queued | accepted | delivered | delayed | bounced | complained | failed | skipped
    provider     TEXT,
    provider_id  TEXT,
    error        TEXT,
    slot_utc     TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_email_provider_id ON email_log(provider_id);

CREATE TABLE IF NOT EXISTS locks (
    name        TEXT PRIMARY KEY,
    owner       TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);

-- Social accounts connected through official OAuth. Tokens are encrypted (secure.py) and never
-- leave the server.
CREATE TABLE IF NOT EXISTS social_accounts (
    id                 INTEGER PRIMARY KEY,
    user_id            INTEGER NOT NULL REFERENCES users(id),
    provider           TEXT NOT NULL,      -- meta | linkedin | x
    kind               TEXT NOT NULL,      -- facebook_page | instagram | linkedin_person | linkedin_org | x
    external_id        TEXT NOT NULL,
    name               TEXT NOT NULL,
    username           TEXT,
    parent_id          TEXT,               -- e.g. the Facebook Page an Instagram account is linked to
    access_token_enc   TEXT,
    refresh_token_enc  TEXT,
    token_expires_at   TEXT,
    scopes             TEXT,
    status             TEXT NOT NULL DEFAULT 'connected',   -- connected | expired | error
    last_error         TEXT,
    last_checked_at    TEXT,
    connected_at       TEXT NOT NULL,
    updated_at         TEXT NOT NULL,
    UNIQUE (user_id, kind, external_id)
);

CREATE TABLE IF NOT EXISTS oauth_states (
    state          TEXT PRIMARY KEY,
    user_id        INTEGER NOT NULL,
    provider       TEXT NOT NULL,
    code_verifier  TEXT,
    created_at     TEXT NOT NULL
);
"""

# Columns added to tasks after the first release (applied with ALTER TABLE if missing).
TASK_MIGRATIONS = {
    "social_account_id": "INTEGER REFERENCES social_accounts(id) ON DELETE SET NULL",
    "auto_comment": "INTEGER NOT NULL DEFAULT 0",
    "auto_mode": "TEXT NOT NULL DEFAULT 'approval'",       # approval | auto
    "comment_status": "TEXT NOT NULL DEFAULT 'off'",
    "comment_note": "TEXT",
    "detected_post_id": "TEXT",
    "detected_post_url": "TEXT",
    "comment_id": "TEXT",
    "comment_attempts": "INTEGER NOT NULL DEFAULT 0",
    "last_attempt_at": "TEXT",
    "last_attempt_error": "TEXT",
    "comment_next_check": "TEXT",
    "completed_by": "TEXT",
    "detect_before_min": "INTEGER NOT NULL DEFAULT 10",   # start watching this long before the post time
    "detect_after_min": "INTEGER NOT NULL DEFAULT 30",    # stop watching this long after it
    "detected_candidates": "TEXT",                        # JSON list of post previews when several match
    "detected_post_preview": "TEXT",                      # JSON preview of the identified post
    "comment_published_at": "TEXT",
    "retry_count": "INTEGER NOT NULL DEFAULT 0",          # automatic retries in the current series
}


def _connect():
    conn = sqlite3.connect(str(config.DATABASE_PATH), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def get_db():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    conn = _connect()
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)")}
        for column, decl in TASK_MIGRATIONS.items():
            if column not in existing:
                conn.execute(f"ALTER TABLE tasks ADD COLUMN {column} {decl}")
        now = iso(utcnow())
        conn.execute("INSERT OR IGNORE INTO users (id, name, created_at) VALUES (?, ?, ?)", (DEFAULT_USER_ID, "Me", now))
        conn.execute(
            "INSERT OR IGNORE INTO settings (user_id, timezone, updated_at) VALUES (?, ?, ?)",
            (DEFAULT_USER_ID, config.DEFAULT_TIMEZONE, now),
        )
        conn.commit()
    finally:
        conn.close()
