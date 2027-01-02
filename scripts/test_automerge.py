#!/usr/bin/env python3
"""Synthetic readiness and fail-closed checks for automerge.py."""
import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_isolation import isolate

isolate()

import automerge as am
import queue as queue_module
import tailor as tailor_module
import review_contract as contract

HEAD = "1" * 40
LINK = "https://example.invalid/jobs/synthetic-role"


def work_item(link=LINK):
    return {
        "company": "Synthetic Co",
        "role": "Software Intern",
        "link": link,
        "jd_text": "Synthetic job description for a software internship.",
        "profile": {"name": "Synthetic Candidate"},
        "master": "master/resume.tex",
    }


def review(head=HEAD, item=None, master_commit="2" * 40, master_blob="3" * 40,
           artifacts=None):
    item = item or work_item()
    artifacts = artifacts or {
        "variants/synthetic-role/resume.tex": "4" * 64,
        "variants/synthetic-role/resume.pdf": "5" * 64,
    }
    provenance = {
        "schema": contract.SCHEMA,
        "review_head_sha": head,
        "master_commit": master_commit,
        "master_resume_blob": master_blob,
        "master_resume_path": "master/resume.tex",
        **contract.posting_evidence(item, item["jd_text"]),
        "profile_sha256": contract.canonical_sha256(item["profile"]),
        "artifacts": dict(artifacts),
    }
    audit = {
        "truthfulness": "pass",
        "eligibility": "eligible",
        "layout_checked": True,
        "onepage_checked": True,
        "no_tracker_edit": True,
        "findings": [],
        "summary": "Synthetic review evidence is complete.",
        "posting_url": item["link"],
        "current_jd_sha256": provenance["current_jd_sha256"],
        "profile_sha256": provenance["profile_sha256"],
        "master_commit": master_commit,
        "master_resume_blob": master_blob,
        "artifact_sha256": dict(provenance["artifacts"]),
        "checked_at": "2026-11-15T00:00:00Z",
        "provenance_sha256": contract.canonical_sha256(provenance),
    }
    return {"verdict": "approve", "review_head_sha": head,
            "reviewer_version": "synthetic-reviewer/1",
            "provenance": provenance, "audit": audit}


def pr(number=11, head=HEAD, link=LINK, branch="app/synthetic-role"):
    return {"number": number, "title": "app(synthetic-co): Software Intern",
            "headRefName": branch, "headRefOid": head,
            "body": "Posting: " + link, "createdAt": "2026-11-15T00:00:00Z"}


def test_main_reports_ready_without_merge():
    item = work_item()
    with tempfile.TemporaryDirectory() as work_dir:
        with open(os.path.join(work_dir, "synthetic-role.json"), "w", encoding="utf-8") as fh:
            json.dump(item, fh)
        calls, output = [], io.StringIO()
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "load_reviewed", return_value={"11": review(item=item)}), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=[pr()]), \
                mock.patch.object(am, "preflight_candidate", return_value=(True, "clear")), \
                mock.patch.object(am, "run", side_effect=lambda cmd, timeout=60: calls.append(cmd)), \
                contextlib.redirect_stdout(output):
            result = am.main([])
        assert result == 0
        assert "ready-for-owner-merge #11" in output.getvalue(), output.getvalue()
        assert not any("merge" in [str(part).lower() for part in call] for call in calls), calls
        assert calls == [], calls
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["ready"] == [11], state
        assert state["blocked"] == [], state


def test_invalid_freshness_config_blocks_even_without_candidates():
    error = io.StringIO()
    with mock.patch.dict(os.environ, {"JOBSEARCH_MAX_AGE_DAYS": "invalid"}), \
            mock.patch.object(am, "load_reviewed") as load_reviewed, \
            mock.patch.object(am, "load_skips") as load_skips, \
            mock.patch.object(am, "load_merged_pr_index") as load_merged, \
            mock.patch.object(am, "open_app_prs") as open_prs, \
            contextlib.redirect_stderr(error):
        result = am.main([])
    assert result == 2
    assert "JOBSEARCH_MAX_AGE_DAYS must be an integer" in error.getvalue()
    assert not any(call.called for call in (load_reviewed, load_skips,
                                             load_merged, open_prs))


def test_same_head_requisition_change_requires_revalidation():
    item = dict(work_item(), requisition_id="REQ-41",
                requisition_evidence="synthetic employer requisition record")
    changed = dict(item, requisition_id="REQ-42")
    entry = review(item=item)
    allowed, reason = am.preflight_candidate(pr(), entry, changed)
    assert not allowed and "requisition evidence" in reason, reason

    changed_body = pr()
    changed_body["body"] = "Posting: https://example.invalid/jobs/other-role"
    allowed, reason = am.preflight_candidate(changed_body, review(), work_item())
    assert not allowed and "PR body" in reason, reason


