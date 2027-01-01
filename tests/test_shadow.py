"""Offline tests for the legacy importer, the shadow diff and their commands."""
import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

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

    def test_row_gaining_verified_requisition_keeps_application_identity(self):
        self.queue, self.tracker, self.skipped, self.reviews = [queued(1, "queued")], [], [], {}
        self.write()
        self.run_import()
        app = self.app(1)
        self.assertEqual(app["posting_identity"], "link:" + URL + "1")
        self.queue[0]["requisition_id"] = "REQ-1"
        self.queue[0]["requisition_evidence"] = "employer ATS"
        self.write()
        summary = self.run_import()
        self.assertEqual(summary["applications"],
                         {"created": 0, "updated": 1, "unchanged": 0, "kept": 0})
        same = self.app(1)
        self.assertEqual((same["id"], same["posting_identity"]),
                         (app["id"], app["posting_identity"]))
        report = self.diff()
        self.assertTrue(report["ok"], report)

    def test_requisition_queue_row_matches_work_application_in_diff(self):
        self.queue, self.tracker, self.skipped, self.reviews = [], [], [], {}
        self.work("ex-1", "1")
        self.write()
        self.run_import()
        app = self.conn.execute("SELECT * FROM applications").fetchone()
        self.assertEqual(app["posting_identity"], "link:" + URL + "1")
        self.queue = [queued(1, "queued", company="Example", requisition_id="REQ-1",
                             requisition_evidence="employer ATS")]
        self.write()
        self.run_import()
        self.assertEqual(self.app(1)["id"], app["id"])
        report = self.diff()
        self.assertTrue(report["ok"], report)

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


GATES = """# Invented employers.
- company_aliases: [Capped, Capped Labs]
  host: jobs.capped.example
  gate_until: "2027-01-10"
  reason: "two applications per window"

- company_aliases: [Blocked Pte. Ltd., Blocked Pte Ltd]
  gate_until: "2099-12-31"
  reason: "owner: never again"
"""


