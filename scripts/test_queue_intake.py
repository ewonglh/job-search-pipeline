#!/usr/bin/env python3
"""Synthetic replay, pagination and admission checks for merge intake."""
import contextlib
import io
import json
import os
import subprocess
import tempfile
from datetime import date
from unittest import mock

from test_isolation import isolate

isolate()

import application_identity as identity
import queue as q
import intake_reporting
import tailor


LINK = "https://fixture.invalid/jobs/52"
FILES = [{"path": "variants/fixture-co/resume.tex"}]
JD = "Current internship description. " * 20
GIT = ["git", "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
       "-c", "commit.gpgsign=false"]


def git(repo, *args):
    done = subprocess.run(GIT + ["-C", repo, *args], capture_output=True, text=True)
    assert done.returncode == 0, (args, done.stderr)
    return done.stdout.strip()


def other_lane(case):
    other = os.path.join(os.path.dirname(case["repo"]), "other-lane")
    if not os.path.isdir(other):
        subprocess.run(GIT + ["clone", "-q", "--branch", "main",
                              git(case["repo"], "remote", "get-url", "origin"), other],
                       check=True, capture_output=True)
    git(other, "pull", "-q", "--ff-only", "origin", "main")
    return other


def publish_postings(case, rows):
    lane = other_lane(case)
    with open(os.path.join(lane, "data", "postings.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh)
    git(lane, "add", "data/postings.json")
    git(lane, "commit", "-q", "-m", "postings")
    git(lane, "push", "-q", "origin", "main")
    git(case["repo"], "fetch", "-q", "origin",
        "+refs/heads/main:refs/remotes/origin/main")


def make_case(root, *, added=None, skipped="[]\n", gates="[]\n", tracker="[]\n"):
    repo = os.path.join(root, "repo")
    os.makedirs(os.path.join(repo, "data"), exist_ok=True)
    origin = os.path.join(root, "origin.git")
    subprocess.run(GIT + ["init", "--bare", "-q", "-b", "main", origin], check=True)
    subprocess.run(GIT + ["init", "-q", "-b", "main", repo], check=True)
    git(repo, "remote", "add", "origin", origin)
    posting = {"company": "Fixture Co", "role": "Software Engineer Intern",
               "title": "Software Engineer Intern", "source": "Fixture",
               "link": LINK, "added": added or date.today().isoformat()}
    with open(os.path.join(repo, "data", "postings.json"), "w", encoding="utf-8") as fh:
        json.dump([posting], fh)
    with open(os.path.join(repo, "applications.yaml"), "w", encoding="utf-8") as fh:
        fh.write(tracker)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "fixture")
    git(repo, "push", "-q", "origin", "main")
    skipped_path = os.path.join(root, "skipped.yaml")
    gates_path = os.path.join(root, "gates.yaml")
    with open(skipped_path, "w", encoding="utf-8") as fh:
        fh.write(skipped)
    with open(gates_path, "w", encoding="utf-8") as fh:
        fh.write(gates)
    queue_path = os.path.join(root, "queue.yaml")
    with open(queue_path, "w", encoding="utf-8") as fh:
        fh.write(q.dump_queue([]))
    return {"repo": repo, "queue": queue_path,
            "skipped": skipped_path, "gates": gates_path, "posting": posting}


def pr(number=52, *, link=LINK, branch="app/fixture-co", merged_at="2026-11-22T10:00:00Z",
       merged_by="demo-user"):
    return {"number": number,
            "title": "app(fixture-co): tailored resume — Software Engineer Intern",
            "headRefName": branch, "headRefOid": "head-%s" % number,
            "mergedAt": merged_at, "mergeCommit": {"oid": "merge-%s" % number},
            "mergedBy": {"login": merged_by},
            "url": "https://github.com/demo-user/resume/pull/%s" % number,
            "body": "Posting: " + link}


def run_live(case, prs, *, files=FILES, jd_text=JD, fetch_error=None,
             fetch_side_effect=None, tracker="[]\n"):
    def observed(_log, on_page=None):
        if on_page:
            on_page(prs)
        return prs

    output = io.StringIO()
    fetch_patch = (mock.patch.object(tailor, "fetch_jd", side_effect=fetch_side_effect)
                   if fetch_side_effect else
                   mock.patch.object(tailor, "fetch_jd", side_effect=fetch_error)
                   if fetch_error else
                   mock.patch.object(tailor, "fetch_jd", return_value={"jd_text": jd_text}))
    revision = q.refresh_main_tracker(case["repo"])
    assert revision.text == tracker
    with mock.patch.object(q, "gh_merged_prs", side_effect=observed), \
            mock.patch.object(q, "gh_pr_files", return_value=files), \
            mock.patch.object(q, "refresh_main_tracker", return_value=revision), \
            mock.patch.object(q, "GH_REPO", "demo-user/resume"), \
            mock.patch.object(tailor, "SKIPPED_FILE", case["skipped"]), \
            mock.patch.object(tailor, "GATE_FILE", case["gates"]), \
            fetch_patch, \
            contextlib.redirect_stdout(output):
        result = q.main(["enqueue", "--queue", case["queue"],
                         "--repo", case["repo"]])
    return result, output.getvalue()


def graphql_page(nodes, *, more, cursor=None):
    return {"data": {"repository": {"pullRequests": {
        "nodes": nodes,
        "pageInfo": {"hasNextPage": more, "endCursor": cursor}}}}}


# The history hook preserves the existing stdout summary and keeps persistence
# failures out of operator diagnostics.
report = q._new_enqueue_report()
report["reasons"]["no_eligible_prs"] = 1
lines = []
output = io.StringIO()
with mock.patch.object(intake_reporting, "record_run",
                       side_effect=RuntimeError("PRIVATE-CANARY")), \
        contextlib.redirect_stdout(output):
    q._emit_intake_report(report, lines.append)
assert lines == ["queue: intake reporting failed"], lines
assert "PRIVATE-CANARY" not in output.getvalue()
assert json.loads(output.getvalue())["intake_run"]["reasons"] == {"no_eligible_prs": 1}


# A merge on a later GraphQL page is checkpointed and admitted.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    earlier = [pr(number, merged_by="someone-else") for number in range(1, 1001)]
    pages = [graphql_page(earlier[offset:offset + 100], more=True,
                          cursor="cursor-%s" % (offset // 100 + 1))
             for offset in range(0, 1000, 100)]
    pages.append(graphql_page([pr(1001)], more=False, cursor="cursor-11"))
    completed = [subprocess.CompletedProcess([], 0, json.dumps(page), "")
                 for page in pages]
    with mock.patch.object(q, "_run", side_effect=completed), \
            mock.patch.object(q, "gh_pr_files", return_value=FILES), \
            mock.patch.object(q, "GH_REPO", "demo-user/resume"), \
            mock.patch.object(tailor, "SKIPPED_FILE", case["skipped"]), \
            mock.patch.object(tailor, "GATE_FILE", case["gates"]), \
            mock.patch.object(tailor, "fetch_jd", return_value={"jd_text": JD}), \
            contextlib.redirect_stdout(io.StringIO()):
        assert q.main(["enqueue", "--queue", case["queue"],
                       "--repo", case["repo"]]) == 0
    assert [row["pr_number"] for row in q.load_queue(case["queue"])] == [1001]
    saved = q.load_merge_intake(case["queue"])["records"]["1001"]
    assert saved["state"] == "admitted" and saved["head"] == {
        "branch": "app/fixture-co", "sha": "head-1001"}


# File lookup failure stays pending and retries successfully on the next run.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    with mock.patch.object(intake_reporting, "record_run") as record_run:
        code, _ = run_live(case, [pr()], files=None)
    assert code == 1 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "pending"
    assert saved["reason_code"] == "metadata_unavailable"
    summary = record_run.call_args.args[1]
    assert summary["counts"]["pending_metadata"] == 1, summary
    assert summary["reasons"]["metadata_unavailable"] == 1, summary
    assert intake_reporting.sanitize_summary(summary)["counts"]["pending_metadata"] == 1
    code, _ = run_live(case, [pr()], files=FILES)
    assert code == 0 and len(q.load_queue(case["queue"])) == 1


# A crash after queue durability but before outcome completion is handed off by replay.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    complete = q._set_intake_outcome
    def interrupt_after_insert(queue_path, number, state_name, reason_code, reason, **fields):
        if state_name == "admitted" and reason_code == "unknown":
            raise KeyboardInterrupt("synthetic crash after queue insertion")
        return complete(queue_path, number, state_name, reason_code, reason, **fields)
    with mock.patch.object(q, "_set_intake_outcome", side_effect=interrupt_after_insert):
        try:
            run_live(case, [pr()])
        except KeyboardInterrupt:
            pass
        else:
            raise AssertionError("injected restart boundary was not reached")
    assert [row["pr_number"] for row in q.load_queue(case["queue"])] == [52]
    assert q.load_merge_intake(case["queue"])["records"]["52"]["state"] == "pending"
    with mock.patch.object(q, "gh_merged_prs", side_effect=lambda _log, on_page=None: (
            on_page([pr()]) or [pr()])), \
            mock.patch.object(q, "gh_pr_files", side_effect=AssertionError("should reuse queue")), \
            mock.patch.object(q, "GH_REPO", "demo-user/resume"), \
            contextlib.redirect_stdout(io.StringIO()):
        assert q.main(["enqueue", "--queue", case["queue"],
                       "--repo", case["repo"]]) == 0
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted" and saved["reason_code"] == "already_queued"


# Old postings are excluded before a network JD check.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root, added="2026-01-01")
    with mock.patch("posting_admission.int_setting", return_value=7):
        code, _ = run_live(case, [pr()],
                           fetch_error=AssertionError("age check should run first"))
    assert code == 0 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "excluded" and "older than" in saved["reason"]


# Transient JD fetch misses are retried before deferring the merge intake.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    responses = [None, {"jd_text": "   "}, {"jd_text": JD}]
    calls = []

    def transient_then_valid(_posting):
        calls.append(1)
        return responses.pop(0)

    code, _ = run_live(case, [pr()], fetch_side_effect=transient_then_valid)
    assert code == 0 and len(q.load_queue(case["queue"])) == 1
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted"
    assert len(calls) == 3 and responses == []

# A transient JD fetch exception is retried before deferring the merge intake.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    calls = []

    def raise_then_valid(_posting):
        calls.append(1)
        if len(calls) == 1:
            raise OSError("synthetic transient fetch failure")
        return {"jd_text": JD}

    code, _ = run_live(case, [pr()], fetch_side_effect=raise_then_valid)
    assert code == 0 and len(q.load_queue(case["queue"])) == 1
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted"
    assert len(calls) == 2

# Exhausted empty JD fetch attempts stay pending with the existing reason.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    calls = []

    def always_missing(_posting):
        calls.append(1)
        return {} if len(calls) % 2 else {"jd_text": ""}

    code, _ = run_live(case, [pr()], fetch_side_effect=always_missing)
    assert code == 1 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "pending"
    assert saved["reason_code"] == "source_unavailable"
    assert saved["reason"] == "current job description is unavailable"
    assert len(calls) == q.JD_FETCH_ATTEMPTS == 3

# Exhausted JD fetch exceptions stay pending with the existing reason.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    calls = []

    def always_raises(_posting):
        calls.append(1)
        raise RuntimeError("synthetic transient fetch failure")

    code, _ = run_live(case, [pr()], fetch_side_effect=always_raises)
    assert code == 1 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "pending"
    assert saved["reason_code"] == "source_unavailable"
    assert saved["reason"] == (
        "current job description fetch failed: synthetic transient fetch failure")
    assert len(calls) == 3

# A stale worktree cannot override the posting from fetched main.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    postings_path = os.path.join(case["repo"], "data", "postings.json")
    def stale_worktree_during_fetch(_posting):
        stale = dict(case["posting"], added="2026-01-01")
        with open(postings_path, "w", encoding="utf-8") as fh:
            json.dump([stale], fh)
        return {"jd_text": JD}
    with mock.patch.object(q, "_run_date", return_value=date(2026, 11, 23)), \
            mock.patch("posting_admission.int_setting", return_value=7):
        code, _ = run_live(case, [pr()], fetch_side_effect=stale_worktree_during_fetch)
    assert code == 0 and len(q.load_queue(case["queue"])) == 1
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted"


# A posting commit racing the JD fetch is rejected by the locked digest check.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    def posting_changes_during_fetch(_posting):
        publish_postings(case, [dict(case["posting"], source="Refreshed source")])
        return {"jd_text": JD}
    code, _ = run_live(case, [pr()], fetch_side_effect=posting_changes_during_fetch)
    assert code == 1 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "pending"
    assert "posting changed on origin/main" in saved["reason"]


# An authoritative empty changed-file list is a completed non-tailoring exclusion.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    code, _ = run_live(case, [pr()], files=[])
    assert code == 0 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "excluded"
    assert saved["reason_code"] == "not_tailoring_pr"


# Owner skip and explicit closure both block insertion without creating a claim.
with tempfile.TemporaryDirectory() as root:
    skipped = "- link: " + LINK + "\n"
    case = make_case(root, skipped=skipped)
    code, _ = run_live(case, [pr()], jd_text=JD)
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert code == 0 and saved["state"] == "excluded"
    assert "skip list" in saved["reason"]

with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    code, _ = run_live(case, [pr()], jd_text=JD + " This role is no longer accepting applications.")
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert code == 0 and saved["state"] == "excluded"
    assert "explicitly closed" in saved["reason"]


# A pending merge whose matched posting has verified requisition metadata is
# admitted with the posting's identity instead of a link-only identity.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    verified = dict(case["posting"],
                    requisition_id="greenhouse:fixture-co:5044270101",
                    requisition_evidence="Greenhouse job ID")
    publish_postings(case, [verified])
    code, _ = run_live(case, [pr()], files=None)
    assert code == 1 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "pending" and saved["reason_code"] == "metadata_unavailable"
    code, _ = run_live(case, [pr()], files=FILES)
    assert code == 0
    queued = q.load_queue(case["queue"])
    assert len(queued) == 1
    assert queued[0]["requisition_id"] == verified["requisition_id"]
    assert queued[0]["requisition_evidence"] == verified["requisition_evidence"]
    expected_id = identity.application_id(verified)
    assert expected_id.startswith("requisition:")
    assert identity.application_id(queued[0]) == expected_id
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted"
    assert saved["identity"]["application_id"] == expected_id


# A candidate carrying a conflicting requisition stays excluded for review.
with tempfile.TemporaryDirectory() as root:
    tracker = (
        "- company: Fixture Co\n"
        "  role: Software Engineer Intern\n"
        "  link: " + LINK + "\n"
        "  pr: https://github.com/demo-user/resume/pull/52\n"
        "  requisition_id: 'greenhouse:other-co:9999999999'\n"
        "  requisition_evidence: Greenhouse job ID\n"
    )
    case = make_case(root, tracker=tracker)
    code, _ = run_live(case, [pr()], tracker=tracker)
    assert code == 0 and q.load_queue(case["queue"]) == []
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "excluded"
    assert saved["reason_code"] == "identity_review"
    assert "ambiguous posting identity" in saved["reason"]


# A link-only posting without requisition keeps its link identity through replay.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root)
    code, _ = run_live(case, [pr()], files=None)
    assert code == 1 and q.load_queue(case["queue"]) == []
    code, _ = run_live(case, [pr()], files=FILES)
    assert code == 0
    queued = q.load_queue(case["queue"])
    assert len(queued) == 1
    assert "requisition_id" not in queued[0]
    assert identity.application_id(queued[0]) == \
        "link:" + identity.normalize_posting_url(LINK)
    saved = q.load_merge_intake(case["queue"])["records"]["52"]
    assert saved["state"] == "admitted"


# Fixture preview is explicitly structural, and writes neither store nor sidecar.
with tempfile.TemporaryDirectory() as root:
    case = make_case(root, added="2026-01-01")
    prs_path = os.path.join(root, "prs.json")
    tracker_path = os.path.join(root, "tracker.yaml")
    fixture = dict(pr(merged_by="untrusted-fixture", merged_at="2020-01-01T00:00:00Z"),
                   files=FILES)
    with open(prs_path, "w", encoding="utf-8") as fh:
        json.dump([fixture], fh)
    with open(tracker_path, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
    before = open(case["queue"], "rb").read()
    output = io.StringIO()
    with mock.patch.object(q, "gh_merged_prs", side_effect=AssertionError("dry-run must stay offline")), \
            contextlib.redirect_stdout(output):
        assert q.main(["enqueue", "--queue", case["queue"], "--repo", case["repo"],
                       "--prs", prs_path, "--tracker", tracker_path, "--dry-run", "--json"]) == 0
    preview = json.loads(output.getvalue())
    summary = preview["summary"]
    assert summary["mode"] == "structural_preview"
    assert summary["preview"]["proposed_candidates"] == 1
    assert summary["preview"]["admitted"] == 0
    assert summary["preview"]["owner_merged"] == 0
    assert "merge_owner" in summary["preview"]["not_verified"]
    assert "posting_age" in summary["preview"]["not_verified"]
    assert "owner_skip_or_cap" in summary["preview"]["not_verified"]
    assert summary["counts"]["added"] == summary["counts"]["accepted"] == 0
    assert summary["counts"]["owner_merged"] == 0
    assert preview["added"] == [] and len(preview["proposed_candidates"]) == 1
    assert "queued:" not in output.getvalue()
    assert open(case["queue"], "rb").read() == before
    assert not os.path.exists(case["queue"] + ".lock")
    assert not os.path.exists(q.merge_intake_path(case["queue"]))

print("test_queue_intake: pagination, pending replay, admission and offline dry-run passed")
