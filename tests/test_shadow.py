"""Offline tests for the legacy importer, the shadow diff and their commands."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import cli, db, migrate, shadow, states  # noqa: E402

URL = "https://jobs.example.com/"


def yaml(rows):
    if not rows:
        return "[]\n"
    return "".join("%s %s: %s\n" % (" " if n else "-", key, json.dumps(value))
                   for row in rows for n, (key, value) in enumerate(row.items()))


def queued(pr, status, link=None, **extra):
    return dict({"company": "Example %d" % pr, "role": "Intern", "source": "board",
                 "link": URL + str(link or pr), "variant": "variants/ex-%d/resume.pdf" % pr,
                 "pr_number": pr, "enqueued_at": "2027-01-01T00:00:%02dZ" % (pr % 60),
                 "status": status, "notes": "note: it's %d" % pr}, **extra)


def tracked(pr, status, link=None):
    return {"company": "Example %d" % pr, "role": "Intern", "link": URL + str(link or pr),
            "pr_number": pr, "status": status, "applied_date": "2027-01-05"}


def skip(pr, link=None, **extra):
    return dict({"company": "Example %d" % pr, "role": "Intern",
                 "link": URL + str(link or pr), "pr_number": pr, "skipped_at": "2027-01-02",
                 "skip_kind": "fit", "reason": "not a fit"}, **extra)


class LegacyCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "work").mkdir()
        (self.root / "repo").mkdir()
        self.files = {"queue_path": self.root / "queue.yaml",
                      "skipped_path": self.root / "skipped.yaml",
                      "review_state_path": self.root / "review_state.json",
                      "applications_path": self.root / "repo" / "applications.yaml"}
        self.queue = [
            queued(1, "queued"), queued(2, "in_progress", runner_id="run-1",
                                        claimed_at="2027-01-02T00:00:00Z", attempt_id="a1"),
            queued(3, "submitted", submitted_at="2027-01-05"), queued(4, "failed"),
            queued(5, "blocked", blocked_notes="captcha"), queued(6, "outcome_unknown"),
            queued(7, "retry_later", retry_after="2027-03-01T00:00:00Z"), queued(8, "skipped"),
        ]
        self.tracker = [tracked(3, "applied")]
        self.skipped = [skip(20)]
        self.reviews = {"3": {"verdict": "approve", "date": "2027-01-01", "top": "fine"}}
        self.write()
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)

    def write(self):
        for name, rows in (("queue_path", self.queue), ("skipped_path", self.skipped),
                           ("applications_path", self.tracker)):
            self.files[name].write_text(yaml(rows), encoding="utf-8")
        self.files["review_state_path"].write_text(json.dumps({"reviewed": self.reviews}))

    def work(self, slug, link, **extra):
        item = dict({"slug": slug, "company": "Example", "role": "Intern", "link": URL + link,
                     "status": "ready", "jd_text": "SECRET-JD", "profile": "SECRET-PROFILE"},
                    **extra)
        (self.root / "work" / (slug + ".json")).write_text(json.dumps(item))

    def run_import(self, **kwargs):
        return migrate.import_legacy(self.conn, work_dir=self.root / "work",
                                     **dict(self.files, **kwargs))

    def diff(self, **kwargs):
        return shadow.shadow_diff(self.conn, **dict(self.files, **kwargs))

    def app(self, pr):
        return self.conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                 (pr,)).fetchone()

    def dump(self):
        return [line for line in self.conn.iterdump() if "legacy_imported_at" not in line]


class ImportTests(LegacyCase):
    def test_states_and_columns(self):
        before = {path: path.read_bytes() for path in self.files.values()}
        summary = self.run_import()
        self.assertEqual({pr: self.app(pr)["state"] for pr in (1, 2, 3, 4, 5, 6, 7, 8, 20)},
                         {1: "queued", 2: "claimed", 3: "submitted", 4: "failed", 5: "blocked",
                          6: "blocked", 7: "queued", 8: "skipped", 20: "skipped"})
        self.assertEqual(summary["applications"]["created"], 9)
        self.assertEqual((self.app(2)["claim_owner"], self.app(2)["attempts"]), ("run-1", 1))
        self.assertEqual(self.app(3)["submitted_at"], "2027-01-05")
        self.assertEqual(self.app(5)["reason"], "captcha")
        self.assertTrue(self.app(6)["reason"].startswith(states.OUTCOME_UNKNOWN))
        self.assertEqual(self.app(7)["retry_after"], "2027-03-01T00:00:00Z")
        self.assertEqual(self.app(1)["slug"], "ex-1")
        self.assertEqual(json.loads(self.app(1)["payload_json"])["queue"], [self.queue[0]])
        event = self.conn.execute("SELECT * FROM events WHERE application_id = ?",
                                  (self.app(1)["id"],)).fetchone()
        self.assertEqual((event["from_state"], event["to_state"], event["actor"]),
                         (None, "queued", migrate.ACTOR))
        self.assertEqual({path: path.read_bytes() for path in self.files.values()}, before)

    def test_repeat_changes_nothing(self):
        self.run_import()
        before = self.dump()
        summary = self.run_import()
        self.assertEqual(self.dump(), before)
        self.assertEqual(summary["applications"],
                         {"created": 0, "updated": 0, "unchanged": 9, "kept": 0})
        self.assertEqual(summary["reviews"], {"created": 0, "relinked": 0, "unchanged": 1})

    def test_dry_run_reports_and_rolls_back(self):
        before = self.dump()
        self.assertEqual(self.run_import(dry_run=True)["applications"]["created"], 9)
        self.assertEqual(self.dump(), before)

    def test_duplicates_resolve_by_precedence_in_any_order(self):
        order = ("submitted", "queued", "blocked", "skipped", "failed")
        for high, low in zip(order, order[1:]):
            for pair in ((high, low), (low, high)):
                with self.subTest(pair=pair):
                    self.queue = [queued(31, pair[0], link="same"),
                                  queued(32, pair[1], link="same"), queued(33, "queued")]
                    self.tracker, self.skipped, self.reviews = [], [], {}
                    self.write()
                    conn = db.connect(":memory:")
                    self.addCleanup(conn.close)
                    summary = migrate.import_legacy(conn, work_dir=self.root / "work",
                                                    **self.files)
                    rows = conn.execute("SELECT * FROM applications ORDER BY id").fetchall()
                    self.assertEqual([r["state"] for r in rows], [high, "queued"])
                    self.assertEqual(rows[0]["pr_number"], 31 + pair.index(high))
                    self.assertEqual(len(json.loads(rows[0]["payload_json"])["queue"]), 2)
                    self.assertEqual(len(summary["duplicates"]), 1)
                    self.assertEqual(summary["duplicates"][0]["kept"]["state"], high)
                    self.assertTrue(shadow.shadow_diff(conn, **self.files)["ok"])

    def test_repeated_pr_does_not_abort(self):
        self.queue.append(queued(4, "failed"))
        self.write()
        self.assertEqual(len(self.run_import()["duplicates"]), 1)
        self.assertTrue(self.diff()["ok"])

    def test_sources_are_joined(self):
        self.tracker = [tracked(3, "interview")]
        self.skipped = [skip(4), skip(5, link="other-url")]    # same link; same PR
        self.write()
        summary = self.run_import()
        self.assertEqual(self.app(3)["state"], "interview")
        self.assertEqual(self.app(3)["variant"], "variants/ex-3/resume.pdf")
        self.assertEqual(self.app(4)["state"], "skipped")
        self.assertEqual(self.app(5)["state"], "blocked")
        self.assertEqual(summary["applications"]["created"], 8)
        self.assertEqual(len(summary["disagreements"]), 2)
        self.assertEqual([c["kept"]["pr_number"] for c in summary["skip_list_conflicts"]], [5])
        self.assertTrue(self.diff()["ok"])

    def test_unknown_statuses_are_reported_and_never_claimable(self):
        self.queue = [queued(1, "mystery")]
        self.tracker = [tracked(3, "Mystery")]
        self.write()
        self.assertEqual(len(self.run_import()["unknown_statuses"]), 2)
        self.assertEqual((self.app(1)["state"], self.app(3)["state"]), ("blocked", "submitted"))

    def test_changed_files_update_what_was_imported(self):
        self.run_import()
        self.queue[0]["status"] = "submitted"
        self.reviews["3"]["top"] = "changed"
        self.write()
        summary = self.run_import()
        self.assertEqual((summary["applications"]["updated"], summary["reviews"]["created"]),
                         (1, 1))
        last = self.conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((last["from_state"], last["to_state"]), ("queued", "submitted"))
        self.assertTrue(self.diff()["ok"])

    def test_native_moves_are_never_overwritten(self):
        self.run_import()
        app = self.app(1)["id"]
        states.transition(self.conn, app, "claimed", actor="drain")
        self.assertEqual(self.run_import()["applications"]["kept"], 1)
        self.assertEqual(self.app(1)["state"], "claimed")
        states.transition(self.conn, app, "submitted", actor="drain")
        self.queue[0]["status"] = "submitted"
        self.write()
        self.assertEqual(self.run_import()["applications"]["updated"], 1)
        self.assertTrue(self.diff()["ok"])

    def test_work_items_and_their_reviews(self):
        self.work("ex-1", "1")
        self.work("only-work", "w1")
        self.work("closed", "w2")
        (self.root / "work" / "answers.json").write_text('{"email": "someone@example.com"}')
        self.reviews["50"] = {"verdict": "closed", "close_reason": "posting closed",
                              "provenance": {"posting_identity": "link:" + URL + "w2"}}
        self.write()
        summary = self.run_import()
        self.assertEqual(summary["ignored_work_files"], 1)
        rows = {r["slug"]: r["state"] for r in self.conn.execute("SELECT * FROM applications")}
        self.assertEqual((rows["ex-1"], rows["only-work"], rows["closed"]),
                         ("queued", "selected", "skipped"))
        self.assertNotIn("SECRET", "".join(self.dump()))
        report = self.diff()
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["outside_flat_files"], 2)

    def test_reviews_keep_hashes_and_unlinked_ones(self):
        head = "a" * 40
        self.reviews = {
            "1": {"verdict": "approve", "review_head_sha": head, "provenance": {
                "master_resume_blob": "b" * 40, "current_jd_sha256": "c" * 64,
                "profile_sha256": "d" * 64, "artifacts": {"variants/a/resume.pdf": "e" * 64}}},
            "99": {"verdict": "hold", "top": "waiting"}}
        self.write()
        self.assertEqual(self.run_import()["unlinked_reviews"], 1)
        one, other = self.conn.execute("SELECT * FROM reviews ORDER BY pr_number").fetchall()
        self.assertEqual((one["application_id"], one["head_sha"], one["master_sha"],
                          one["jd_sha"], one["profile_sha"]),
                         (self.app(1)["id"], head, "b" * 40, "c" * 64, "d" * 64))
        self.assertRegex(one["artifact_sha"], "^[0-9a-f]{64}$")
        self.assertEqual(one["valid"], 0)    # no audit, so not a contract approval
        self.assertIsNone(other["application_id"])
        self.queue.append(queued(99, "queued"))
        self.write()
        self.assertEqual(self.run_import()["reviews"]["relinked"], 1)
        self.assertTrue(self.diff()["ok"])

    def test_unreadable_sources(self):
        for name in ("skipped_path", "review_state_path", "applications_path"):
            self.files[name].unlink()
        self.assertEqual(self.run_import()["missing_sources"], ["tracker", "skipped", "reviews"])
        self.files["queue_path"].write_text("- company: [broken\n")
        before = self.dump()
        with self.assertRaisesRegex(migrate.LegacyError, "queue.*line 1"):
            self.run_import()
        self.files["queue_path"].unlink()
        with self.assertRaisesRegex(migrate.LegacyError, "not found"):
            self.run_import()
        self.assertEqual(self.dump(), before)


class ShadowTests(LegacyCase):
    def setUp(self):
        super().setUp()
        self.run_import()

    def kinds(self, **kwargs):
        report = self.diff(**kwargs)
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertEqual(report["ok"], not report["mismatches"])
        return report["counts"]

    def test_clean(self):
        self.assertEqual(self.kinds(), {})
        self.assertEqual(self.kinds(applications_path=None), {})

    def test_rows_missing_from_either_side(self):
        self.queue.append(queued(40, "queued"))
        self.write()
        self.assertEqual(self.kinds(), {"missing": 1})
        del self.queue[-1], self.queue[0]
        self.write()
        self.assertEqual(self.kinds(), {"extra": 1})

    def test_each_changed_column_is_reported(self):
        for column, value, kind in (("state", "failed", "state"), ("company", "Other", "identity"),
                                    ("link", URL + "x", "identity"), ("pr_number", 77, "pr"),
                                    ("retry_after", "2028-01-01T00:00:00Z", "schedule"),
                                    ("payload_json", "{}", "payload")):
            with self.subTest(column):
                original = self.app(1)
                sql = "UPDATE applications SET %s = ? WHERE id = ?" % column
                self.conn.execute(sql, (value, original["id"]))
                self.assertEqual(self.kinds(), {kind: 1})
                self.conn.execute(sql, (original[column], original["id"]))

    def test_changed_legacy_rows(self):
        self.queue[0]["status"] = "submitted"
        self.queue[1]["notes"] = "edited"
        self.write()
        self.assertEqual(self.kinds(), {"state": 1, "payload": 4})

    def test_reviews(self):
        self.reviews["3"]["verdict"] = "hold"
        self.reviews["98"] = {"verdict": "hold"}
        self.write()
        self.assertEqual(self.kinds(), {"review": 2, "missing_review": 1})
        self.reviews.clear()
        self.write()
        self.assertEqual(self.kinds(), {"extra_review": 1})

    def test_native_rows_before_the_queue_are_not_extra(self):
        app = states.create(self.conn, "link:https://example.com/new", actor="discover")
        self.assertEqual(self.kinds(), {})
        states.transition(self.conn, app, "skipped", actor="owner", reason="x")
        self.assertEqual(self.kinds(), {"extra": 1})


class CommandTests(LegacyCase):
    def setUp(self):
        super().setUp()
        self.config = self.root / "config.yaml"
        self.config.write_text("github:\n  repo: example-user/resume\nrepo_dir: %s\ndata_dir: %s\n"
                               % (self.root / "repo", self.root))
        self.database = self.root / "jobpipe.sqlite3"

    def main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main([argv[0], "--config", str(self.config)] + list(argv[1:]))
        return code, out.getvalue(), err.getvalue()

    def test_import_then_diff(self):
        code, _, err = self.main("shadow-diff")
        self.assertEqual(code, 2)
        self.assertIn("import-legacy", err)
        code, out, _ = self.main("import-legacy", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("created=9", out)
        self.assertFalse(self.database.exists())
        self.assertEqual(self.main("import-legacy")[0], 0)
        self.assertEqual(self.main("shadow-diff")[0], 0)
        self.queue[0]["status"] = "failed"
        self.write()
        code, out, _ = self.main("shadow-diff", "--json")
        self.assertEqual((code, json.loads(out)["counts"]["state"]), (1, 1))
        self.assertIn("state: application", self.main("shadow-diff")[1])

    def test_other_database_and_errors(self):
        other = self.root / "other" / "x.sqlite3"
        self.assertEqual(self.main("import-legacy", "--db", str(other))[0], 0)
        self.assertEqual(self.main("shadow-diff", "--db", str(other))[0], 0)
        self.assertFalse(self.database.exists())
        self.files["queue_path"].write_text("broken")
        code, _, err = self.main("import-legacy")
        self.assertEqual(code, 2)
        self.assertIn("jobpipe: cannot read legacy state", err)


if __name__ == "__main__":
    unittest.main()