class PolicyImportTests(LegacyCase):
    def load(self, text):
        path = self.root / "gates.yaml"
        path.write_text(text)
        return self.run_import(gates_path=path)["policy"]

    def policy(self):
        return {row["match_pattern"]: (row["action"], row["hold_until"], row["active"])
                for row in self.conn.execute("SELECT * FROM policy")}

    def test_holds_and_bans_import_once(self):
        self.assertEqual(self.load(GATES)["created"], 5)
        hold, ban = ("hold", "2027-01-10", 1), ("ban", None, 1)
        self.assertEqual(self.policy(), {
            "company:capped": hold, "company:capped labs": hold, "host:jobs.capped.example": hold,
            "company:blocked pte. ltd.": ban, "company:blocked pte ltd": ban})
        before = self.dump()
        self.assertEqual(self.load(GATES),
                         {"created": 0, "updated": 0, "unchanged": 5, "deactivated": 0})
        self.assertEqual(self.dump(), before)

    def test_changed_and_removed_gates(self):
        self.load(GATES)
        self.conn.execute("INSERT INTO policy (match_pattern, action) VALUES ('company:own', 'ban')")
        self.assertEqual(self.load(GATES.split("\n\n")[0].replace("01-10", "02-01")),
                         {"created": 0, "updated": 3, "unchanged": 0, "deactivated": 2})
        self.assertEqual(self.policy()["company:capped"], ("hold", "2027-02-01", 1))
        self.assertEqual(self.policy()["company:blocked pte ltd"], ("ban", None, 0))
        self.assertEqual(self.policy()["company:own"], ("ban", None, 1))
        self.assertEqual(self.load(GATES)["updated"], 5)
        self.assertEqual(self.policy()["company:blocked pte ltd"], ("ban", None, 1))
        self.assertEqual(self.load("[]\n")["deactivated"], 5)

    def test_longest_block_wins_for_a_repeated_name(self):
        entry = '- company_aliases: [Twice]\n  gate_until: "%s"\n  reason: x\n'
        self.load(entry % "2027-03-01" + entry % "2027-02-01")
        self.assertEqual(self.policy(), {"company:twice": ("hold", "2027-03-01", 1)})
        self.load(entry % "2027-03-01" + "- company_aliases: [Twice]\n  reason: x\n")
        self.assertEqual(self.policy(), {"company:twice": ("ban", None, 1)})

    def test_missing_or_broken_file_keeps_the_policy(self):
        self.load(GATES)
        before = self.policy()
        summary = self.run_import(gates_path=self.root / "absent.yaml")
        self.assertIsNone(summary["policy"])
        self.assertIn("gates", summary["missing_sources"])
        for bad in ("", "- company_aliases: [A]\n  gate_until: soon\n", "- reason: x\n"):
            with self.subTest(bad), self.assertRaises(migrate.LegacyError):
                self.load(bad)
        self.assertEqual(self.policy(), before)

    def test_imported_ban_stops_a_queued_row(self):
        self.queue = [queued(1, "queued", company="Blocked Pte. Ltd."), queued(2, "queued")]
        self.write()
        self.load(GATES)
        self.assertEqual(states.select_next_claimable(self.conn)["pr_number"], 2)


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

    def test_scope_all_fails_on_non_queue_sources(self):
        self.reviews["3"]["verdict"] = "hold"
        self.reviews["98"] = {"verdict": "hold"}
        self.skipped.append(skip(21))
        self.write()
        report = self.diff()
        self.assertFalse(report["ok"])
        self.assertEqual(report["counts"],
                         {"missing": 1, "missing_review": 1, "review": 2})
        self.assertNotIn("informational_counts", report)

    def test_scope_queue_reports_non_queue_sources_as_informational(self):
        gates = self.root / "gates.yaml"
        gates.write_text(GATES)
        self.run_import(gates_path=gates)
        self.reviews["3"]["verdict"] = "hold"
        self.reviews["98"] = {"verdict": "hold"}
        self.skipped.append(skip(21))
        self.write()
        gates.write_text(GATES.replace("2027-01-10", "2027-02-01"))
        report = self.diff(gates_path=gates, scope="queue")
        self.assertEqual(json.loads(json.dumps(report)), report)
        self.assertTrue(report["ok"], report)
        self.assertEqual((report["scope"], report["counts"], report["mismatches"]),
                         ("queue", {}, []))
        self.assertEqual(report["informational_counts"],
                         {"missing": 1, "missing_review": 1, "policy": 3, "review": 2})
        self.assertEqual(len(report["informational_mismatches"]), 7)

    def test_scope_queue_fails_on_queue_row_mismatches(self):
        self.skipped.append(skip(21))          # informational noise, never a pass
        self.write()
        app_id = self.app(1)["id"]
        original = dict(self.app(1))
        cases = (
            ("state", "UPDATE applications SET state = 'failed' WHERE id = ?", "state"),
            ("identity", "UPDATE applications SET company = 'Other' WHERE id = ?", "identity"),
            ("schedule", "UPDATE applications SET retry_after = '2028-01-01T00:00:00Z' "
                         "WHERE id = ?", "schedule"),
            ("payload", "UPDATE applications SET payload_json = '{}' WHERE id = ?", "payload"),
        )
        for name, sql, kind in cases:
            with self.subTest(name):
                self.conn.execute(sql, (app_id,))
                report = self.diff(scope="queue")
                self.assertFalse(report["ok"], report)
                self.assertEqual(report["counts"], {kind: 1}, report)
                self.assertEqual(report["mismatches"][0]["source"], "queue")
                self.assertEqual(report["informational_counts"], {"missing": 1})
                self.conn.execute(
                    "UPDATE applications SET state = ?, company = ?, retry_after = ?, "
                    "payload_json = ? WHERE id = ?",
                    (original["state"], original["company"], original["retry_after"],
                     original["payload_json"], app_id))

    def test_scope_queue_treats_tracker_drift_as_informational(self):
        self.tracker.append(tracked(40, "applied"))
        self.write()
        report = self.diff(scope="queue")
        self.assertTrue(report["ok"], report)
        self.assertEqual((report["counts"], report["mismatches"]), ({}, []))
        self.assertEqual(report["informational_counts"], {"missing": 1})
        self.assertEqual(report["informational_mismatches"][0]["source"], "tracker")
        report_all = self.diff()
        self.assertFalse(report_all["ok"])
        self.assertEqual(report_all["counts"], {"missing": 1})

    def test_scope_queue_fails_on_extra_queue_application(self):
        del self.queue[0]
        self.write()
        report = self.diff(scope="queue")
        self.assertFalse(report["ok"], report)
        self.assertEqual(report["counts"], {"extra": 1})
        self.assertEqual(report["mismatches"][0]["source"], "queue")

    def test_scope_queue_attributes_removed_skipped_row_to_skipped(self):
        self.skipped.append(skip(1))
        self.write()
        self.run_import()
        self.skipped = [row for row in self.skipped if row["pr_number"] != 1]
        self.write()
        report = self.diff(scope="queue")
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["counts"], {})
        self.assertEqual(report["informational_counts"], {"payload": 1})
        self.assertEqual(report["informational_mismatches"][0]["field"], "skipped")
        self.assertEqual(report["informational_mismatches"][0]["source"], "skipped")

    def test_scope_queue_groups_any_queue_member_as_owned(self):
        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        self.queue = [queued(1, "failed")]
        self.skipped = [skip(1)]
        self.tracker, self.reviews = [], {}
        self.write()
        migrate.import_legacy(conn, work_dir=self.root / "work", **self.files)
        # The skipped row outranks the failed queue row, so the database state
        # differs from the best member; the group still holds a queue row.
        conn.execute("UPDATE applications SET state = 'failed'")
        report = shadow.shadow_diff(conn, **dict(self.files, scope="queue"))
        self.assertEqual(len(report["mismatches"]), 1, report)
        self.assertFalse(report["ok"], report)
        self.assertEqual(report["counts"], {"state": 1})
        self.assertEqual(report["mismatches"][0]["source"], "queue")
        self.assertEqual(report["informational_counts"], {})

    def test_scope_queue_extra_findings_name_their_source(self):
        app = states.create(self.conn, "link:https://example.com/new", actor="discover")
        states.transition(self.conn, app, "skipped", actor="owner", reason="x")
        report = self.diff(scope="queue")
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["informational_counts"], {"extra": 1})
        self.assertEqual(report["informational_mismatches"][0]["source"], "native")

        conn = db.connect(":memory:")
        self.addCleanup(conn.close)
        self.skipped.append(skip(30))
        self.write()
        migrate.import_legacy(conn, work_dir=self.root / "work", **self.files)
        self.skipped = [row for row in self.skipped if row["pr_number"] != 30]
        self.write()
        report = shadow.shadow_diff(conn, **dict(self.files, scope="queue"))
        self.assertTrue(report["ok"], report)
        self.assertEqual(report["informational_counts"], {"extra": 1})
        self.assertEqual(report["informational_mismatches"][0]["source"], "skipped")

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
        env = {key: value for key, value in os.environ.items()
               if key != "JOBPIPE_SHADOW_DB"}
        with mock.patch.dict(os.environ, env, clear=True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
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

    def test_gates(self):
        self.assertIn("not found     gates", self.main("import-legacy")[1])
        (self.root / "gates.yaml").write_text(GATES)
        self.assertRegex(self.main("import-legacy")[1], r"(?m)^policy +created=5 ")
        other = self.root / "other.yaml"
        self.assertEqual(self.main("import-legacy", "--gates", str(other))[0], 2)
        other.write_text("[]\n")
        self.assertIn("deactivated=5", self.main("import-legacy", "--gates", str(other))[1])

    def test_requeue_due(self):
        self.queue = [queued(1, "blocked", retry_after="2026-01-01T00:00:00Z"),
                      queued(2, "outcome_unknown", retry_after="2026-01-01T00:00:00Z")]
        self.write()
        self.assertEqual(self.main("requeue-due")[0], 2)
        self.assertFalse(self.database.exists())
        self.main("import-legacy")
        for argv, state in ((["--dry-run"], "blocked"), (["--db", str(self.database)], "queued")):
            code, out, _ = self.main("requeue-due", *argv)
            self.assertEqual(code, 0)
            self.assertRegex(out, r"(?m)^requeued +1$")
            self.assertRegex(out, r"(?m)^refused +1$")
            with contextlib.closing(db.connect_readonly(self.database)) as conn:
                self.assertEqual(conn.execute("SELECT state FROM applications WHERE pr_number = 1"
                                              ).fetchone()[0], state)

    def test_scope_queue_exit_codes_and_output(self):
        self.assertEqual(self.main("import-legacy")[0], 0)
        self.skipped.append(skip(21))
        self.write()
        code, out, _ = self.main("shadow-diff")
        self.assertEqual(code, 1)
        self.assertNotIn("informational", out)
        code, out, _ = self.main("shadow-diff", "--scope", "queue")
        self.assertEqual(code, 0)
        self.assertRegex(out, r"(?m)^mismatches +none$")
        self.assertRegex(out, r"(?m)^informational missing=1$")
        self.assertIn("missing: application none, PR 21", out)
        code, out, _ = self.main("shadow-diff", "--scope", "queue", "--json")
        report = json.loads(out)
        self.assertEqual((code, report["ok"], report["counts"], report["mismatches"],
                          report["informational_counts"]),
                         (0, True, {}, [], {"missing": 1}))
        self.queue[0]["status"] = "failed"
        self.write()
        code, out, _ = self.main("shadow-diff", "--scope", "queue")
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^mismatches +payload=2  state=1$")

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
