#!/usr/bin/env python3
"""Synthetic checks for the retry-later claim lane.

An item the main lane cannot claim leaves the FIFO head as ``retry_later``
(with ``claim --next --defer-unclaimable``) instead of stalling every later
item. ``claim --next --lane retry-later`` retries due items after 1 day, then
3 days, and an item is ``blocked`` on its third failed claim.
"""
import contextlib
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from unittest import mock

from test_isolation import isolate

isolate()

import queue as q
import tailor

GIT = ["git", "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
       "-c", "commit.gpgsign=false"]


def git(repo, *args):
    done = subprocess.run(GIT + ["-C", repo, *args], capture_output=True, text=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout.strip()


PROFILE = """availability: 1 May 2027 to 31 August 2027
degree: Bachelor of Computing
degree_completed: No
expected_graduation: 2028-05
current_year: Year 2
program_length_years: 4
citizenship: Singapore citizen
work_authorisation_country: Singapore
work_authorisation: Valid student authorization in Singapore without employer sponsorship
credit_bearing_internship: Yes
school_approval: Yes
"""
JD_FIT = "Internship period: 9 May 2027 to 1 August 2027."
JD_CONFLICT = "Internship period: 1 January 2027 to 30 June 2027."
UNKNOWN = {"status": "unknown", "reason_codes": ["credit_unknown"]}


def link(pr):
    return "https://fixture.invalid/jobs/%d" % pr


def make_case(root, prs=(12, 13)):
    """One queued item per PR, oldest first, each with its own current posting."""
    root = os.fspath(root)
    repo = os.path.join(root, "repo")
    os.makedirs(os.path.join(repo, "data"), exist_ok=True)
    origin = os.path.join(root, "origin.git")
    subprocess.run(GIT + ["init", "--bare", "-q", origin], check=True)
    subprocess.run(GIT + ["init", "-q", "-b", "main", repo], check=True)
    git(repo, "remote", "add", "origin", origin)
    profile_path = os.path.join(repo, "data", "profile.yaml")
    with open(profile_path, "w", encoding="utf-8") as fh:
        fh.write(PROFILE)
    postings = [{"company": "Fixture Co %d" % pr, "role": "Software Engineering Intern",
                 "title": "Software Engineering Intern", "source": "Company ATS",
                 "link": link(pr)} for pr in prs]
    with open(os.path.join(repo, "data", "postings.json"), "w", encoding="utf-8") as fh:
        json.dump(postings, fh)
    with open(os.path.join(repo, "applications.yaml"), "w", encoding="utf-8") as fh:
        fh.write("[]\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "tracker")
    git(repo, "push", "-q", "origin", "main")
    skipped_path = os.path.join(root, "skipped.yaml")
    gates_path = os.path.join(root, "gates.yaml")
    for path in (skipped_path, gates_path):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("[]\n")
    queue_path = os.path.join(root, "queue.yaml")
    q.write_queue(queue_path, [{
        "link": link(pr), "pr": "https://github.com/example/resume/pull/%d" % pr,
        "pr_number": pr, "status": "queued",
        "enqueued_at": "2026-12-0%dT00:00:00Z" % (index + 1),
        "variant": "variants/fixture-co-%d-swe/resume.tex" % pr,
    } for index, pr in enumerate(prs)])
    return {"root": root, "repo": repo, "profile": profile_path,
            "skipped": skipped_path, "gates": gates_path, "queue": queue_path}


def jd_by_pr(texts):
    """A fetch_jd stand-in: PR number -> JD text (None means no fetchable JD)."""
    def fetch(posting):
        pr = int(posting["link"].rsplit("/", 1)[1])
        text = texts.get(pr)
        return {} if text is None else {"jd_text": text}
    return fetch


def run_claim(case, *extra_args):
    """Run ``claim --next --json``; return (exit code, parsed stdout, stderr)."""
    args = ["claim", "--next", "--json", "--queue", case["queue"], "--repo", case["repo"],
            "--profile", case["profile"],
            "--runner-id", "retry-runner", "--session-ref", "retry-session", *extra_args]
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with mock.patch.object(tailor, "SKIPPED_FILE", case["skipped"]), \
                mock.patch.object(tailor, "GATE_FILE", case["gates"]), \
                mock.patch.dict(os.environ, {
                    "JOBSEARCH_BROWSER_OWNERSHIP_VERIFIER": shlex.quote(sys.executable)}):
            rc = q.main(args)
    text = out.getvalue().strip()
    return rc, (json.loads(text) if text else None), err.getvalue()


def rows_by_pr(case):
    return {int(row["pr_number"]): row for row in q.load_queue(case["queue"])}


def make_due(case, pr):
    """Simulate the backoff elapsing by moving ``retry_after`` into the past."""
    rows = q.load_queue(case["queue"])
    for row in rows:
        if int(row["pr_number"]) == pr:
            row["retry_after"] = "2000-01-01T00:00:00Z"
    q.write_queue(case["queue"], rows)


def stamp(value):
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def assert_backoff(row, days):
    delta = stamp(row["retry_after"]) - stamp(row["retry_later_last_at"])
    assert delta == timedelta(days=days), (row, delta)


RETRY = ("--lane", "retry-later")
DEFER = ("--defer-unclaimable",)


# Without --defer-unclaimable the main lane keeps its fail-closed behaviour:
# an ineligible head blocks the claim and stays queued.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_CONFLICT, 13: JD_FIT})):
        rc, payload, error = run_claim(case)
    assert rc == 2 and payload is None, (rc, payload)
    assert "claim requires eligible" in error, error
    rows = rows_by_pr(case)
    assert rows[12]["status"] == "queued" and "retry_later_count" not in rows[12]
    assert rows[13]["status"] == "queued" and not rows[13].get("attempt_id")


# With --defer-unclaimable a terminal refusal (ineligible) is retired directly
# with its reason code and the next eligible item is claimed in the same call.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_CONFLICT, 13: JD_FIT})):
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0, rc
    assert set(payload) == {"claim", "deferred"}, payload
    assert int(payload["claim"]["pr_number"]) == 13
    assert payload["claim"]["status"] == "in_progress"
    assert len(payload["deferred"]) == 1
    deferred = payload["deferred"][0]
    assert deferred["pr_number"] == 12 and deferred["status"] == "retired"
    assert deferred["retired_reason"] == "ineligible"
    assert "claim requires eligible" in deferred["reason"]
    rows = rows_by_pr(case)
    first = rows[12]
    assert first["status"] == "retired"
    assert first["retired_reason"] == "ineligible"
    assert "claim requires eligible" in first["retired_note"]
    assert q._utc_stamp(first["retired_at"]) is not None
    assert not first.get("attempt_id") and not first.get("submit_gate")
    assert "retry_after" not in first and "retry_later_count" not in first
    assert rows[13]["status"] == "in_progress" and rows[13]["attempt_id"]
    assert "claim_lane" not in rows[13]


# Terminal claim refusals retire with their reason codes: an ineligible item
# and an owner-skipped posting leave nothing deferred behind.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with open(case["skipped"], "w", encoding="utf-8") as fh:
        fh.write("- company: Fixture Co 13\n  role: Software Engineering Intern\n")
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_CONFLICT, 13: JD_FIT})):
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0, rc
    assert payload["claim"] is None
    assert [d["pr_number"] for d in payload["deferred"]] == [12, 13], payload
    assert [(d["status"], d["retired_reason"]) for d in payload["deferred"]] == [
        ("retired", "ineligible"), ("retired", "owner_dropped")], payload
    rows = rows_by_pr(case)
    assert rows[12]["status"] == "retired" and rows[12]["retired_reason"] == "ineligible"
    assert rows[13]["status"] == "retired" and rows[13]["retired_reason"] == "owner_dropped"


