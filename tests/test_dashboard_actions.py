"""Offline tests for the jobpipe dashboard command layer (Phase 2a).

Covers retry, reconcile, hold, unhold and run on temporary flat fixtures and a
temporary shadow database. Queue writes go through scripts/queue.py, so these
tests exercise the real lock, dual-write mirror and validation paths.
"""
import contextlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import cli, config as cfg, control  # noqa: E402

LINK = "https://jobs.example.com/"
GATES = (
    "# keep this header comment\n"
    "- company_aliases: [Nested Technologies]\n"
    "  host: jobs.example.com\n"
    "  gate_until: '2099-12-31'\n"
    "  reason: >-\n"
    "    awaiting their update after the interview\n"
    "\n"
    "# keep this trailing note\n"
)


def yaml_queue(rows):
    lines = []
    for row in rows:
        for number, (key, value) in enumerate(row.items()):
            lines.append("%s %s: %s" % ("-" if number == 0 else " ", key,
                                         json.dumps(value)))
    return "\n".join(lines) + "\n"


class ActionCase(unittest.TestCase):
    """A temporary GitHub-approval config with flat files and a shadow DB."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jobpipe-actions-")
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.home, self.bin = self.root / "home", self.root / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for name in ("gh", "git"):
            stub = self.bin / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("JOBSEARCH_", "JOBPIPE_", "NRIC_", "ORCA_"))}
        env.update(HOME=str(self.home), PATH=str(self.bin))
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.repo, self.data = self.root / "resume", self.root / "state"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "data").mkdir()
        self.data.mkdir()
        self.shadow_db = self.root / "shadow.sqlite3"
        self.config = self.root / "config.yaml"
        self.config.write_text(
            "github:\n  repo: example-user/resume\nrepo_dir: resume\n"
            "data_dir: state\nshadow_db: shadow.sqlite3\n")
        self.gates = self.data / "gates.yaml"
        self.queue = self.data / "queue.yaml"
        self.gates.write_text(GATES)
        for name in ("companies.yaml", "skipped.yaml", "deadlines.yaml"):
            (self.data / name).write_text("[]\n")
        (self.data / "review_state.json").write_text(json.dumps({"reviewed": {}}))
        (self.repo / "applications.yaml").write_text("[]\n")
        (self.repo / "data" / "postings.json").write_text("[]\n")
        for name in ("work", "outbox", "intake", "submission-snapshots", "projection"):
            (self.data / name).mkdir()
        self.rows = [
            self.row(1, "blocked", attempt_id="attempt-1", attempt_state="blocked",
                     blocked_notes="captcha blocked the form"),
            self.row(2, "failed", attempt_id="attempt-2", attempt_state="failed",
                     failure_evidence="form submit error"),
            self.row(3, "retry_later", retry_after="2027-02-01T00:00:00Z",
                     retry_later_count="1"),
            self.row(4, "outcome_unknown", attempt_id="attempt-4",
                     attempt_state="outcome_unknown",
                     outcome_unknown_at="2027-01-05T00:00:00Z"),
            self.row(5, "in_progress", attempt_id="attempt-5",
                     attempt_state="authorized", submit_gate="durable"),
            self.row(6, "submitted", attempt_id="attempt-6", attempt_state="submitted",
                     submitted_at="2027-01-04"),
            self.row(7, "queued"),
            self.row(8, "outcome_unknown", attempt_id="attempt-8",
                     attempt_state="outcome_unknown",
                     outcome_unknown_at="2027-01-05T00:00:00Z"),
            self.row(9, "skipped", skipped_at="2027-01-03", skip_note="not a fit"),
            self.row(10, "outcome_unknown", attempt_state="outcome_unknown"),
            self.row(11, "outcome_unknown", attempt_id="attempt-11",
                     attempt_state="outcome_unknown",
                     outcome_unknown_at="2027-01-06T00:00:00Z"),
        ]
        self.write_queue(self.rows)

    def row(self, pr, status, **extra):
        row = {"company": "Example %d" % pr, "role": "Intern", "source": "board",
               "link": LINK + str(pr), "variant": "variants/ex-%d/resume.tex" % pr,
               "pr_number": pr, "pr": "https://github.com/example/resume/pull/%d" % pr,
               "enqueued_at": "2027-01-01T00:00:%02dZ" % pr, "status": status,
               "notes": "seed note %d" % pr}
        row.update(extra)
        return row

    def write_queue(self, rows):
        self.queue.write_text(yaml_queue(rows))

    def main(self, command, *args):
        argv = [sys.executable, "-m", "jobpipe", command, "--config", str(self.config), *args]
        proc = subprocess.run(argv, cwd=str(self.root), capture_output=True, text=True,
                              timeout=60, env=dict(os.environ, PYTHONPATH=str(ROOT)))
        return proc.returncode, proc.stdout, proc.stderr

    def json_main(self, command, *args):
        code, out, err = self.main(command, *args, "--json")
        try:
            payload = json.loads(out)
        except ValueError:
            self.fail("expected JSON stdout, got %r (stderr %r)" % (out, err))
        return code, payload, err

    def prepare_shadow(self):
        code, out, err = self.main("import-legacy")
        self.assertEqual(code, 0, err)
        self.assertTrue(self.shadow_db.is_file())

    def shadow_app(self, pr):
        with contextlib.closing(sqlite3.connect(self.shadow_db)) as conn:
            conn.row_factory = sqlite3.Row
            return conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                (pr,)).fetchone()

    def policy_rows(self):
        with contextlib.closing(sqlite3.connect(self.shadow_db)) as conn:
            conn.row_factory = sqlite3.Row
            return {row["match_pattern"]: row for row in
                    conn.execute("SELECT * FROM policy ORDER BY match_pattern")}


class RetryTests(ActionCase):
    def test_retry_requeues_blocked_failed_and_retry_later_and_mirrors(self):
        self.prepare_shadow()
        for pr in (1, 2, 3):
            with self.subTest(pr=pr):
                code, payload, err = self.json_main(
                    "retry", "--pr", str(pr), "--note", "owner retry after check")
                self.assertEqual(code, 0, err)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["action"], "retry")
                item = payload["item"]
                self.assertEqual(item["status"], "queued")
                self.assertEqual(item["retried_from"],
                                 {1: "blocked", 2: "failed", 3: "retry_later"}[pr])
                self.assertEqual(item["retry_note"], "owner retry after check")
                for removed in ("attempt_id", "attempt_state", "retry_after",
                                "retry_later_count", "blocked_notes", "failure_evidence"):
                    self.assertNotIn(removed, item)
                self.assertIn("retried from", item["notes"])
                self.assertEqual(self.shadow_app(pr)["state"], "queued")
        code, out, err = self.main("shadow-diff", "--scope", "queue", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["counts"], {})

    def test_retry_accepts_leading_dash_notes(self):
        self.prepare_shadow()
        code, payload, err = self.json_main(
            "retry", "--pr", "1", "--note", " -dash note after trimming")
        self.assertEqual(code, 0, err)
        item = payload["item"]
        self.assertEqual(item["status"], "queued")
        self.assertEqual(item["retry_note"], "-dash note after trimming")
        self.assertIn("retried from blocked: -dash note after trimming", item["notes"])

    def test_retry_preserves_attempt_history(self):
        self.prepare_shadow()
        rows = [dict(row) for row in self.rows]
        rows[0].update({
            "claimed_at": "2027-01-02T00:00:00Z",
            "attempt_history": json.dumps([{
                "attempt_id": "attempt-1", "claimed_at": "2027-01-02T00:00:00Z",
                "resolved_at": "2027-01-03T00:00:00Z",
                "reconciliation": {"kind": "owner_skip"},
            }]),
        })
        self.write_queue(rows)
        code, payload, err = self.json_main(
            "retry", "--pr", "1", "--note", "retry after history")
        self.assertEqual(code, 0, err)
        item = payload["item"]
        history = json.loads(item["attempt_history"])
        self.assertEqual(len(history), 2)
        self.assertEqual(history[-1]["attempt_id"], "attempt-1")
        self.assertEqual(history[-1]["claimed_at"], "2027-01-02T00:00:00Z")
        self.assertEqual(history[-1]["reconciliation"]["kind"], "owner_retry")
        self.assertEqual(history[-1]["reconciliation"]["note"], "retry after history")
        self.assertNotIn("attempt_id", item)

    def test_retry_refuses_guarded_states_without_writing(self):
        self.prepare_shadow()
        before = self.queue.read_bytes()
        cases = [
            ("4", "outcome_unknown"),
            ("5", "invalid_transition"),
            ("6", "invalid_transition"),
            ("7", "invalid_transition"),
            ("9", "invalid_transition"),
            ("10", "outcome_unknown"),
            ("99", "not_found"),
        ]
        for pr, expected in cases:
            with self.subTest(pr=pr):
                code, payload, err = self.json_main("retry", "--pr", pr)
                self.assertEqual(code, 2)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"]["code"], expected)
                self.assertIn("jobpipe: ", err)
        self.assertEqual(self.queue.read_bytes(), before)
        # Text mode keeps the same refusal and exit code.
        code, out, err = self.main("retry", "--pr", "4")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("outcome_unknown", err)


class ReconcileTests(ActionCase):
    def test_reconcile_not_sent_requeues_and_mirrors(self):
        self.prepare_shadow()
        note = "employer portal history shows no submission; it remains a draft"
        code, payload, err = self.json_main("reconcile", "--pr", "4",
                                            "--outcome", "not_sent", "--note", note)
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["ok"])
        item = payload["item"]
        self.assertEqual(item["status"], "queued")
        self.assertNotIn("attempt_id", item)
        evidence = json.loads(item["reconciliation_evidence"])
        self.assertEqual(evidence["kind"], "not_submitted")
        self.assertIn("no submission", evidence["observation"])
        self.assertEqual(self.shadow_app(4)["state"], "queued")
        code, out, err = self.main("shadow-diff", "--scope", "queue", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["counts"], {})

    def test_reconcile_sent_marks_submitted_and_mirrors(self):
        self.prepare_shadow()
        note = "employer portal shows submitted confirmation 12345"
        code, payload, err = self.json_main("reconcile", "--pr", "8",
                                            "--outcome", "sent", "--note", note)
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["status"], "submitted")
        item = payload["item"]
        self.assertEqual(item["status"], "submitted")
        self.assertEqual(item["submitted_at"], "2027-01-05")
        self.assertEqual(item["confirmation_evidence"], note)
        self.assertEqual(item["attempt_state"], "submitted")
        self.assertIsInstance(payload["warnings"], list)
        self.assertEqual(self.shadow_app(8)["state"], "submitted")

        # Without a note, a concrete default confirmation is recorded.
        code, payload, err = self.json_main("reconcile", "--pr", "11", "--outcome", "sent")
        self.assertEqual(code, 0, err)
        item = payload["item"]
        self.assertEqual(item["status"], "submitted")
        self.assertEqual(item["submitted_at"], "2027-01-06")
        self.assertIn("submitted", item["confirmation_evidence"].lower())

    def test_reconcile_accepts_leading_dash_observations(self):
        self.prepare_shadow()
        code, payload, err = self.json_main(
            "reconcile", "--pr", "4", "--outcome", "not_sent",
            "--note", " -employer portal history shows no submission; still a draft")
        self.assertEqual(code, 0, err)
        item = payload["item"]
        self.assertEqual(item["status"], "queued")
        evidence = json.loads(item["reconciliation_evidence"])
        self.assertTrue(evidence["observation"].startswith(
            "-employer portal history shows no submission"))

    def test_reconcile_rejects_negated_sent_observations(self):
        self.prepare_shadow()
        before = self.queue.read_bytes()
        for note in (
                "never submitted; the portal only shows a draft",
                "didn't submit this application at all",
                "not submitted despite the reminder email",
                "no application was sent from this attempt",
                "no application submitted through this portal",
                "no submission was made from this attempt",
                "did not apply after closing the browser"):
            with self.subTest(note=note):
                code, payload, err = self.json_main(
                    "reconcile", "--pr", "8", "--outcome", "sent", "--note", note)
                self.assertEqual(code, 2)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"]["code"], "invalid_argument")
                self.assertIn("no submission", payload["error"]["message"])
                self.assertIn("jobpipe: ", err)
        self.assertEqual(self.queue.read_bytes(), before)
        code, payload, err = self.json_main(
            "reconcile", "--pr", "8", "--outcome", "not_sent",
            "--note", "not submitted; employer portal history shows a draft")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["item"]["status"], "queued")

    def test_reconcile_accepts_incidental_no_application_phrases_on_sent(self):
        self.prepare_shadow()
        for note in (
                "no application fee; submission received confirmation 12345",
                "no application ID was shown; application submitted receipt 12345"):
            with self.subTest(note=note):
                rows = [dict(row) for row in self.rows]
                for row in rows:
                    if row["pr_number"] == 8:
                        row.update({"status": "outcome_unknown",
                                    "attempt_id": "attempt-8",
                                    "attempt_state": "outcome_unknown",
                                    "outcome_unknown_at": "2027-01-07T00:00:00Z"})
                self.write_queue(rows)
                code, payload, err = self.json_main(
                    "reconcile", "--pr", "8", "--outcome", "sent", "--note", note)
                self.assertEqual(code, 0, err)
                self.assertEqual(payload["item"]["status"], "submitted")

    def test_reconcile_browser_owner_refusal_is_classified(self):
        self.prepare_shadow()
        self.rows.append(self.row(
            12, "outcome_unknown", attempt_id="attempt-12",
            attempt_state="outcome_unknown", outcome_unknown_at="2027-01-07T00:00:00Z",
            browser_owner_attempt_id="attempt-12", runner_id="runner-1",
            session_ref="session-1", lease_expires_at="2099-01-01T00:00:00Z"))
        self.write_queue(self.rows)
        before = self.queue.read_bytes()
        code, payload, err = self.json_main(
            "reconcile", "--pr", "12", "--outcome", "not_sent",
            "--note", "employer portal history shows no submission for this posting")
        self.assertEqual(code, 2)
        error = payload["error"]
        self.assertEqual(error["code"], "browser_owner_active")
        self.assertIn("own this browser", error["message"])
        self.assertIn("finish", error["hint"])
        self.assertEqual(self.queue.read_bytes(), before)

    def test_reconcile_refuses_non_outcome_unknown_rows(self):
        self.prepare_shadow()
        before = self.queue.read_bytes()
        cases = [
            (["--pr", "1", "--outcome", "not_sent"], "invalid_transition"),
            (["--pr", "5", "--outcome", "sent"], "invalid_transition"),
            (["--pr", "6", "--outcome", "not_sent"], "invalid_transition"),
            (["--pr", "7", "--outcome", "not_sent"], "invalid_transition"),
            (["--pr", "99", "--outcome", "not_sent"], "not_found"),
            (["--pr", "4", "--outcome", "maybe"], "invalid_argument"),
            (["--pr", "10", "--outcome", "sent"], "invalid_argument"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                code, payload, err = self.json_main("reconcile", *args)
                self.assertEqual(code, 2)
                self.assertEqual(payload["error"]["code"], expected)
                self.assertIn("jobpipe: ", err)
        self.assertEqual(self.queue.read_bytes(), before)


class HoldTests(ActionCase):
    def test_hold_update_permanent_unhold_round_trip_and_policy_sync(self):
        self.prepare_shadow()
        code, payload, err = self.json_main(
            "hold", "--company", "TikTok", "--until", "2027-01-01",
            "--reason", "campus cap until January")
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["updated"])
        self.assertEqual(payload["entry"]["company_aliases"], ["TikTok"])
        self.assertEqual(payload["until"], "2027-01-01")
        self.assertEqual(len(payload["policy"]), 1)
        self.assertEqual(payload["policy"][0]["database"], str(self.shadow_db))
        self.assertGreaterEqual(payload["policy"][0]["counts"]["created"], 1)
        text = self.gates.read_text()
        self.assertIn("# keep this header comment", text)
        self.assertIn("# keep this trailing note", text)
        self.assertIn("Nested Technologies", text)
        self.assertIn("awaiting their update after the interview", text)
        policy = self.policy_rows()
        self.assertEqual(policy["company:tiktok"]["action"], "hold")
        self.assertEqual(policy["company:tiktok"]["hold_until"], "2027-01-01")
        self.assertEqual(policy["company:tiktok"]["reason"], "campus cap until January")
        self.assertEqual(policy["company:tiktok"]["active"], 1)
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

        # An existing hold is updated cleanly, never duplicated.
        code, payload, err = self.json_main(
            "hold", "--company", "tiktok", "--until", "2027-03-01",
            "--reason", "extended")
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["updated"])
        self.assertEqual(payload["entry"]["company_aliases"], ["TikTok"])
        text = self.gates.read_text()
        self.assertEqual(text.lower().count("company_aliases"), 2)
        policy = self.policy_rows()
        self.assertEqual(policy["company:tiktok"]["hold_until"], "2027-03-01")
        self.assertEqual(policy["company:tiktok"]["reason"], "extended")
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

        # Omitting --until makes the hold permanent (a ban in the policy table).
        code, payload, err = self.json_main("hold", "--company", "TikTok",
                                            "--reason", "now permanent")
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["updated"])
        self.assertIsNone(payload["until"])
        self.assertNotIn("gate_until", payload["entry"])
        policy = self.policy_rows()
        self.assertEqual(policy["company:tiktok"]["action"], "ban")
        self.assertIsNone(policy["company:tiktok"]["hold_until"])
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

        code, payload, err = self.json_main("unhold", "--company", "TikTok")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["removed"], 1)
        self.assertEqual(payload["policy"][0]["counts"]["deactivated"], 1)
        text = self.gates.read_text()
        self.assertNotIn("TikTok", text)
        self.assertIn("Nested Technologies", text)
        self.assertIn("# keep this header comment", text)
        self.assertIn("# keep this trailing note", text)
        self.assertEqual(self.policy_rows()["company:tiktok"]["active"], 0)
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

        code, payload, err = self.json_main("unhold", "--company", "TikTok")
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "not_found")

    def test_hold_validation_errors_leave_files_and_policy_untouched(self):
        self.prepare_shadow()
        before = self.gates.read_bytes()
        policy_before = {key: dict(row) for key, row in self.policy_rows().items()}
        cases = [
            (["hold", "--company", "Acme", "--until", "2027-13-40"], "invalid_argument"),
            (["hold", "--company", "Acme", "--until", "01-02-2027"], "invalid_argument"),
            (["hold", "--company", "   "], "invalid_argument"),
            (["hold", "--company", "Comma, Inc"], "invalid_argument"),
            (["hold", "--company", "Acme", "--reason", "   "], "invalid_argument"),
            (["unhold", "--company", "  "], "invalid_argument"),
            (["unhold", "--company", "Missing Co"], "not_found"),
        ]
        for args, expected in cases:
            with self.subTest(args=args):
                code, payload, err = self.json_main(*args)
                self.assertEqual(code, 2)
                self.assertEqual(payload["error"]["code"], expected)
                self.assertIn("jobpipe: ", err)
        self.assertEqual(self.gates.read_bytes(), before)
        policy_after = {key: dict(row) for key, row in self.policy_rows().items()}
        self.assertEqual(policy_after, policy_before)

    def test_hold_update_preserves_block_scalar_reasons(self):
        self.prepare_shadow()
        self.gates.write_text(
            "- company_aliases: [Folded Co]\n"
            "  host: folded.example\n"
            "  gate_until: '2027-01-01'\n"
            "  reason: >-\n"
            "    waiting for the spring cycle to open\n"
            "    after the referral\n"
            "\n"
            "- company_aliases: [Literal Co]\n"
            "  gate_until: '2027-02-01'\n"
            "  reason: |\n"
            "    line one\n"
            "    line two\n")
        code, payload, err = self.json_main(
            "hold", "--company", "Folded Co", "--until", "2027-04-01")
        self.assertEqual(code, 0, err)
        text = self.gates.read_text()
        self.assertIn("reason: >-\n    waiting for the spring cycle to open\n"
                      "    after the referral", text)
        self.assertEqual(payload["entry"]["gate_until"], "2027-04-01")
        self.assertEqual(payload["entry"]["reason"],
                         "waiting for the spring cycle to open after the referral")
        policy = self.policy_rows()
        self.assertEqual(policy["company:folded co"]["reason"],
                         "waiting for the spring cycle to open after the referral")
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

        code, payload, err = self.json_main(
            "hold", "--company", "Literal Co", "--until", "2027-05-01")
        self.assertEqual(code, 0, err)
        text = self.gates.read_text()
        self.assertIn("reason: |\n    line one\n    line two", text)
        self.assertEqual(payload["entry"]["reason"], "line one\nline two")
        policy = self.policy_rows()
        self.assertEqual(policy["company:literal co"]["reason"], "line one\nline two")
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

    def test_hold_replaces_block_reason_when_reason_given(self):
        self.prepare_shadow()
        code, payload, err = self.json_main(
            "hold", "--company", "Nested Technologies", "--until", "2027-06-01",
            "--reason", "single line replacement")
        self.assertEqual(code, 0, err)
        text = self.gates.read_text()
        self.assertIn("reason: 'single line replacement'", text)
        self.assertNotIn("awaiting their update", text)
        self.assertEqual(payload["entry"]["reason"], "single line replacement")
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)

    def test_hold_skips_missing_shadow_db_without_creating_it(self):
        self.assertFalse(self.shadow_db.exists())
        code, payload, err = self.json_main(
            "hold", "--company", "Missing Db Co", "--until", "2027-07-01")
        self.assertEqual(code, 0, err)
        self.assertFalse(self.shadow_db.exists())
        self.assertEqual(payload["policy"], [])
        self.assertIn("does not exist", payload["warnings"][0])
        self.assertIn("skipped policy sync", payload["warnings"][0])
        self.assertIn("jobpipe: warning:", err)
        self.assertIn("Missing Db Co", self.gates.read_text())

        code, payload, err = self.json_main("unhold", "--company", "Missing Db Co")
        self.assertEqual(code, 0, err)
        self.assertFalse(self.shadow_db.exists())
        self.assertEqual(payload["policy"], [])
        self.assertIn("does not exist", payload["warnings"][0])

    def test_hold_restores_gates_when_policy_sync_fails(self):
        self.prepare_shadow()
        before = self.gates.read_bytes()
        with mock.patch.object(control.migrate, "import_policy",
                               side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(control.ControlError) as caught:
                control.hold(cfg.load(str(self.config)), "Rollback Co",
                             until="2027-07-01")
        self.assertEqual(caught.exception.code, "shadow_db_invalid")
        self.assertIn("rolled back", caught.exception.hint)
        self.assertEqual(self.gates.read_bytes(), before)
        self.assertNotIn("Rollback Co", self.gates.read_text())

    def test_hold_corrupt_shadow_db_fails_before_writing_gates(self):
        self.shadow_db.write_bytes(b"this is not a sqlite database")
        before = self.gates.read_bytes()
        code, payload, err = self.json_main(
            "hold", "--company", "Corrupt Db Co", "--until", "2027-07-01")
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "shadow_db_invalid")
        self.assertIn("shadow_db", payload["error"]["hint"])
        self.assertEqual(self.gates.read_bytes(), before)
        self.assertNotIn("Corrupt Db Co", self.gates.read_text())

        code, payload, err = self.json_main(
            "unhold", "--company", "Nested Technologies")
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "shadow_db_invalid")
        self.assertEqual(self.gates.read_bytes(), before)

    def test_hold_refuses_duplicate_existing_entries(self):
        self.gates.write_text(
            "- company_aliases: [Dup Co]\n  gate_until: '2027-01-01'\n  reason: one\n"
            "- company_aliases: [dup co]\n  gate_until: '2027-02-01'\n  reason: two\n")
        before = self.gates.read_bytes()
        code, payload, err = self.json_main("hold", "--company", "Dup Co")
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "duplicate_hold")
        self.assertEqual(self.gates.read_bytes(), before)

    def test_hold_without_shadow_db_skips_policy_sync(self):
        self.config.write_text(
            "github:\n  repo: example-user/resume\nrepo_dir: resume\ndata_dir: state\n")
        code, payload, err = self.json_main("hold", "--company", "Acme",
                                            "--until", "2027-05-01")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["policy"], [])
        self.assertIn("Acme", self.gates.read_text())

    def test_unhold_last_entry_leaves_a_valid_empty_gates_file(self):
        self.prepare_shadow()
        code, payload, err = self.json_main("unhold", "--company", "Nested Technologies")
        self.assertEqual(code, 0, err)
        self.assertEqual(payload["removed"], 1)
        text = self.gates.read_text()
        self.assertIn("# keep this header comment", text)
        self.assertIn("[]", text)
        self.assertEqual(self.main("shadow-diff", "--json")[0], 0)
        policy = self.policy_rows()
        self.assertEqual(policy["company:nested technologies"]["active"], 0)
        self.assertEqual(policy["host:jobs.example.com"]["active"], 0)


class RunTests(ActionCase):
    def dispatch(self, *argv):
        with mock.patch.object(cli.os, "execve") as execve:
            cli.main(list(argv))
        program, command, env = execve.call_args[0]
        self.assertEqual(program, sys.executable)
        return command, env

    def test_allowed_lanes_dispatch_to_existing_scripts(self):
        config = ["--config", str(self.config)]
        expected = {
            "discover": ["discover.py"],
            "rank": ["rank.py"],
            "tailor": ["tailor.py"],
            "automerge": ["automerge.py"],
            "enqueue": ["queue.py", "enqueue"],
        }
        for lane, prefix in expected.items():
            with self.subTest(lane=lane):
                command, _ = self.dispatch("run", *config, "--lane", lane)
                self.assertEqual(os.path.basename(command[1]), prefix[0])
                self.assertEqual(command[2:], prefix[1:])
        command, _ = self.dispatch("run", *config, "--lane", "shadow-diff")
        self.assertEqual(command[:3], [sys.executable, "-m", "jobpipe"])
        self.assertEqual(command[3:], ["shadow-diff", "--config", str(self.config)])

    def test_run_json_returns_structured_result_and_exit_code(self):
        self.prepare_shadow()
        code, payload, err = self.json_main("run", "--lane", "shadow-diff")
        self.assertEqual(code, 0, err)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "run")
        self.assertEqual(payload["lane"], "shadow-diff")
        self.assertFalse(payload["apply"])
        self.assertEqual(payload["returncode"], 0)
        self.assertIn("mismatches  none", payload["stdout"])

        rows = [dict(row) for row in self.rows]
        rows[0].update({"status": "queued"})
        self.write_queue(rows)
        code, payload, err = self.json_main("run", "--lane", "shadow-diff")
        self.assertEqual(code, 1)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["returncode"], 1)
        self.assertTrue(payload["stdout"])

    def test_argparse_failure_with_json_is_structured(self):
        code, out, err = self.main("retry", "--json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "invalid_arguments")
        self.assertTrue(payload["error"]["message"])
        self.assertEqual(set(payload), {"ok", "error"})
        self.assertIn("jobpipe: ", err)
        self.assertNotIn("usage:", out)
        self.assertNotIn("usage:", err)

        code, out, err = self.main("retry", "--pr", "1", "--bogus", "--json")
        self.assertEqual(code, 2)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "invalid_arguments")
        self.assertNotIn("usage:", err)

    def test_unknown_lane_fails_closed_without_running_anything(self):
        before = self.queue.read_bytes()
        for lane in ("rm -rf /", "pause", "resume", "serve", "drain", ""):
            with self.subTest(lane=lane), \
                    mock.patch.object(cli.os, "execve") as execve, \
                    mock.patch.object(cli.subprocess, "run") as run:
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = cli.main(["run", "--lane", lane, "--json",
                                     "--config", str(self.config)])
                payload = json.loads(out.getvalue())
                self.assertEqual(code, 2)
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["error"]["code"], "unknown_lane")
                self.assertIn("jobpipe: ", err.getvalue())
                execve.assert_not_called()
                run.assert_not_called()
        self.assertEqual(self.queue.read_bytes(), before)

    def test_automerge_apply_fails_closed_without_auto_merge(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.os, "execve") as execve, \
                mock.patch.object(cli.subprocess, "run") as run:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["run", "--lane", "automerge", "--apply", "--json",
                                 "--config", str(self.config)])
        payload = json.loads(out.getvalue())
        self.assertEqual(code, 2)
        self.assertEqual(payload["error"]["code"], "auto_merge_disabled")
        self.assertIn("auto_merge: true", payload["error"]["message"])
        self.assertIn("jobpipe: ", err.getvalue())
        execve.assert_not_called()
        run.assert_not_called()

        self.config.write_text(self.config.read_text() + "auto_merge: true\n")
        command, env = self.dispatch("run", "--config", str(self.config),
                                     "--lane", "automerge", "--apply")
        self.assertEqual(os.path.basename(command[1]), "automerge.py")
        self.assertEqual(command[2:], ["--apply"])
        self.assertEqual(env["JOBSEARCH_AUTO_MERGE"], "true")

    def test_apply_is_rejected_for_other_lanes(self):
        for lane in ("discover", "rank", "tailor", "enqueue", "shadow-diff"):
            with self.subTest(lane=lane):
                with mock.patch.object(cli.os, "execve") as execve:
                    code, payload, err = self.json_main("run", "--lane", lane, "--apply")
                self.assertEqual(code, 2)
                self.assertEqual(payload["error"]["code"], "invalid_argument")
                execve.assert_not_called()


class DropTests(ActionCase):
    def test_control_drop_skips_allowed_states_refuses_others_and_mirrors(self):
        self.prepare_shadow()
        config = cfg.load(str(self.config))
        for pr in (1, 3, 4, 7):
            with self.subTest(pr=pr):
                item = control.drop(config, pr, "owner dropped for testing")
                self.assertEqual(item["status"], "skipped")
                self.assertEqual(item["skip_note"], "owner dropped for testing")
                self.assertEqual(self.shadow_app(pr)["state"], "skipped")
        before = self.queue.read_bytes()
        for pr, expected in ((5, "invalid_transition"), (6, "invalid_transition"),
                             (99, "not_found")):
            with self.subTest(pr=pr):
                with self.assertRaises(control.ControlError) as caught:
                    control.drop(config, pr, "refused")
                self.assertEqual(caught.exception.code, expected)
        with self.assertRaises(control.ControlError) as caught:
            control.drop(config, 1, "   ")
        self.assertEqual(caught.exception.code, "invalid_argument")
        self.assertEqual(self.queue.read_bytes(), before)


class RunCommandLayerTests(ActionCase):
    def test_control_run_lane_command_guards_and_dispatches_apply(self):
        config = cfg.load(str(self.config))
        with self.assertRaises(control.ControlError) as caught:
            control.run_lane_command(config, "rank", apply=True)
        self.assertEqual(caught.exception.code, "invalid_argument")
        with self.assertRaises(control.ControlError) as caught:
            control.run_lane_command(config, "automerge", apply=True)
        self.assertEqual(caught.exception.code, "auto_merge_disabled")
        with self.assertRaises(control.ControlError) as caught:
            control.run_lane_command(config, "rm -rf /")
        self.assertEqual(caught.exception.code, "unknown_lane")
        self.config.write_text(
            self.config.read_text() + "auto_merge: true\n")
        config = cfg.load(str(self.config))
        completed = mock.Mock(
            returncode=0,
            stdout=json.dumps({"ok": True, "action": "run",
                               "lane": "automerge", "apply": True,
                               "returncode": 0}),
            stderr="")
        with mock.patch.object(control.subprocess, "run",
                               return_value=completed) as run:
            result = control.run_lane_command(config, "automerge", apply=True)
        self.assertEqual(result, {"ok": True, "lane": "automerge",
                                  "apply": True, "returncode": 0})
        command = run.call_args[0][0]
        self.assertIn("--apply", command)
        self.assertEqual(command[:4], [sys.executable, "-m", "jobpipe", "run"])


class CommandSurfaceTests(ActionCase):
    def test_serve_enable_actions_flag_dispatches_to_dashboard_server(self):
        with mock.patch.object(cli.os, "execve") as execve:
            cli.main(["serve", "--config", str(self.config),
                      "--enable-actions"])
        program, command, env = execve.call_args[0]
        self.assertEqual(program, sys.executable)
        self.assertEqual(os.path.basename(command[1]), "dashboard_server.py")
        self.assertEqual(command[2:], ["--enable-actions"])
        self.assertEqual(env["JOBPIPE_CONFIG"], str(self.config))

        with mock.patch.object(cli.os, "execve") as execve:
            cli.main(["serve", "--config", str(self.config), "--", "--help"])
        command = execve.call_args[0][1]
        self.assertEqual(command[2:], ["--help"])

    def test_no_pause_or_resume_command_exists(self):
        parser = cli.build_parser()
        subparsers = next(action for action in parser._actions
                          if getattr(action, "choices", None) and
                          action.dest == "command")
        names = set(subparsers.choices)
        self.assertNotIn("pause", names)
        self.assertNotIn("resume", names)
        for expected in ("retry", "reconcile", "hold", "unhold", "run", "drop"):
            self.assertIn(expected, names)
        for name in ("pause", "resume"):
            proc = subprocess.run(
                [sys.executable, "-m", "jobpipe", name, "--config", str(self.config)],
                cwd=str(self.root), capture_output=True, text=True, timeout=60,
                env=dict(os.environ, PYTHONPATH=str(ROOT)))
            self.assertEqual(proc.returncode, 2)
            self.assertIn("invalid choice", proc.stderr)


if __name__ == "__main__":
    unittest.main()