def test_denials():
    base_item = work_item()
    base_pr = pr()
    valid_review = review(item=base_item)
    cases = []

    stale = copy.deepcopy(valid_review)
    stale["review_head_sha"] = "8" * 40
    stale["provenance"]["review_head_sha"] = "8" * 40
    cases.append(("stale head", [base_pr], {"11": stale}, set(), set(),
                  {}, {11: base_item}, "stale PR head"))

    malformed = copy.deepcopy(valid_review)
    malformed["audit"]["artifact_sha256"] = {}
    cases.append(("malformed review", [base_pr], {"11": malformed}, set(), set(),
                  {}, {11: base_item}, "incomplete or malformed"))

    second_item = work_item()
    second_pr = pr(number=12, branch="app/synthetic-role-twin")
    second_review = review(item=second_item)
    cases.append(("duplicate posting", [base_pr, second_pr],
                  {"11": valid_review, "12": second_review}, set(), set(),
                  {}, {11: base_item, 12: second_item}, "same posting identity"))

    cases.append(("owner skip", [base_pr], {"11": valid_review}, set(), {LINK},
                  {}, {11: base_item}, "owner skip"))

    cases.append(("active cap", [base_pr], {"11": valid_review}, set(), set(),
                  {}, {11: base_item}, "application cap", (False, "employer application cap is active")))

    for case in cases:
        name, prs, reviews, skip_prs, skip_links, merged, items, expected = case[:8]
        denied_by_preflight = case[8] if len(case) > 8 else None
        preflight = (lambda *_args, result=denied_by_preflight: result) if denied_by_preflight else (lambda *_args: (True, "clear"))
        results = am.evaluate_readiness(prs, reviews, skip_prs, skip_links,
                                        merged, preflight=preflight,
                                        work_items=items)
        assert all(not row["ready"] for row in results), (name, results)
        assert any(expected in row["reason"] for row in results), (name, results)


def test_duplicate_verified_requisition_across_routes():
    item_one = dict(work_item(), requisition_id="REQ-41",
                    requisition_evidence="synthetic ATS record")
    item_two = dict(item_one, link="https://example.invalid/jobs/alternate-route")
    prs = [pr(number=11, link=item_one["link"]),
           pr(number=12, link=item_two["link"])]
    reviews = {"11": review(item=item_one), "12": review(item=item_two)}
    calls = []
    results = am.evaluate_readiness(
        prs, reviews, set(), set(), {},
        preflight=lambda *args: (calls.append(args) or (True, "clear")),
        work_items={11: item_one, 12: item_two})
    assert all(not row["ready"] for row in results), results
    assert all("same posting identity" in row["reason"] for row in results), results
    assert calls == [], calls

    conflicting = dict(item_one, requisition_id="REQ-99")
    results = am.evaluate_readiness(
        [pr(number=11, link=item_one["link"]),
         pr(number=13, link=item_one["link"])],
        {"11": review(item=item_one), "13": review(item=conflicting)},
        set(), set(), {}, preflight=lambda *_args: (True, "clear"),
        work_items={11: item_one, 13: conflicting})
    assert all(not row["ready"] for row in results), results
    assert all("same posting identity" in row["reason"] for row in results), results


def test_strict_skip_input():
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "skipped.yaml")
        with mock.patch.object(am, "SKIPPED_YAML", path):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("- link: " + LINK + "\n  pr_number: 11\n")
            assert am.load_skips() == ({11}, {LINK})
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("- pr_number: broken\n  link: " + LINK + "\n")
            try:
                am.load_skips()
                raise AssertionError("malformed skip input was accepted")
            except ValueError:
                pass
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("- pr_number: 99\n  link: https://\n")
            try:
                am.load_skips()
                raise AssertionError("malformed URL with a valid PR was accepted")
            except ValueError:
                pass
            os.remove(path)
            try:
                am.load_skips()
                raise AssertionError("missing skip input was accepted")
            except FileNotFoundError:
                pass


def test_duplicate_review_json_is_rejected():
    cases = [
        '{"reviewed":{"11":{"verdict":"reject"},"11":{"verdict":"approve"}}}',
        '{"reviewed":{"11":{"verdict":"reject","verdict":"approve"}}}',
    ]
    with tempfile.TemporaryDirectory() as root:
        path = os.path.join(root, "reviews.json")
        with mock.patch.object(am, "REVIEW_STATE", path):
            for raw in cases:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(raw)
                try:
                    am.load_reviewed()
                    raise AssertionError("duplicate JSON keys were accepted")
                except ValueError as exc:
                    assert "duplicate" in str(exc), exc