# Explicit closure and an owner gate also retire immediately with their codes.
for label, setup, expected in (
        ("closed", {"closed": True}, "posting_closed"),
        ("owner gate", {"gates": '- company_aliases: [Fixture Co 12]\n'
                                 '  gate_until: "2099-12-31"\n  reason: "no"\n'},
         "policy_hold")):
    with tempfile.TemporaryDirectory() as directory:
        case = make_case(directory, prs=(12,))
        if "gates" in setup:
            with open(case["gates"], "w", encoding="utf-8") as fh:
                fh.write(setup["gates"])
        with mock.patch.object(tailor, "fetch_jd", return_value={"jd_text": JD_FIT}), \
                mock.patch.object(tailor, "is_explicitly_closed",
                                  return_value=bool(setup.get("closed"))):
            rc, payload, _ = run_claim(case, *DEFER)
        assert rc == 0 and payload["claim"] is None, (label, payload)
        assert payload["deferred"][0]["status"] == "retired", (label, payload)
        assert payload["deferred"][0]["retired_reason"] == expected, (label, payload)
        row = rows_by_pr(case)[12]
        assert row["status"] == "retired" and row["retired_reason"] == expected, (label, row)


# A dated owner hold is temporary: the item stays retryable, not retired.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory, prs=(12,))
    with open(case["gates"], "w", encoding="utf-8") as fh:
        fh.write('- company_aliases: [Fixture Co 12]\n'
                 '  gate_until: "2098-12-31"\n  reason: "temporary hold"\n')
    with mock.patch.object(tailor, "fetch_jd", return_value={"jd_text": JD_FIT}):
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0 and payload["claim"] is None, payload
    deferred = payload["deferred"][0]
    assert deferred["status"] == "retry_later", payload
    assert "temporary owner application hold" in deferred["reason"], deferred
    row = rows_by_pr(case)[12]
    assert row["status"] == "retry_later" and "retired_reason" not in row, row


