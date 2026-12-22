"""Offline tests for the SQLite connection helper and migrations."""
import contextlib
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import db, states  # noqa: E402


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "state", "test.sqlite3")

    def open(self):
        conn = db.connect(self.path)
        self.addCleanup(conn.close)
        return conn

    def test_connection_settings_and_private_file(self):
        conn = self.open()
        self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)
        self.assertEqual(conn.execute("PRAGMA busy_timeout").fetchone()[0], db.BUSY_TIMEOUT_MS)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode) & 0o077, 0)

    def test_migrations_are_idempotent(self):
        conn = self.open()
        states.create(conn, "link:https://example.com/1", actor="test")
        self.assertEqual(db.migrate(conn), [])
        again = self.open()
        self.assertEqual(again.execute("SELECT COUNT(*) FROM applications").fetchone()[0], 1)
        self.assertEqual([r[0] for r in again.execute("SELECT version FROM schema_migrations")],
                         [version for version, _ in db.MIGRATIONS])
        tables = {r[0] for r in again.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertLessEqual({"applications", "events", "reviews", "policy", "meta",
                              "schema_migrations"}, tables)

    def test_later_migration_applies_once_and_failure_leaves_no_trace(self):
        conn = self.open()
        last = db.SCHEMA_VERSION
        broken = db.MIGRATIONS + ((last + 1, ("CREATE TABLE extra (x)", "NOT SQL")),)
        with mock.patch.multiple(db, MIGRATIONS=broken, SCHEMA_VERSION=last + 1):
            with self.assertRaises(sqlite3.Error):
                db.migrate(conn)
        self.assertEqual(db.schema_version(conn), last)
        good = db.MIGRATIONS + ((last + 1, ("CREATE TABLE extra (x)",)),)
        with mock.patch.multiple(db, MIGRATIONS=good, SCHEMA_VERSION=last + 1):
            self.assertEqual(db.migrate(conn), [last + 1])
            self.assertEqual(db.migrate(conn), [])

    def test_newer_database_is_refused(self):
        conn = self.open()
        conn.execute("INSERT INTO schema_migrations VALUES (99, 'x')")
        with self.assertRaisesRegex(db.DatabaseError, "newer"):
            db.connect(self.path)
        with self.assertRaisesRegex(db.DatabaseError, "schema version 99"):
            db.connect_readonly(self.path)

    def test_transactions_roll_back_and_nest(self):
        conn = self.open()
        with self.assertRaises(RuntimeError):
            with db.transaction(conn):
                db.set_meta(conn, "a", 1)
                raise RuntimeError
        self.assertIsNone(db.get_meta(conn, "a"))
        with db.transaction(conn):
            db.set_meta(conn, "a", 1)
            with contextlib.suppress(RuntimeError):
                with db.transaction(conn):
                    db.set_meta(conn, "a", 2)
                    raise RuntimeError
        self.assertEqual(db.get_meta(conn, "a"), "1")
        self.assertFalse(conn.in_transaction)

    def test_constraints_and_append_only_events(self):
        conn = self.open()
        app = states.create(conn, "link:https://example.com/1", actor="test")
        for sql in ("INSERT INTO events (application_id, to_state, actor, ts) "
                    "VALUES (999, 'ranked', 'x', 'x')",
                    "UPDATE events SET actor = 'other'", "DELETE FROM events",
                    "DELETE FROM applications WHERE id = %d" % app):
            with self.subTest(sql), self.assertRaises(sqlite3.IntegrityError):
                conn.execute(sql)
        with self.assertRaises(sqlite3.IntegrityError):
            states.create(conn, "link:https://example.com/1", actor="test")

    def test_readonly_and_memory_copy_never_write(self):
        with self.assertRaisesRegex(db.DatabaseError, "no database"):
            db.connect_readonly(self.path)
        with contextlib.closing(db.memory_copy(self.path)):
            self.assertFalse(os.path.exists(self.path))
        db.set_meta(self.open(), "a", 1)
        with contextlib.closing(db.connect_readonly(self.path)) as conn:
            self.assertEqual(db.get_meta(conn, "a"), "1")
            with self.assertRaises(sqlite3.OperationalError):
                db.set_meta(conn, "a", 2)
        with contextlib.closing(db.memory_copy(self.path)) as conn:
            db.set_meta(conn, "a", 2)
        self.assertEqual(db.get_meta(self.open(), "a"), "1")

    def test_timestamp_is_fixed_width_utc(self):
        self.assertEqual(db.timestamp("2027-01-01 08:00:00+08:00"), "2027-01-01T00:00:00Z")
        self.assertEqual(db.timestamp("2027-01-01T00:00:00Z"), "2027-01-01T00:00:00Z")


if __name__ == "__main__":
    unittest.main()