def _preflight_fixture(root):
    repo = os.path.join(root, "repo")
    os.makedirs(os.path.join(repo, "master"))
    os.makedirs(os.path.join(repo, "data"))
    os.makedirs(os.path.join(repo, "variants", "synthetic-role"))
    origin = os.path.join(root, "origin.git")
    subprocess.run(["git", "init", "--bare", "-q", "-b", "main", origin], check=True)
    with open(os.path.join(repo, "master", "resume.tex"), "w", encoding="utf-8") as fh:
        fh.write("Synthetic resume source.\n")
    with open(os.path.join(repo, "data", "profile.yaml"), "w", encoding="utf-8") as fh:
        fh.write("name: Synthetic Candidate\n")
    requisition = {"requisition_id": "REQ-41",
                   "requisition_evidence": "synthetic ATS record"}
    with open(os.path.join(repo, "data", "postings.json"), "w", encoding="utf-8") as fh:
        json.dump([dict({"company": "Synthetic Co", "role": "Software Intern",
                         "link": LINK}, **requisition)], fh)
    with open(os.path.join(repo, "applications.yaml"), "w", encoding="utf-8") as fh:
        fh.write("[]\n")
    with open(os.path.join(repo, "variants", "synthetic-role", "resume.tex"), "w", encoding="utf-8") as fh:
        fh.write("Synthetic tailored resume.\n")
    with open(os.path.join(repo, "variants", "synthetic-role", "resume.pdf"), "wb") as fh:
        fh.write(b"synthetic pdf bytes")
    subprocess.run(["git", "-C", repo, "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", repo, "add", "master/resume.tex", "data/profile.yaml",
                    "data/postings.json",
                    "applications.yaml"], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.name=Synthetic", "-c",
                    "user.email=synthetic@example.invalid", "commit", "-qm", "base fixture"], check=True)
    subprocess.run(["git", "-C", repo, "remote", "add", "origin", origin], check=True)
    subprocess.run(["git", "-C", repo, "push", "origin", "HEAD:main"],
                   check=True, capture_output=True)
    commit = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    blob = subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "HEAD:master/resume.tex"], text=True).strip()
    artifact_paths = ["variants/synthetic-role/resume.tex",
                      "variants/synthetic-role/resume.pdf"]
    subprocess.run(["git", "-C", repo, "add", "variants/synthetic-role"], check=True)
    subprocess.run(["git", "-C", repo, "-c", "user.name=Synthetic", "-c",
                    "user.email=synthetic@example.invalid", "commit", "-qm", "PR fixture"], check=True)
    head = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    artifacts = {path: contract.sha256_bytes(
        subprocess.check_output(["git", "-C", repo, "show", "HEAD:" + path]))
                 for path in artifact_paths}
    subprocess.run(["git", "-C", repo, "push", "origin", "HEAD:refs/pull/11/head"],
                   check=True, capture_output=True)
    queue_file = os.path.join(root, "queue.yaml")
    gates_file = os.path.join(root, "gates.yaml")
    with open(queue_file, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
    with open(gates_file, "w", encoding="utf-8") as fh:
        fh.write("[]\n")
    item = dict(work_item(), **requisition)
    entry = review(item=item, master_commit=commit, master_blob=blob,
                   head=head, artifacts=artifacts)
    return {"repo": repo, "origin": origin, "commit": commit, "head": head,
            "queue_file": queue_file, "gates_file": gates_file,
            "item": item, "entry": entry}


def test_provenance_preflight_and_cap():
    with tempfile.TemporaryDirectory() as root:
        fixture = _preflight_fixture(root)
        repo, origin, commit = fixture["repo"], fixture["origin"], fixture["commit"]
        head, queue_file, gates_file = (fixture["head"], fixture["queue_file"],
                                        fixture["gates_file"])
        item, entry = fixture["item"], fixture["entry"]
        with mock.patch.object(tailor_module, "fetch_jd", return_value=item):
            allowed, reason = am.preflight_candidate(
                pr(head=head), entry, item, queue_module=queue_module,
                tailor_module=tailor_module, queue_file=queue_file,
                gates_file=gates_file, repo_dir=repo)
            assert allowed, reason

        with open(gates_file, "w", encoding="utf-8") as fh:
            fh.write("- company_aliases: [Synthetic Co]\n  gate_until: 2099-01-01\n")
        allowed, reason = am.preflight_candidate(
            pr(head=head), entry, item, queue_module=queue_module,
            tailor_module=tailor_module, queue_file=queue_file,
            gates_file=gates_file, repo_dir=repo)
        assert not allowed and "cap" in reason, reason

        # Another lane records the tracker through its own clone of the origin.
        # The preflight's clone has never fetched it, so a pass here would mean
        # the tracker was read from a stale ref or the working tree.
        lane = os.path.join(root, "lane")
        subprocess.run(["git", "clone", "-q", "--branch", "main", origin, lane], check=True,
                       capture_output=True)
        published = ["[]\n"]

        def publish(text):
            if published[-1] == text:
                return
            with open(os.path.join(lane, "applications.yaml"), "w", encoding="utf-8") as fh:
                fh.write(text)
            subprocess.run(["git", "-C", lane, "add", "applications.yaml"], check=True)
            subprocess.run(["git", "-C", lane, "-c", "user.name=Synthetic", "-c",
                            "user.email=synthetic@example.invalid", "commit", "-qm",
                            "tracker %d" % len(published)], check=True)
            subprocess.run(["git", "-C", lane, "push", "-q", "origin", "HEAD:main"],
                           check=True, capture_output=True)
            published.append(text)

        redirected = dict(item, link="https://example.invalid/jobs/different",
                          requisition_id="REQ-42")
        altered = copy.deepcopy(entry)
        altered["audit"]["posting_url"] = redirected["link"]
        allowed, reason = am.preflight_candidate(
            pr(head=head, link=redirected["link"]), altered, redirected,
            queue_module=queue_module, tailor_module=tailor_module, repo_dir=repo)
        assert not allowed and "requisition evidence" in reason, reason

        alias_link = "https://example.invalid/jobs/alternate-route"
        identity_fields = ("  requisition_id: REQ-41\n"
                           "  requisition_evidence: synthetic ATS record\n")
        tracker_row = ("- company: Synthetic Co\n  role: Software Intern\n"
                       "  link: " + alias_link + "\n" + identity_fields +
                       "  status: Applied\n  notes: |-\n"
                       "    Confirmed: synthetic receipt\n"
                       "    Preserve this second line.\n")
        active_queue = ("- company: Synthetic Co\n  role: Software Intern\n"
                        "  link: " + alias_link + "\n" + identity_fields +
                        "  status: queued\n  pr_number: 12\n")
        # One shared Git fixture exercises the verification seams. Each case
        # changes one input while the review remains internally consistent.
        cases = [
            ("artifact", {}, {}, True, "[]\n", "[]\n", "[]\n", "artifact hash mismatch"),
            ("master", {}, {("rev-parse", "master/resume.tex"): "0" * 40},
             False, "[]\n", "[]\n", "[]\n", "master"),
            ("profile", {}, {("show", "data/profile.yaml"): "name: Changed Candidate"},
             False, "[]\n", "[]\n", "[]\n", "profile"),
            ("JD", {"jd_text": "A revised job description."}, {}, False,
             "[]\n", "[]\n", "[]\n", "job description"),
            ("aged posting", {}, {("show", commit + ":" + tailor_module.POSTINGS_PATH):
                                  json.dumps([dict(item, added="2000-01-01")])}, False,
             "[]\n", "[]\n", "[]\n", "older than"),
            ("changed live JD", {}, {}, False, "[]\n", "[]\n", "[]\n", "reviewed evidence"),
            ("malformed queue", {}, {}, False, "not a list\n", "[]\n", "[]\n", "queue"),
            ("active queue", {}, {}, False, active_queue, "[]\n", "[]\n", "active queue"),
            ("malformed tracker", {}, {}, False, "[]\n", "[]\n", "not a list\n", "tracker"),
            ("submitted tracker", {}, {}, False, "[]\n", "[]\n", tracker_row, "already submitted"),
            ("missing cap", {}, {}, False, "[]\n", None, "[]\n", "unavailable"),
            ("malformed cap", {}, {}, False, "[]\n", "- unknown: value\n", "[]\n", "unknown field"),
            ("missing queue", {}, {}, False, None, "[]\n", "[]\n", "queue.py init --queue"),
            ("unreadable queue", {}, {}, False, "dir", "[]\n", "[]\n", "malformed or unreadable"),
        ]
        git_output = am._git_output
        blob_digest = am._git_blob_sha256
        posting_read_revisions = []
        for name, updates, git_overrides, bad_artifact, qtext, gtext, tracker, expected in cases:
            if os.path.isdir(queue_file):
                os.rmdir(queue_file)
            elif os.path.exists(queue_file):
                os.remove(queue_file)
            if qtext == "dir":
                os.mkdir(queue_file)
            elif qtext is not None:
                with open(queue_file, "w", encoding="utf-8") as fh:
                    fh.write(qtext)
            if gtext is None:
                if os.path.exists(gates_file):
                    os.remove(gates_file)
            else:
                with open(gates_file, "w", encoding="utf-8") as fh:
                    fh.write(gtext)
            publish(tracker)
            current_item = dict(item, **updates)

            def observed_git(path, *args, git_overrides=git_overrides):
                # Match on command and path so overrides apply to whichever
                # commit the preflight pinned its main reads to.
                key = (args[0], args[1].split(":", 1)[-1]) if len(args) > 1 else None
                exact_key = (args[0], args[1]) if len(args) > 1 else None
                if (args and args[0] == "show" and len(args) > 1
                        and args[1].split(":", 1)[-1] == tailor_module.POSTINGS_PATH):
                    revision = args[1].split(":", 1)[0]
                    assert len(revision) == 40 and all(ch in "0123456789abcdef"
                                                       for ch in revision), args
                    posting_read_revisions.append(revision)
                if exact_key in git_overrides:
                    return git_overrides[exact_key]
                if key in git_overrides:
                    return git_overrides[key]
                return git_output(path, *args)

            def observed_digest(path, revision, artifact):
                if bad_artifact and artifact.endswith(".pdf"):
                    return "0" * 64
                return blob_digest(path, revision, artifact)

            with mock.patch.object(am, "_git_output", side_effect=observed_git), \
                    mock.patch.object(am, "_git_blob_sha256", side_effect=observed_digest), \
                    mock.patch.object(tailor_module, "fetch_jd",
                                      return_value={"jd_text": "Revised live description."}):
                allowed, reason = am.preflight_candidate(
                    pr(head=head), entry, current_item, queue_module=queue_module,
                    tailor_module=tailor_module, queue_file=queue_file,
                    gates_file=gates_file, repo_dir=repo)
            assert not allowed and expected in reason, (name, allowed, reason)

        assert posting_read_revisions, "current postings were not read"

        # Back to a clean, valid state: readiness passes.
        if os.path.isdir(queue_file):
            os.rmdir(queue_file)
        for path in (queue_file, gates_file):
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("[]\n")
        publish("[]\n")
        args = (pr(head=head), entry, item)
        kwargs = dict(queue_module=queue_module, tailor_module=tailor_module,
                      queue_file=queue_file, gates_file=gates_file, repo_dir=repo)
        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}):
            allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert allowed, reason

        # Terminal (skipped/failed) historical rows may share an identity with
        # a submitted row; only active duplicate identities block readiness.
        terminal_duplicates = (
            "- company: Synthetic Co\n  role: Software Intern\n"
            "  link: " + alias_link + "\n  status: submitted\n  pr_number: 21\n"
            "- company: Synthetic Co\n  role: Software Intern\n"
            "  link: " + alias_link + "\n  status: skipped\n  pr_number: 22\n"
            "- company: Synthetic Co\n  role: Software Intern\n"
            "  link: " + alias_link + "\n  status: failed\n  pr_number: 23\n")
        with open(queue_file, "w", encoding="utf-8") as fh:
            fh.write(terminal_duplicates)
        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}):
            allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert allowed, reason

        active_duplicates = terminal_duplicates.replace(
            "status: skipped", "status: submitted").replace(
            "status: failed", "status: in_progress")
        with open(queue_file, "w", encoding="utf-8") as fh:
            fh.write(active_duplicates)
        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}):
            allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert not allowed and "duplicate application identities" in reason, (allowed, reason)
        with open(queue_file, "w", encoding="utf-8") as fh:
            fh.write("[]\n")

        publish("- company: Other Synthetic Co\n  role: Software Intern\n"
                "  link: https://example.invalid/jobs/other-role\n"
                "  status: Applied\n  notes: |-\n"
                "    Confirmed: unrelated synthetic receipt\n"
                "    Preserve this second line.\n")
        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}):
            allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert allowed, reason
        publish("[]\n")
        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}):
            allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert allowed, reason

        # A failed refresh blocks readiness even though the clone still holds a
        # readable cached tracker, master resume, and profile.
        cached = subprocess.check_output(
            ["git", "-C", repo, "show", "origin/main:applications.yaml"], text=True)
        assert cached.strip() == "[]"
        subprocess.run(["git", "-C", repo, "remote", "set-url", "origin",
                        "file://" + os.path.join(root, "gone-remote.git")], check=True)
        allowed, reason = am.preflight_candidate(*args, **kwargs)
        assert not allowed, reason
        assert "tracker refresh failed" in reason and "cached data was not used" in reason, reason
        refs = subprocess.check_output(
            ["git", "-C", repo, "for-each-ref", "refs/jobsearch"], text=True)
        assert refs == "", refs


