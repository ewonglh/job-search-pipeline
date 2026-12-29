"""Offline tests for the state machine, the approval guard and claim selection."""
from datetime import datetime
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import db, states  # noqa: E402
from jobpipe.states import ApprovalError, State, TransitionError, transition  # noqa: E402

# Written out by hand, so an accidental edit of TRANSITIONS fails here.
LEGAL = {
    "discovered": "ranked skipped blocked failed retired",
    "ranked": "selected skipped blocked failed retired",
    "selected": "tailoring skipped blocked failed retired",
    "tailoring": "in_review skipped blocked failed retired",
    "in_review": "approved tailoring skipped blocked failed retired",
    "approved": "queued in_review skipped blocked failed retired",
    "queued": "claimed skipped blocked failed retired",
    "claimed": "submitted queued skipped blocked failed retired",
    "submitted": "interview rejected offer withdrawn",
    "interview": "offer rejected withdrawn",
    "offer": "withdrawn",
    "rejected": "", "withdrawn": "",
    "skipped": "ranked retired",
    "blocked": "ranked selected tailoring in_review queued submitted skipped failed retired",
    "failed": "ranked selected tailoring in_review queued skipped blocked retired",
    "retired": "",
}
HASHES = {name: str(n) * (40 if n < 3 else 64) for n, name in enumerate(states.HASHES, 1)}
T0 = "2027-01-01T00:00:00Z"
T1 = "2027-01-02T00:00:00Z"