# A duplicate tracker row is terminal too: a deferring claim retires it.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory, prs=(12,))
    with open(os.path.join(case["repo"], "applications.yaml"), "w", encoding="utf-8") as fh:
        fh.write("- company: Fixture Co 12\n  role: Software Engineering Intern\n"
                 "  link: %s\n  status: applied\n  pr_number: 12\n" % link(12))
    git(case["repo"], "add", "applications.yaml")
    git(case["repo"], "commit", "-q", "-m", "submitted tracker")
    git(case["repo"], "push", "-q", "origin", "main")
    with mock.patch.object(tailor, "fetch_jd", return_value={"jd_text": JD_FIT}):
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0 and payload["claim"] is None, payload
    assert payload["deferred"][0]["status"] == "retired", payload
    assert payload["deferred"][0]["retired_reason"] == "duplicate", payload
    row = rows_by_pr(case)[12]
    assert row["status"] == "retired" and row["retired_reason"] == "duplicate", row


# A JD that cannot be fetched may be an outage that would refuse every item,
# so the item is deferred and the deferring claim stops after it.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: None, 13: JD_FIT})) as fetch:
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0, rc
    assert fetch.call_count == 1, fetch.call_count
    assert payload["claim"] is None
    assert [d["pr_number"] for d in payload["deferred"]] == [12]
    assert "could not be fetched" in payload["deferred"][0]["reason"]
    rows = rows_by_pr(case)
    assert rows[12]["status"] == "retry_later"
    assert rows[13]["status"] == "queued" and not rows[13].get("attempt_id")


# A failing eligibility evaluator is not a fact about the posting: the claim
# stops and nothing is deferred.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_FIT, 13: JD_FIT})), \
            mock.patch("eligibility.evaluate", return_value={"status": "unavailable"}):
        rc, payload, error = run_claim(case, *DEFER)
    assert rc == 2 and payload is None, (rc, payload)
    assert "eligibility is unavailable" in error, error
    assert all(row["status"] == "queued" for row in rows_by_pr(case).values())


# One deferring claim defers at most MAX_DEFERRALS_PER_CLAIM items.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory, prs=(12, 13, 14))
    with mock.patch.object(q, "MAX_DEFERRALS_PER_CLAIM", 2), \
            mock.patch.object(tailor, "fetch_jd",
                              side_effect=jd_by_pr({12: JD_FIT, 13: JD_FIT, 14: JD_FIT})), \
            mock.patch("eligibility.evaluate", return_value=UNKNOWN):
        rc, payload, _ = run_claim(case, *DEFER)
    assert rc == 0 and payload["claim"] is None, payload
    assert [d["pr_number"] for d in payload["deferred"]] == [12, 13]
    assert all(d["status"] == "retry_later" for d in payload["deferred"]), payload
    assert rows_by_pr(case)[14]["status"] == "queued"


# Lane boundaries: the main lane never selects retry_later items, the retry
# lane never selects queued items, and it waits for the backoff to elapse.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_FIT, 13: None})), \
            mock.patch("eligibility.evaluate", return_value=UNKNOWN):
        run_claim(case, *DEFER)
        run_claim(case, *DEFER)
    assert all(row["status"] == "retry_later" for row in rows_by_pr(case).values())
    with mock.patch.object(tailor, "fetch_jd") as fetch:
        rc, payload, _ = run_claim(case, *DEFER)
        assert (rc, payload) == (0, {"claim": None, "deferred": []}), (rc, payload)
        rc, payload, _ = run_claim(case, *RETRY)
        assert (rc, payload) == (0, {"claim": None, "deferred": []}), (rc, payload)
        fetch.assert_not_called()
    # Without --defer-unclaimable the main lane keeps the plain null output.
    rc, payload, _ = run_claim(case)
    assert (rc, payload) == (0, None), (rc, payload)

