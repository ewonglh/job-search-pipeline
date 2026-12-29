"""Offline tests for the terminal retired state, importer and shadow diff."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import db, migrate, shadow, states  # noqa: E402
from jobpipe.states import State, TransitionError, transition  # noqa: E402

URL = "https://jobs.example.com/"


def yaml(rows):
    if not rows:
        return "[]\n"
    return "".join("%s %s: %s\n" % (" " if n else "-", key, json.dumps(value))
                   for row in rows for n, (key, value) in enumerate(row.items()))


def queued(pr, status, **extra):
    return dict({"company": "Example %d" % pr, "role": "Intern", "source": "board",
                 "link": URL + str(pr), "variant": "variants/ex-%d/resume.pdf" % pr,
                 "pr_number": pr, "enqueued_at": "2027-01-01T00:00:%02dZ" % pr,
                 "status": status, "notes": "note %d" % pr}, **extra)


class RetiredStateTests(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)

    def app(self, state):
        app_id = states.create(self.conn, "link:" + URL + state, actor="test", now="2026-01-01T00:00:00Z")
        self.conn.execute("UPDATE applications SET state = ? WHERE id = ?", (state, app_id))
        return app_id

    def test_retired_requires_a_reason_and_is_terminal(self):
        app = self.app("failed")
        with self.assertRaisesRegex(TransitionError, "needs a reason"):
            transition(self.conn, app, State.RETIRED, actor="test")
        row = transition(self.conn, app, State.RETIRED, actor="test",
                         reason="posting_closed: employer closed it",
                         now="2026-01-02T00:00:00Z")
        self.assertEqual((row["state"], row["reason"]),
                         ("retired", "posting_closed: employer closed it"))
        self.assertEqual(row["updated_at"], "2026-01-02T00:00:00Z")
        for target in State:
            with self.subTest(target=target.value):
                with self.assertRaisesRegex(TransitionError, "illegal transition"):
                    transition(self.conn, app, target, actor="test", reason="why")
        self.assertEqual(self.conn.execute("SELECT state FROM applications WHERE id = ?",
                                           (app,)).fetchone()["state"], "retired")

    def test_retired_is_reachable_from_active_and_parked_states(self):
        for source in ("discovered", "queued", "claimed", "blocked", "failed", "skipped"):
            with self.subTest(source=source):
                app = self.app(source)
                row = transition(self.conn, app, State.RETIRED, actor="test",
                                 reason="duplicate")
                self.assertEqual(row["state"], "retired")


class RetiredShadowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "work").mkdir()
        self.files = {"queue_path": root / "queue.yaml",
                      "skipped_path": root / "skipped.yaml",
                      "review_state_path": root / "review_state.json",
                      "applications_path": root / "applications.yaml"}
        rows = [
            queued(1, "queued"),
            queued(2, "failed", failure_evidence="form error"),
            queued(3, "retired", retired_reason="posting_closed",
                   retired_at="2027-01-03T00:00:00Z",
                   retired_note="employer closed the posting"),
        ]
        self.files["queue_path"].write_text(yaml(rows), encoding="utf-8")
        self.files["skipped_path"].write_text("[]\n", encoding="utf-8")
        self.files["applications_path"].write_text("[]\n", encoding="utf-8")
        self.files["review_state_path"].write_text('{"reviewed": {}}', encoding="utf-8")
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)

    def run_import(self):
        return migrate.import_legacy(self.conn, work_dir=self.files["queue_path"].parent / "work",
                                     **self.files)

    def diff(self):
        return shadow.shadow_diff(self.conn, **self.files)

    def test_retired_maps_to_terminal_state_and_shadow_diff_is_clean(self):
        summary = self.run_import()
        self.assertEqual(summary["applications"]["created"], 3)
        row = self.conn.execute("SELECT * FROM applications WHERE pr_number = 3").fetchone()
        self.assertEqual(row["state"], "retired")
        self.assertEqual(row["reason"], "posting_closed: employer closed the posting")
        payload = json.loads(row["payload_json"])
        self.assertEqual(payload["queue"][0]["retired_reason"], "posting_closed")
        self.assertEqual(payload["queue"][0]["retired_note"], "employer closed the posting")
        self.assertEqual(payload["queue"][0]["retired_at"], "2027-01-03T00:00:00Z")
        self.assertEqual({r["pr_number"]: r["state"] for r in self.conn.execute(
            "SELECT pr_number, state FROM applications")},
            {1: "queued", 2: "failed", 3: "retired"})
        report = self.diff()
        self.assertTrue(report["ok"], report["mismatches"])
        self.assertEqual(report["counts"], {})

        repeat = self.run_import()
        self.assertEqual(repeat["applications"],
                         {"created": 0, "updated": 0, "unchanged": 3, "kept": 0})
        self.assertTrue(self.diff()["ok"])

    def test_retired_outranks_skipped_history_and_repairs_cleanly(self):
        retired_row = queued(5, "retired", retired_reason="posting_closed",
                             retired_at="2027-01-03T00:00:00Z")
        skipped_row = {"company": "Example 5", "role": "Intern",
                       "link": URL + "5", "pr_number": 5,
                       "skipped_at": "2027-01-02", "reason": "closed"}
        (self.files["skipped_path"]).write_text(yaml([skipped_row]), encoding="utf-8")

        # An older import recorded this posting as skipped while the queue row
        # was still failed; the retired queue row must now win.
        self.files["queue_path"].write_text(
            yaml([queued(5, "skipped")]), encoding="utf-8")
        self.run_import()
        self.assertEqual(self.conn.execute(
            "SELECT state FROM applications WHERE pr_number = 5").fetchone()["state"],
            "skipped")

        self.files["queue_path"].write_text(yaml([retired_row]), encoding="utf-8")
        report = self.diff()
        self.assertFalse(report["ok"])
        summary = self.run_import()
        self.assertEqual(summary["applications"]["updated"], 1)
        stored = self.conn.execute(
            "SELECT * FROM applications WHERE pr_number = 5").fetchone()
        self.assertEqual((stored["state"], stored["reason"]),
                         ("retired", "posting_closed"))
        self.assertTrue(self.diff()["ok"], self.diff()["mismatches"])

    def test_retired_row_without_reason_still_maps_cleanly(self):
        row = queued(4, "retired", retired_note="legacy owner decision")
        (self.files["queue_path"].parent / "q.yaml").write_text(yaml([row]), encoding="utf-8")
        files = dict(self.files, queue_path=self.files["queue_path"].parent / "q.yaml")
        migrate.import_legacy(self.conn, work_dir=files["queue_path"].parent / "work", **files)
        stored = self.conn.execute("SELECT * FROM applications WHERE pr_number = 4").fetchone()
        self.assertEqual((stored["state"], stored["reason"]),
                         ("retired", "legacy owner decision"))
        self.assertTrue(shadow.shadow_diff(self.conn, **files)["ok"])


if __name__ == "__main__":
    unittest.main()