class StateCase(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.addCleanup(self.conn.close)
        self.count = 0

    def app(self, state="discovered", **columns):
        """Insert a row directly in ``state``."""
        self.count += 1
        app_id = states.create(self.conn, "link:https://example.com/%d" % self.count,
                               actor="test", company="Example %d" % self.count, now=T0)
        columns["state"] = state
        self.conn.execute("UPDATE applications SET %s WHERE id = ?"
                          % ", ".join(k + " = ?" for k in columns),
                          tuple(columns.values()) + (app_id,))
        return app_id

    def row(self, app_id):
        return self.conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()

    def events(self, app_id):
        return self.conn.execute("SELECT * FROM events WHERE application_id = ? ORDER BY id",
                                 (app_id,)).fetchall()

    def approve(self, app_id, **changes):
        return states.record_review(self.conn, app_id, "approve", reviewer="reviewer-1",
                                    **dict(HASHES, **changes))


class TransitionTests(StateCase):
    def test_every_pair_of_states(self):
        self.assertEqual({s.value for s in State}, set(LEGAL))
        for source in State:
            for target in State:
                with self.subTest(source=source.value, target=target.value):
                    app = self.app(source.value, enqueued_at=T0, attempts=1)
                    self.approve(app)
                    if target.value in LEGAL[source.value].split():
                        row = transition(self.conn, app, target, actor="test", reason="why")
                        self.assertEqual(row["state"], target.value)
                        event = self.events(app)[-1]
                        self.assertEqual((event["from_state"], event["to_state"]),
                                         (source.value, target.value))
                    else:
                        with self.assertRaisesRegex(TransitionError, "illegal transition"):
                            transition(self.conn, app, target, actor="test", reason="why")
                        self.assertEqual(self.row(app)["state"], source.value)
                        self.assertEqual(len(self.events(app)), 1)

    def test_full_path_records_each_step(self):
        app = self.app()
        for state in ("ranked", "selected", "tailoring"):
            transition(self.conn, app, state, actor="lane", now=T0)
        transition(self.conn, app, "in_review", actor="lane", pr_number=7,
                   variant="variants/a/resume.pdf", now=T0)
        self.approve(app)
        transition(self.conn, app, "approved", actor="owner", now=T0)
        row = transition(self.conn, app, "queued", actor="lane", current_hashes=HASHES, now=T0)
        self.assertEqual((row["pr_number"], row["enqueued_at"]), (7, T0))
        row = transition(self.conn, app, "claimed", actor="drain", claim_owner="run-1", now=T1)
        self.assertEqual((row["claim_owner"], row["claim_started_at"], row["attempts"]),
                         ("run-1", T1, 1))
        row = transition(self.conn, app, "submitted", actor="drain",
                         evidence={"confirmation": "ref"}, now=T1)
        self.assertEqual((row["submitted_at"], row["claim_owner"]), (T1, None))
        transition(self.conn, app, "interview", actor="owner")
        events = self.events(app)
        self.assertEqual([e["to_state"] for e in events],
                         ["discovered", "ranked", "selected", "tailoring", "in_review",
                          "approved", "queued", "claimed", "submitted", "interview"])
        self.assertEqual(json.loads(events[8]["evidence_json"]), {"confirmation": "ref"})

    def test_row_and_event_change_together(self):
        app = self.app()
        with mock.patch.object(states, "add_event", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                transition(self.conn, app, "ranked", actor="test")
        self.assertEqual(self.row(app)["state"], "discovered")
        with self.assertRaises(TransitionError):
            transition(self.conn, app, "ranked", actor=" ")
        self.assertEqual(self.row(app)["state"], "discovered")

    def test_bad_arguments(self):
        app = self.app()
        for target, kwargs in (("nonsense", {}), ("blocked", {}), ("failed", {"reason": " "}),
                               ("ranked", {"retry_after": T1}), ("ranked", {"pr_number": 1}),
                               ("ranked", {"current_hashes": HASHES})):
            with self.subTest(target=target, **kwargs), self.assertRaises(TransitionError):
                transition(self.conn, app, target, actor="test", **kwargs)
        with self.assertRaisesRegex(TransitionError, "does not exist"):
            transition(self.conn, 999, "ranked", actor="test")

    def test_only_one_of_two_connections_wins_a_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "x.sqlite3")
            one, two = db.connect(path), db.connect(path)
            try:
                app = states.create(one, "link:https://example.com/1", actor="test")
                one.execute("UPDATE applications SET state = 'queued', enqueued_at = ?", (T0,))
                self.assertEqual(states.select_next_claimable(one)["id"], app)
                self.assertEqual(states.select_next_claimable(two)["id"], app)
                transition(one, app, "claimed", actor="one")
                with self.assertRaises(TransitionError):
                    transition(two, app, "claimed", actor="two")
                self.assertEqual(states.select_next_claimable(two), None)
            finally:
                one.close()
                two.close()


class ApprovalTests(StateCase):
    def queue(self, app, **kwargs):
        return transition(self.conn, app, "queued", actor="test", **kwargs)

    def refused(self, app, pattern, **kwargs):
        with self.assertRaisesRegex(ApprovalError, pattern):
            self.queue(app, **kwargs)
        self.assertEqual(len(self.events(app)), 1)

    def test_needs_a_complete_approval(self):
        app = self.app("approved")
        self.refused(app, "not an approval")
        for name in states.HASHES:
            with self.subTest(name), self.assertRaisesRegex(ApprovalError, name):
                self.approve(app, **{name: ""})
        self.approve(app)
        self.assertEqual(self.queue(app)["state"], "queued")

    def test_each_changed_hash_is_stale(self):
        for name in states.HASHES:
            for value in ("f" * 40, "", None):
                with self.subTest(name=name, value=value):
                    app = self.app("approved")
                    self.approve(app)
                    self.refused(app, "stale: " + name, current_hashes=dict(HASHES, **{name: value}))
        app = self.app("approved")
        self.approve(app)
        self.refused(app, "unknown review hash", current_hashes={"head": "x"})
        self.queue(app, current_hashes={"head_sha": HASHES["head_sha"]})

    def test_newest_review_decides(self):
        app = self.app("approved")
        self.approve(app)
        states.record_review(self.conn, app, "revise", reviewer="reviewer-1")
        self.refused(app, "not an approval")

    def test_review_of_another_pr_or_invalid_import_is_refused(self):
        app = self.app("approved", pr_number=1)
        self.approve(app)
        self.conn.execute("UPDATE applications SET pr_number = 2 WHERE id = ?", (app,))
        self.refused(app, "different pull request")
        self.conn.execute("UPDATE applications SET pr_number = 1 WHERE id = ?", (app,))
        self.conn.execute("UPDATE reviews SET valid = 0")
        self.refused(app, "review contract")

    def test_parked_row_cannot_skip_review(self):
        for parked in ("blocked", "failed"):
            with self.subTest(parked):
                app = self.app("tailoring")
                transition(self.conn, app, parked, actor="test", reason="x")
                with self.assertRaises(ApprovalError):
                    self.queue(app)
        # Reconsidering a row that was queued once does not carry its approval over.
        app = self.app("queued", enqueued_at=T0)
        for state in ("skipped", "ranked", "blocked"):
            transition(self.conn, app, state, actor="test", reason="x")
        with self.assertRaises(ApprovalError):
            self.queue(app)

    def test_queued_row_can_be_requeued_and_keeps_its_place(self):
        app = self.app("queued", enqueued_at=T0)
        states.park_blocked(self.conn, app, actor="test", reason="captcha")
        self.assertEqual(self.queue(app, now=T1)["enqueued_at"], T0)

    def test_blocked_row_is_submitted_only_after_a_claim(self):
        app = self.app("tailoring")
        transition(self.conn, app, "blocked", actor="test", reason="x")
        with self.assertRaisesRegex(TransitionError, "only a claimed"):
            transition(self.conn, app, "submitted", actor="test")

    def test_unknown_outcome_needs_evidence(self):
        for target in ("queued", "failed", "skipped", "submitted"):
            with self.subTest(target):
                app = self.app("blocked", enqueued_at=T0, attempts=1,
                               reason=states.OUTCOME_UNKNOWN + ": crashed")
                with self.assertRaisesRegex(TransitionError, "evidence"):
                    transition(self.conn, app, target, actor="test", reason="x")
                transition(self.conn, app, target, actor="test", reason="x",
                           evidence={"source": "portal", "seen": "no application"})


class ClaimTests(StateCase):
    def test_order_is_priority_then_age_then_pr(self):
        late = self.app("queued", enqueued_at=T1, pr_number=1)
        tie = self.app("queued", enqueued_at=T0, pr_number=9)
        first = self.app("queued", enqueued_at=T0, pr_number=3)
        urgent = self.app("queued", enqueued_at=T1, priority=5)
        order = []
        while True:
            row = states.select_next_claimable(self.conn)
            if row is None:
                break
            order.append(row["id"])
            transition(self.conn, row["id"], "claimed", actor="test")
        self.assertEqual(order, [urgent, first, tie, late])

    def test_blocked_and_future_rows_do_not_hold_up_the_queue(self):
        oldest = self.app("queued", enqueued_at="2026-01-01T00:00:00Z", priority=9)
        self.app("queued", enqueued_at="2026-01-02T00:00:00Z", priority=9,
                 retry_after="2027-01-03T00:00:00Z")
        good = self.app("queued", enqueued_at=T0)
        self.assertEqual(states.select_next_claimable(self.conn, now=T1)["id"], oldest)
        row = states.park_blocked(self.conn, oldest, actor="test", reason="missing link",
                                  retry_after="2027-02-01T08:00:00+08:00")
        self.assertEqual((row["state"], row["reason"], row["retry_after"]),
                         ("blocked", "missing link", "2027-02-01T00:00:00Z"))
        self.assertEqual(states.select_next_claimable(self.conn, now=T1)["id"], good)

    def test_retry_after_is_inclusive_and_cleared_by_the_claim(self):
        app = self.app("queued", enqueued_at=T0, retry_after=T1)
        self.assertIsNone(states.select_next_claimable(self.conn, now=T0))
        self.assertEqual(states.select_next_claimable(self.conn, now=T1)["id"], app)
        self.assertIsNone(transition(self.conn, app, "claimed", actor="test")["retry_after"])
        row = transition(self.conn, app, "queued", actor="test", retry_after=T1)
        self.assertEqual((row["retry_after"], row["claim_owner"]), (T1, None))


class PolicyTests(StateCase):
    BAN = ("company:blocked pte. ltd.", "ban", None)
    HOLD = ("host:capped.example", "hold", "2027-01-10")
    DURING, LAST_DAY, AFTER = (datetime(2027, 1, day, 12).astimezone() for day in (5, 10, 11))

    def policy(self, pattern, action, until, active=1):
        self.conn.execute("INSERT INTO policy (match_pattern, action, hold_until, reason, active) "
                          "VALUES (?,?,?,'owner said so',?)", (pattern, action, until, active))

    def next_id(self, now):
        row = states.select_next_claimable(self.conn, now=now)
        return row and row["id"]

    def test_banned_and_held_rows_are_never_claimed(self):
        self.policy(*self.BAN)
        self.policy(*self.HOLD)
        banned = self.app("queued", company="  Blocked  PTE. Ltd. ", priority=9, enqueued_at=T0)
        held = self.app("queued", link="https://jobs.capped.example:443/1", priority=8,
                        enqueued_at=T0)
        lookalike = self.app("queued", link="https://notcapped.example/1", company="Blocked",
                             enqueued_at=T0)
        self.assertEqual(self.next_id(self.DURING), lookalike)
        self.assertEqual(self.next_id(self.LAST_DAY), lookalike)
        self.assertEqual(self.next_id(self.AFTER), held)
        for app in (banned, held):
            with self.assertRaisesRegex(states.PolicyError, "owner said so"):
                transition(self.conn, app, "claimed", actor="test", now=self.DURING)
            self.assertEqual(self.row(app)["state"], "queued")

    def test_claim_next_parks_what_it_passes_and_holds_come_back(self):
        self.policy(*self.BAN)
        self.policy(*self.HOLD)
        banned = self.app("queued", company="Blocked Pte. Ltd.", priority=9, enqueued_at=T0)
        held = self.app("queued", link="https://capped.example/1", priority=8, enqueued_at=T0)
        good = self.app("queued", enqueued_at=T0)
        row = states.claim_next(self.conn, actor="drain", claim_owner="run-1", now=self.DURING)
        self.assertEqual((row["id"], row["state"], row["claim_owner"]), (good, "claimed", "run-1"))
        self.assertEqual((self.row(banned)["state"], self.row(banned)["retry_after"]),
                         ("blocked", None))
        self.assertEqual(self.row(held)["state"], "blocked")
        self.assertIsNone(states.claim_next(self.conn, actor="drain", now=self.LAST_DAY))
        self.assertEqual(states.requeue_due_blocked(self.conn, now=self.LAST_DAY)["requeued"], [])
        result = states.requeue_due_blocked(self.conn, now=self.AFTER)
        self.assertEqual([item["id"] for item in result["requeued"]], [held])
        self.assertEqual(states.claim_next(self.conn, actor="drain", now=self.AFTER)["id"], held)

    def test_inactive_and_overlapping_rules(self):
        app = self.app("queued", company="Capped", link="https://capped.example/1", enqueued_at=T0)
        self.policy("company:capped", "ban", None, active=0)
        self.assertEqual(self.next_id(self.DURING), app)
        self.policy(*self.HOLD)
        self.conn.execute("UPDATE policy SET active = 1")
        self.assertIsNone(self.next_id(self.AFTER))     # the ban outlasts the hold

    def test_skip_list_conflict(self):
        skipped = json.dumps({"queue": [{}], "skipped": [{"company": "Example", "role": "Intern"}]})
        listed = self.app("queued", payload_json=skipped, priority=9, enqueued_at=T0)
        same = self.app("queued", company="EXAMPLE", role="intern", priority=8, enqueued_at=T0)
        other = self.app("queued", company="Example", role="Analyst", enqueued_at=T0,
                         payload_json=json.dumps({"queue": [{"status": "skipped"}]}))
        self.assertEqual(self.next_id(T1), other)
        for app in (listed, same):
            with self.assertRaisesRegex(states.PolicyError, "skip_list"):
                transition(self.conn, app, "claimed", actor="test")
        # An import never lifts a skip. Taking the row off the list here does.
        states.add_event(self.conn, listed, "skipped", "queued", states.LEGACY_ACTOR, "", None, T1)
        self.assertEqual(self.next_id(T1), other)
        states.add_event(self.conn, listed, "skipped", "ranked", "owner", "", None, T1)
        self.assertEqual(self.next_id(T1), listed)


class RequeueTests(StateCase):
    def test_only_due_rows_return_with_an_event(self):
        due = self.app("blocked", enqueued_at=T0, retry_after=T1, reason="site down", attempts=1)
        future = self.app("blocked", enqueued_at=T0, retry_after="2027-01-02T00:00:01Z")
        never = self.app("blocked", enqueued_at=T0)
        failed = self.app("failed", enqueued_at=T0, retry_after=T0)
        result = states.requeue_due_blocked(self.conn, now=T1)
        self.assertEqual([item["id"] for item in result["requeued"]], [due])
        self.assertEqual(result["refused"], [])
        row = self.row(due)
        self.assertEqual((row["state"], row["retry_after"], row["enqueued_at"], row["attempts"]),
                         ("queued", None, T0, 1))
        event = self.events(due)[-1]
        self.assertEqual((event["from_state"], event["to_state"], event["actor"], event["ts"]),
                         ("blocked", "queued", "scheduler", T1))
        self.assertEqual([self.row(app)["state"] for app in (future, never, failed)],
                         ["blocked", "blocked", "failed"])
        self.assertEqual(states.requeue_due_blocked(self.conn, now=T1)["requeued"], [])

    def test_a_refused_row_does_not_stop_the_others(self):
        unknown = self.app("blocked", enqueued_at=T0, retry_after=T0,
                           reason=states.OUTCOME_UNKNOWN + ": timed out")
        unreviewed = self.app("blocked", retry_after=T0)
        good = self.app("blocked", enqueued_at=T0, retry_after=T1)
        result = states.requeue_due_blocked(self.conn, now=T1)
        self.assertEqual([item["id"] for item in result["refused"]], [unknown, unreviewed])
        self.assertIn("evidence", result["refused"][0]["error"])
        self.assertEqual([item["id"] for item in result["requeued"]], [good])
        self.assertEqual(self.row(unknown)["state"], "blocked")
        self.assertEqual(len(self.events(unknown)), 1)


if __name__ == "__main__":
    unittest.main()