# A hand-edited retry_later row without retry_after counts as due.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory, prs=(12,))
    rows = q.load_queue(case["queue"])
    rows[0].update(status="retry_later", retry_later_count="1")
    q.write_queue(case["queue"], rows)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_FIT})):
        rc, payload, _ = run_claim(case, *RETRY)
    assert rc == 0 and int(payload["claim"]["pr_number"]) == 12, payload


# Retry lane: an item still refused gets a 3-day backoff, then is blocked on
# its third failed claim, with evidence of why.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory, prs=(12,))
    fetch = jd_by_pr({12: JD_FIT})
    with mock.patch.object(tailor, "fetch_jd", side_effect=fetch), \
            mock.patch("eligibility.evaluate", return_value=UNKNOWN):
        run_claim(case, *DEFER)
        make_due(case, 12)
        rc, payload, _ = run_claim(case, *RETRY)
    assert rc == 0 and payload["claim"] is None, payload
    assert payload["deferred"][0]["failed_claims"] == 2
    row = rows_by_pr(case)[12]
    since = row["retry_later_since"]
    assert row["status"] == "retry_later" and row["retry_later_count"] == 2
    assert_backoff(row, 3)
    make_due(case, 12)
    with mock.patch.object(tailor, "fetch_jd", side_effect=fetch), \
            mock.patch("eligibility.evaluate", return_value=UNKNOWN):
        rc, payload, _ = run_claim(case, *RETRY)
    assert rc == 0 and payload["claim"] is None, payload
    assert payload["deferred"][0]["status"] == "blocked"
    assert payload["deferred"][0]["retry_after"] is None
    row = rows_by_pr(case)[12]
    assert row["status"] == "blocked" and row["retry_later_count"] == 3
    assert row["retry_later_since"] == since
    assert "retry_after" not in row and row["blocked_at"]
    evidence = json.loads(row["blocked_evidence"])
    assert evidence["kind"] == "retry_later_exhausted" and evidence["failed_claims"] == 3
    assert "retry-later exhausted after 3 failed claims" in json.dumps(row)
    # Blocked is terminal for both lanes.
    with mock.patch.object(tailor, "fetch_jd") as untouched:
        assert run_claim(case, *RETRY)[1] == {"claim": None, "deferred": []}
        assert run_claim(case, *DEFER)[1] == {"claim": None, "deferred": []}
        untouched.assert_not_called()


# Retry lane: an item that has become claimable is claimed like a main-lane
# item, marked with its lane, and loses its backoff.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_FIT, 13: None})), \
            mock.patch("eligibility.evaluate", return_value=UNKNOWN):
        run_claim(case, *DEFER)
    make_due(case, 12)
    with mock.patch.object(tailor, "fetch_jd", side_effect=jd_by_pr({12: JD_FIT, 13: JD_FIT})):
        rc, payload, _ = run_claim(case, *RETRY)
    assert rc == 0, rc
    assert payload["deferred"] == [] and int(payload["claim"]["pr_number"]) == 12
    rows = rows_by_pr(case)
    assert rows[12]["status"] == "in_progress" and rows[12]["attempt_id"]
    assert rows[12]["claim_lane"] == "retry-later"
    assert "retry_after" not in rows[12]
    assert rows[13]["status"] == "retry_later"  # deferred too, but not yet due


# A retry-lane item due within the slack window is selected; one due later is not.
now = datetime(2026, 12, 18, 23, 5, tzinfo=timezone.utc)
soon = {"pr_number": 1, "status": "retry_later",
        "retry_after": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}
later = {"pr_number": 2, "status": "retry_later",
         "retry_after": (now + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")}
malformed = {"pr_number": 3, "status": "retry_later", "retry_after": "not a time"}
assert q.select_retry_candidate([later, soon], now) is soon
assert q.select_retry_candidate([later], now) is None
assert q.select_retry_candidate([later, malformed], now) is malformed
assert q.select_next_candidate([soon, malformed]) is None


# Argument boundaries.
with tempfile.TemporaryDirectory() as directory:
    case = make_case(directory)
    error = io.StringIO()
    with contextlib.redirect_stderr(error), contextlib.redirect_stdout(io.StringIO()):
        rc = q.main(["claim", "--pr", "12", "--lane", "retry-later", "--queue", case["queue"],
                     "--repo", case["repo"], "--runner-id", "r", "--session-ref", "s"])
    assert rc == 2 and "requires --next" in error.getvalue(), error.getvalue()


assert "retry_later" in q.STATUSES and "retry_later" in q.APPLICATION_GUARD_STATUSES
assert "retry_later" not in q.UNFINISHED

print("test_queue_retry_later: all checks passed")