def test_jd_fetch_retries_transient_failures():
    with tempfile.TemporaryDirectory() as root:
        fixture = _preflight_fixture(root)
        repo, head = fixture["repo"], fixture["head"]
        queue_file, gates_file = fixture["queue_file"], fixture["gates_file"]
        item, entry = fixture["item"], fixture["entry"]

        def preflight():
            return am.preflight_candidate(
                pr(head=head), entry, item, queue_module=queue_module,
                tailor_module=tailor_module, queue_file=queue_file,
                gates_file=gates_file, repo_dir=repo)

        with mock.patch.object(tailor_module, "fetch_jd",
                               return_value={"jd_text": item["jd_text"]}) as fetch_jd:
            allowed, reason = preflight()
        assert allowed, reason
        assert fetch_jd.call_count == 1, fetch_jd.call_count

        # Transient failures earlier in the retry budget do not block approval.
        for failures in (1, 2):
            responses = [None] * failures + [{"jd_text": item["jd_text"]}]

            def fetch(*_args, responses=responses):
                return responses.pop(0)

            with mock.patch.object(tailor_module, "fetch_jd",
                                   side_effect=fetch) as fetch_jd:
                allowed, reason = preflight()
            assert allowed, (failures, reason)
            assert fetch_jd.call_count == failures + 1, fetch_jd.call_count
            assert responses == [], responses

        # Every attempt failing still blocks with the compatible reason.
        with mock.patch.object(tailor_module, "fetch_jd", return_value=None) as fetch_jd:
            allowed, reason = preflight()
        assert not allowed and reason == "current job description is unavailable", reason
        assert fetch_jd.call_count == am.JD_FETCH_ATTEMPTS == 3, fetch_jd.call_count


