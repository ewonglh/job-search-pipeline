"""SQLite state store: connections, transactions and versioned migrations.

Nothing here decides what a state change means; ``states.py`` does. Timestamps
are UTC text in the fixed form ``YYYY-MM-DDTHH:MM:SSZ``, so they sort as text.
"""
import contextlib
import os
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

BUSY_TIMEOUT_MS = 10000


class DatabaseError(RuntimeError):
    """The database is missing, not migrated, or newer than this code."""


# One tuple of statements per version. Never edit a released migration: add a
# new one. Each version is applied in a single transaction.
MIGRATIONS = (
    (1, (
        """CREATE TABLE applications (
            id INTEGER PRIMARY KEY,
            posting_identity TEXT NOT NULL UNIQUE CHECK (posting_identity <> ''),
            company TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT '',
            slug TEXT NOT NULL DEFAULT '',
            state TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 0,
            enqueued_at TEXT,
            retry_after TEXT,
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            reason TEXT NOT NULL DEFAULT '',
            submitted_at TEXT,
            pr_number INTEGER,
            variant TEXT NOT NULL DEFAULT '',
            claim_owner TEXT,
            claim_started_at TEXT,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        "CREATE INDEX applications_claim ON applications "
        "(state, priority DESC, enqueued_at)",
        "CREATE INDEX applications_pr ON applications (pr_number)",
        """CREATE TABLE events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER NOT NULL REFERENCES applications(id),
            from_state TEXT,
            to_state TEXT NOT NULL,
            actor TEXT NOT NULL CHECK (actor <> ''),
            reason TEXT NOT NULL DEFAULT '',
            evidence_json TEXT NOT NULL DEFAULT '{}',
            ts TEXT NOT NULL
        )""",
        "CREATE INDEX events_application ON events (application_id, id)",
        "CREATE TRIGGER events_no_update BEFORE UPDATE ON events "
        "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END",
        "CREATE TRIGGER events_no_delete BEFORE DELETE ON events "
        "BEGIN SELECT RAISE(ABORT, 'events is append-only'); END",
        # application_id is NULL for a legacy review whose PR matches no row.
        # valid = 0 marks an imported review that fails the review contract.
        """CREATE TABLE reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            application_id INTEGER REFERENCES applications(id),
            pr_number INTEGER,
            verdict TEXT NOT NULL,
            head_sha TEXT NOT NULL DEFAULT '',
            master_sha TEXT NOT NULL DEFAULT '',
            jd_sha TEXT NOT NULL DEFAULT '',
            profile_sha TEXT NOT NULL DEFAULT '',
            artifact_sha TEXT NOT NULL DEFAULT '',
            reviewer TEXT NOT NULL DEFAULT '',
            checked_at TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            valid INTEGER NOT NULL DEFAULT 1 CHECK (valid IN (0, 1)),
            origin TEXT NOT NULL DEFAULT 'native',
            payload_json TEXT NOT NULL DEFAULT '{}'
        )""",
        "CREATE INDEX reviews_application ON reviews (application_id, id)",
        "CREATE INDEX reviews_pr ON reviews (pr_number, id)",
        """CREATE TABLE policy (
            id INTEGER PRIMARY KEY,
            match_pattern TEXT NOT NULL,
            action TEXT NOT NULL,
            hold_until TEXT,
            reason TEXT NOT NULL DEFAULT '',
            active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1))
        )""",
        "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    )),
    # origin tells rows copied from gates.yaml, which an import may switch off,
    # from rows added here, which it must leave alone.
    (2, (
        "ALTER TABLE policy ADD COLUMN origin TEXT NOT NULL DEFAULT 'native'",
        "CREATE UNIQUE INDEX policy_pattern ON policy (origin, match_pattern)",
    )),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


def timestamp(value=None):
    """Return a UTC timestamp for now, a datetime or ISO text (naive means UTC)."""
    if value is None:
        value = datetime.now(timezone.utc)
    elif isinstance(value, str):
        value = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _configure(conn):
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = %d" % BUSY_TIMEOUT_MS)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def connect(path):
    """Open ``path`` for writing, creating it private to the user, and migrate it."""
    path = os.fspath(path)
    if path != ":memory:":
        path = os.path.abspath(path)
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    # isolation_level=None: only transaction() opens transactions.
    conn = _configure(sqlite3.connect(path, isolation_level=None))
    try:
        conn.execute("PRAGMA journal_mode = WAL")
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _open_readonly(path):
    if not os.path.isfile(path):
        raise DatabaseError("%s: no database; run 'jobpipe import-legacy' first" % path)
    uri = Path(os.path.abspath(path)).as_uri() + "?mode=ro"
    return _configure(sqlite3.connect(uri, uri=True, isolation_level=None))


def connect_readonly(path):
    """Open an existing, fully migrated database without being able to change it."""
    conn = _open_readonly(path)
    try:
        version = schema_version(conn)
        if version != SCHEMA_VERSION:
            raise DatabaseError("%s: schema version %d, expected %d"
                                % (path, version, SCHEMA_VERSION))
    except BaseException:
        conn.close()
        raise
    return conn


def memory_copy(path):
    """Return a migrated in-memory copy of ``path``, or an empty one if it is absent."""
    conn = _configure(sqlite3.connect(":memory:", isolation_level=None))
    try:
        if os.path.exists(path):
            with contextlib.closing(_open_readonly(path)) as source:
                source.backup(conn)
        migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


@contextlib.contextmanager
def transaction(conn):
    """Commit on success, roll back on any exception. Nests through savepoints.

    The outer level takes the write lock at once, so a value read inside the
    block cannot change before it is written.
    """
    nested = conn.in_transaction
    conn.execute("SAVEPOINT jobpipe_nested" if nested else "BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        if nested:
            conn.execute("ROLLBACK TO jobpipe_nested")
            conn.execute("RELEASE jobpipe_nested")
        elif conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    conn.execute("RELEASE jobpipe_nested" if nested else "COMMIT")


def schema_version(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' "
                        "AND name = 'schema_migrations'").fetchone():
        return 0
    return conn.execute("SELECT COALESCE(MAX(version), 0) FROM schema_migrations").fetchone()[0]


def migrate(conn):
    """Apply missing migrations and return the versions applied."""
    if schema_version(conn) == SCHEMA_VERSION:
        return []
    applied = []
    with transaction(conn):
        current = schema_version(conn)  # again, now that the write lock is held
        if current > SCHEMA_VERSION:
            raise DatabaseError("database schema %d is newer than this jobpipe (%d)"
                                % (current, SCHEMA_VERSION))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations "
                     "(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
        for version, statements in MIGRATIONS:
            if version > current:
                for statement in statements:
                    conn.execute(statement)
                conn.execute("INSERT INTO schema_migrations VALUES (?, ?)",
                             (version, timestamp()))
                applied.append(version)
    return applied


def get_meta(conn, key, default=None):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return default if row is None else row[0]


def set_meta(conn, key, value):
    conn.execute("INSERT INTO meta VALUES (?, ?) "
                 "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (key, str(value)))