def test_merged_pr_index_tolerates_legacy_and_multi_link_bodies():
    def merged(number, branch, body, merged_at="2026-10-01T00:00:00Z"):
        return {"number": number, "headRefName": branch, "body": body,
                "mergedAt": merged_at}

    prs = [
        # Legacy merged PR with no posting link anywhere: skipped, not fatal.
        merged(4, "app/legacy-four", "Pre-convention body with no URL."),
        # Posting link plus a second portal URL mentioned in prose: both indexed.
        merged(436, "app/multi-link",
               "Apply: https://example.invalid/jobs/role-a\n"
               "Portal: https://example.invalid/portal/role-a\n"),
        # Single-link PR still indexed normally.
        merged(500, "app/single-link", "Posting: https://example.invalid/jobs/role-b"),
        # Non-app branches are ignored entirely.
        merged(501, "feat/unrelated", "no identity needed here"),
    ]
    with mock.patch.object(am, "gh_json", return_value=prs):
        index = am.load_merged_pr_index()
    assert index == {
        "https://example.invalid/jobs/role-a": 436,
        "https://example.invalid/portal/role-a": 436,
        "https://example.invalid/jobs/role-b": 500,
    }, index

    # A historical duplicate posting is reported, not fatal: the earlier merged
    # PR keeps the link so the duplicate-family guard still sees it.
    duplicate = prs + [merged(600, "app/conflict",
                              "Posting: https://example.invalid/jobs/role-a",
                              merged_at="2026-09-01T00:00:00Z")]
    noise = io.StringIO()
    with mock.patch.object(am, "gh_json", return_value=duplicate), \
            contextlib.redirect_stderr(noise):
        index = am.load_merged_pr_index()
    assert index["https://example.invalid/jobs/role-a"] == 600, index
    assert "shared by PRs #436 and #600" in noise.getvalue(), noise.getvalue()


def _write_item(work_dir, slug, item):
    with open(os.path.join(work_dir, slug + ".json"), "w", encoding="utf-8") as fh:
        json.dump(item, fh)


def _completed(cmd, code=0, stdout="", stderr=""):
    return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr=stderr)


def test_dry_run_never_merges():
    item = work_item()
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        calls, output = [], io.StringIO()
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed",
                                  return_value={"11": review(item=item)}), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=[pr()]), \
                mock.patch.object(am, "preflight_candidate", return_value=(True, "clear")), \
                mock.patch.object(am, "run",
                                  side_effect=lambda cmd, timeout=60: calls.append(cmd)), \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--dry-run"])
        assert result == 0
        assert "ready-for-owner-merge #11" in output.getvalue(), output.getvalue()
        assert calls == [], calls
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [] and state["merge_errors"] == [], state


def test_apply_merges_only_ready_prs_with_reviewed_head():
    item = work_item()
    other = work_item(link="https://example.invalid/jobs/other-role")
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        _write_item(work_dir, "other-role", other)
        calls, output = [], io.StringIO()

        def fake_run(cmd, timeout=60):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "pr", "view"]:
                return _completed(cmd, stdout=json.dumps(
                    {"state": "OPEN", "mergeable": "MERGEABLE",
                     "headRefOid": HEAD}))
            if cmd[:3] == ["gh", "pr", "merge"]:
                return _completed(cmd)
            raise AssertionError("unexpected command: %r" % (cmd,))

        def preflight(pr_obj, entry, work_item_obj, **kwargs):
            assert pr_obj["number"] == 11, pr_obj
            return True, "clear"

        open_prs = [pr(number=11, branch="app/synthetic-role"),
                    pr(number=12, branch="app/other-role", link=other["link"])]
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed",
                                  return_value={"11": review(item=item)}), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=open_prs), \
                mock.patch.object(am, "preflight_candidate", side_effect=preflight), \
                mock.patch.object(am, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 0, output.getvalue()
        merges = [cmd for cmd in calls if cmd[:3] == ["gh", "pr", "merge"]]
        assert merges == [["gh", "pr", "merge", "11", "-R",
                           "example-user/resume", "--merge",
                           "--match-head-commit", HEAD]], merges
        views = [cmd for cmd in calls if cmd[:3] == ["gh", "pr", "view"]]
        assert views == [["gh", "pr", "view", "11", "-R", "example-user/resume",
                          "--json", "state,mergeable,headRefOid"]], views
        assert "merged #11" in output.getvalue(), output.getvalue()
        assert "ready-for-owner-merge" not in output.getvalue(), output.getvalue()
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [11], state
        assert state["merge_errors"] == [], state
        assert state["ready"] == [11], state
        assert [row["number"] for row in state["blocked"]] == [12], state


def test_apply_refuses_missing_or_mismatched_head_sha():
    item = work_item()

    # A ready row whose review has no usable head SHA is refused before gh.
    with tempfile.TemporaryDirectory() as work_dir:
        calls, output = [], io.StringIO()
        with mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed",
                                  return_value={"11": {"verdict": "approve"}}), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=[pr()]), \
                mock.patch.object(am, "evaluate_readiness", return_value=[
                    {"number": 11, "title": "ready row", "ready": True,
                     "reason": "clear"}]), \
                mock.patch.object(am, "run",
                                  side_effect=lambda cmd, timeout=60: calls.append(cmd)), \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 1, output.getvalue()
        assert calls == [], calls
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [], state
        assert len(state["merge_errors"]) == 1, state
        assert "head SHA" in state["merge_errors"][0]["error"], state

    # A live head that moved after readiness evaluation is refused before merge.
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        calls, output = [], io.StringIO()

        def fake_run(cmd, timeout=60):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "pr", "view"]:
                return _completed(cmd, stdout=json.dumps(
                    {"state": "OPEN", "mergeable": "MERGEABLE",
                     "headRefOid": "9" * 40}))
            raise AssertionError("unexpected command: %r" % (cmd,))

        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed",
                                  return_value={"11": review(item=item)}), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=[pr()]), \
                mock.patch.object(am, "preflight_candidate", return_value=(True, "clear")), \
                mock.patch.object(am, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 1, output.getvalue()
        assert not any(cmd[:3] == ["gh", "pr", "merge"] for cmd in calls), calls
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert "head changed" in state["merge_errors"][0]["error"], state

    # Non-OPEN or non-MERGEABLE live PRs are never merged.
    for fields, expected in (
            ({"state": "CLOSED", "mergeable": "MERGEABLE"}, "not OPEN"),
            ({"state": "OPEN", "mergeable": "CONFLICTING"}, "not MERGEABLE"),
            ({"state": "OPEN", "mergeable": "UNKNOWN"}, "not MERGEABLE")):
        with tempfile.TemporaryDirectory() as work_dir:
            _write_item(work_dir, "synthetic-role", item)
            calls, output = [], io.StringIO()

            def blocked_run(cmd, timeout=60, fields=fields):
                calls.append(list(cmd))
                if cmd[:3] == ["gh", "pr", "view"]:
                    payload = dict(fields, headRefOid=HEAD)
                    return _completed(cmd, stdout=json.dumps(payload))
                raise AssertionError("unexpected command: %r" % (cmd,))

            with mock.patch.object(am, "WORK_DIR", work_dir), \
                    mock.patch.object(am, "AUTOMERGE_STATE",
                                      os.path.join(work_dir, "automerge-state.json")), \
                    mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                    mock.patch.object(am, "load_reviewed",
                                      return_value={"11": review(item=item)}), \
                    mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                    mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                    mock.patch.object(am, "open_app_prs", return_value=[pr()]), \
                    mock.patch.object(am, "preflight_candidate",
                                      return_value=(True, "clear")), \
                    mock.patch.object(am, "run", side_effect=blocked_run), \
                    mock.patch.object(am.time, "sleep"), \
                    mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                    contextlib.redirect_stdout(output):
                result = am.main(["--apply"])
            assert result == 1, output.getvalue()
            assert not any(cmd[:3] == ["gh", "pr", "merge"] for cmd in calls), calls
            with open(os.path.join(work_dir, "automerge-state.json"),
                      encoding="utf-8") as fh:
                state = json.load(fh)
            assert expected in state["merge_errors"][0]["error"], state


def test_apply_merge_failure_records_error_and_continues():
    item = work_item()
    second = work_item(link="https://example.invalid/jobs/second-role")
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        _write_item(work_dir, "second-role", second)
        calls, output = [], io.StringIO()

        def fake_run(cmd, timeout=60):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "pr", "view"]:
                return _completed(cmd, stdout=json.dumps(
                    {"state": "OPEN", "mergeable": "MERGEABLE",
                     "headRefOid": HEAD}))
            if cmd[:3] == ["gh", "pr", "merge"]:
                number = cmd[3]
                if number == "11":
                    return _completed(cmd, code=1, stderr="merge not allowed")
                return _completed(cmd)
            raise AssertionError("unexpected command: %r" % (cmd,))

        open_prs = [pr(number=11, branch="app/synthetic-role"),
                    pr(number=12, branch="app/second-role", link=second["link"])]
        reviews = {"11": review(item=item), "12": review(item=second)}
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed", return_value=reviews), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=open_prs), \
                mock.patch.object(am, "preflight_candidate",
                                  return_value=(True, "clear")), \
                mock.patch.object(am, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 1, output.getvalue()
        merges = [cmd for cmd in calls if cmd[:3] == ["gh", "pr", "merge"]]
        assert [cmd[3] for cmd in merges] == ["11", "12"], merges
        assert all(cmd[6:] == ["--merge", "--match-head-commit", HEAD]
                   for cmd in merges), merges
        assert "merge-failed #11" in output.getvalue(), output.getvalue()
        assert "merged #12" in output.getvalue(), output.getvalue()
        with open(os.path.join(work_dir, "automerge-state.json"), encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [12], state
        assert len(state["merge_errors"]) == 1, state
        assert state["merge_errors"][0]["number"] == 11, state
        assert "merge not allowed" in state["merge_errors"][0]["error"], state


def test_apply_retries_transient_unknown_mergeable_state():
    item = work_item()
    second = work_item(link="https://example.invalid/jobs/second-role")
    third = work_item(link="https://example.invalid/jobs/third-role")
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        _write_item(work_dir, "second-role", second)
        _write_item(work_dir, "third-role", third)
        calls, output = [], io.StringIO()
        responses = {
            11: ["MERGEABLE"],
            12: ["UNKNOWN", "UNKNOWN", "MERGEABLE"],
            13: ["UNKNOWN", "MERGEABLE"],
        }

        def fake_run(cmd, timeout=60):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "pr", "view"]:
                mergeable = responses[int(cmd[3])].pop(0)
                return _completed(cmd, stdout=json.dumps(
                    {"state": "OPEN", "mergeable": mergeable,
                     "headRefOid": HEAD}))
            if cmd[:3] == ["gh", "pr", "merge"]:
                return _completed(cmd)
            raise AssertionError("unexpected command: %r" % (cmd,))

        open_prs = [pr(number=11, branch="app/synthetic-role"),
                    pr(number=12, branch="app/second-role", link=second["link"]),
                    pr(number=13, branch="app/third-role", link=third["link"])]
        reviews = {"11": review(item=item), "12": review(item=second),
                   "13": review(item=third)}
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed", return_value=reviews), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=open_prs), \
                mock.patch.object(am, "preflight_candidate",
                                  return_value=(True, "clear")), \
                mock.patch.object(am, "run", side_effect=fake_run), \
                mock.patch.object(am.time, "sleep") as sleep, \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 0, output.getvalue()
        merges = [cmd[3] for cmd in calls if cmd[:3] == ["gh", "pr", "merge"]]
        assert merges == ["11", "12", "13"], merges
        assert all(not pending for pending in responses.values()), responses
        # Only UNKNOWN polls sleep; the already MERGEABLE PR never waits.
        assert sleep.call_count == 3, sleep.call_args_list
        assert all(call_args == (am.MERGE_STATE_RETRY_SECONDS,)
                   for call_args, _kwargs in sleep.call_args_list), sleep.call_args_list
        for number in (11, 12, 13):
            assert "merged #%s" % number in output.getvalue(), output.getvalue()
        with open(os.path.join(work_dir, "automerge-state.json"),
                  encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [11, 12, 13], state
        assert state["merge_errors"] == [], state


def test_apply_unknown_exhaustion_and_conflicting_state_fail():
    item = work_item()
    second = work_item(link="https://example.invalid/jobs/second-role")
    third = work_item(link="https://example.invalid/jobs/third-role")
    with tempfile.TemporaryDirectory() as work_dir:
        _write_item(work_dir, "synthetic-role", item)
        _write_item(work_dir, "second-role", second)
        _write_item(work_dir, "third-role", third)
        calls, output = [], io.StringIO()
        views = {11: 0, 12: 0, 13: 0}

        def fake_run(cmd, timeout=60):
            calls.append(list(cmd))
            if cmd[:3] == ["gh", "pr", "view"]:
                number = int(cmd[3])
                views[number] += 1
                mergeable = {11: "UNKNOWN", 12: "CONFLICTING",
                             13: "MERGEABLE"}[number]
                return _completed(cmd, stdout=json.dumps(
                    {"state": "OPEN", "mergeable": mergeable,
                     "headRefOid": HEAD}))
            if cmd[:3] == ["gh", "pr", "merge"]:
                return _completed(cmd)
            raise AssertionError("unexpected command: %r" % (cmd,))

        open_prs = [pr(number=11, branch="app/synthetic-role"),
                    pr(number=12, branch="app/second-role", link=second["link"]),
                    pr(number=13, branch="app/third-role", link=third["link"])]
        reviews = {"11": review(item=item), "12": review(item=second),
                   "13": review(item=third)}
        with mock.patch.object(am, "WORK_DIR", work_dir), \
                mock.patch.object(am, "AUTOMERGE_STATE",
                                  os.path.join(work_dir, "automerge-state.json")), \
                mock.patch.object(am, "GH_REPO", "example-user/resume"), \
                mock.patch.object(am, "load_reviewed", return_value=reviews), \
                mock.patch.object(am, "load_skips", return_value=(set(), set())), \
                mock.patch.object(am, "load_merged_pr_index", return_value={}), \
                mock.patch.object(am, "open_app_prs", return_value=open_prs), \
                mock.patch.object(am, "preflight_candidate",
                                  return_value=(True, "clear")), \
                mock.patch.object(am, "run", side_effect=fake_run), \
                mock.patch.object(am.time, "sleep") as sleep, \
                mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
                contextlib.redirect_stdout(output):
            result = am.main(["--apply"])
        assert result == 1, output.getvalue()
        merges = [cmd[3] for cmd in calls if cmd[:3] == ["gh", "pr", "merge"]]
        assert merges == ["13"], merges
        assert views == {11: am.MERGE_STATE_ATTEMPTS, 12: 1, 13: 1}, views
        assert sleep.call_count == am.MERGE_STATE_ATTEMPTS - 1, sleep.call_args_list
        with open(os.path.join(work_dir, "automerge-state.json"),
                  encoding="utf-8") as fh:
            state = json.load(fh)
        assert state["merged"] == [13], state
        errors = {error["number"]: error["error"] for error in state["merge_errors"]}
        assert set(errors) == {11, 12}, errors
        assert "PR mergeable state is UNKNOWN, not MERGEABLE" in errors[11], errors
        assert "PR mergeable state is CONFLICTING, not MERGEABLE" in errors[12], errors
        assert "merge-failed #11" in output.getvalue(), output.getvalue()
        assert "merge-failed #12" in output.getvalue(), output.getvalue()


def test_dry_run_and_apply_are_mutually_exclusive():
    err = io.StringIO()
    with mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": "true"}), \
            contextlib.redirect_stderr(err):
        try:
            am.main(["--dry-run", "--apply"])
            raise AssertionError("--dry-run --apply was accepted")
        except SystemExit as exc:
            assert exc.code == 2, exc.code
    assert "not allowed with argument" in err.getvalue(), err.getvalue()


def test_apply_fails_closed_without_auto_merge():
    for value in ("", "false", "maybe"):
        with mock.patch.dict(os.environ, {"JOBSEARCH_AUTO_MERGE": value}), \
                mock.patch.object(am, "load_reviewed") as load_reviewed, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            assert am.main(["--apply"]) == 2
            assert "auto_merge: true" in err.getvalue(), err.getvalue()
            load_reviewed.assert_not_called()
    with mock.patch.dict(os.environ, {}, clear=True):
        assert am.auto_merge_enabled() is False


test_main_reports_ready_without_merge()
test_invalid_freshness_config_blocks_even_without_candidates()
test_same_head_requisition_change_requires_revalidation()
test_denials()
test_duplicate_verified_requisition_across_routes()
test_strict_skip_input()
test_duplicate_review_json_is_rejected()
test_provenance_preflight_and_cap()
test_jd_fetch_retries_transient_failures()
test_merged_pr_index_tolerates_legacy_and_multi_link_bodies()
test_dry_run_never_merges()
test_apply_merges_only_ready_prs_with_reviewed_head()
test_apply_refuses_missing_or_mismatched_head_sha()
test_apply_merge_failure_records_error_and_continues()
test_apply_retries_transient_unknown_mergeable_state()
test_apply_unknown_exhaustion_and_conflicting_state_fail()
test_dry_run_and_apply_are_mutually_exclusive()
test_apply_fails_closed_without_auto_merge()
print("test_automerge: readiness, fail-closed inputs, and owner authority passed")
