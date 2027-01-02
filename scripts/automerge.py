#!/usr/bin/env python3
"""Readiness report for reviewed app/* PRs awaiting the owner's GitHub merge.

The helper checks that an approval covers the current PR head, master resume,
job description, profile, and artifact hashes. It rejects incomplete reviewer
findings and unavailable or malformed duplicate, skip, queue, tracker, and cap
inputs. Narrative approval remains owner-only at the drain.

Main-branch reads (master resume, profile, tracker) come from the commit
returned by one successful ``origin/main`` fetch. A failed fetch blocks
readiness even when a cached copy is readable. A missing queue is reported with
the ``queue.py init`` command and is never treated as an empty queue.

The script performs no GitHub writes by default and never enqueues. A direct
owner merge is observed later by ``queue.py enqueue`` as the authorization
event. With ``--apply`` and ``auto_merge: true`` in config, it merges only PRs
that passed every readiness check, pinned to the reviewed head SHA.

Usage:
  python3 automerge.py            # report readiness; owner merges in GitHub
  python3 automerge.py --dry-run  # same read-only report
  python3 automerge.py --apply    # merge ready PRs (needs auto_merge: true)
"""
import argparse
import datetime
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse

from application_identity import (application_id, normalize_posting_url as normalize_url,
                                  posting_keys)
from posting_admission import configured_max_age_days, freshness_exclusion
from review_contract import approval_result, canonical_sha256, posting_evidence
import review_readiness
from config import (default_repo_dir, default_runtime_path, github_repo_setting,
                    path_setting)

SERVICE = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = path_setting("JOBSEARCH_REPO", default_repo_dir())
GH_REPO = github_repo_setting("JOBSEARCH_GH_REPO", "your-user/your-resume-repo")
REVIEW_STATE = path_setting("JOBSEARCH_REVIEW_STATE",
                            default_runtime_path("review_state.json"))
SKIPPED_YAML = path_setting("JOBSEARCH_SKIPPED",
                            default_runtime_path("skipped.yaml"))
WORK_DIR = path_setting("JOBSEARCH_WORK", default_runtime_path("work"))
AUTOMERGE_STATE = os.environ.get(
    "ORCA_AUTOMERGE_STATE",
    os.path.join(os.path.expanduser("~"), ".local", "state", "orca-pipelines",
                 "automerge-state.json"))
# Terminal queue rows are historical audit records: a skipped or failed row
# may share an application identity with the row that was submitted instead.
TERMINAL_QUEUE_STATUSES = frozenset({"failed", "skipped", "retired"})
# Repo history uses merge commits ("Merge pull request #..."), and queue.py
# reads mergeCommit.oid and mergedBy.login from both strategies equivalently.
MERGE_STRATEGY = "--merge"
MERGE_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# A live page fetch can fail transiently (for example rate limiting); retry a
# failed description fetch a bounded number of times before blocking.
JD_FETCH_ATTEMPTS = 3
# GitHub briefly reports UNKNOWN mergeability for other open PRs while it
# recomputes them after a merge; poll a bounded number of times before failing.
MERGE_STATE_ATTEMPTS = 5
MERGE_STATE_RETRY_SECONDS = 2.5


def log(*a):
    print(*a, file=sys.stderr)


def run(cmd, timeout=60):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def gh_json(args):
    proc = run(["gh"] + args)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "gh failed")
    return json.loads(proc.stdout or "null")


def _strip_yaml_comment(line):
    quote = None
    out = []
    for char in line:
        if char in "\"'":
            if quote is None:
                quote = char
            elif quote == char:
                quote = None
        if char == "#" and quote is None:
            break
        out.append(char)
    return "".join(out)


def strict_yaml_rows(text, label):
    """Accept the repo's flat list-of-mappings YAML subset, rejecting ambiguity."""
    rows, current, saw_empty = [], None, False
    for number, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw:
            raise ValueError(f"{label}:{number}: tabs are not supported")
        clean = _strip_yaml_comment(raw).rstrip()
        stripped = clean.strip()
        if not stripped or stripped in ("---", "..."):
            continue
        if stripped == "[]":
            if rows or current is not None or saw_empty:
                raise ValueError(f"{label}:{number}: mixed empty and populated YAML")
            saw_empty = True
            continue
        if saw_empty:
            raise ValueError(f"{label}:{number}: content after empty list")
        if clean.startswith("- "):
            current = {}
            rows.append(current)
            item = clean[2:].strip()
        elif clean.startswith("  ") and not clean.startswith("   ") and current is not None:
            item = clean[2:].strip()
        else:
            raise ValueError(f"{label}:{number}: expected a flat list mapping")
        if ":" not in item:
            raise ValueError(f"{label}:{number}: expected key: value")
        key, value = item.split(":", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
            raise ValueError(f"{label}:{number}: invalid field name")
        if key in current:
            raise ValueError(f"{label}:{number}: duplicate field {key}")
        # Nested data and YAML anchors are outside the state-file contract.
        if value.strip().startswith(("&", "*", "!", "{", ">", "|")):
            raise ValueError(f"{label}:{number}: unsupported YAML value")
        current[key] = value.strip()
    return [] if saw_empty else rows


def _unquote(value):
    value = str(value or "").strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        if value[0] == "'":
            return value[1:-1].replace("''", "'")
        try:
            return json.loads(value)
        except ValueError as exc:
            raise ValueError("malformed quoted YAML value") from exc
    return value


def _unique_json_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON contains a duplicate object key")
        result[key] = value
    return result


def load_reviewed():
    with open(REVIEW_STATE, encoding="utf-8") as fh:
        state = json.load(fh, object_pairs_hook=_unique_json_object)
    if not isinstance(state, dict) or not isinstance(state.get("reviewed"), dict):
        raise ValueError("review_state.json must contain a reviewed map")
    reviewed = state["reviewed"]
    seen = set()
    for key, entry in reviewed.items():
        if not isinstance(key, str) or not key.isdigit() or int(key) < 1 or str(int(key)) != key:
            raise ValueError("review_state.json has an invalid PR identity")
        if int(key) in seen:
            raise ValueError("review_state.json has ambiguous PR identities")
        seen.add(int(key))
        if not isinstance(entry, dict):
            raise ValueError("review_state.json has a malformed review entry")
    return reviewed


def load_skips():
    """Return (skip_pr_numbers, skip_links) from the durable skip ledger."""
    prs, links = set(), set()
    with open(SKIPPED_YAML, encoding="utf-8") as fh:
        text = fh.read()
    rows = strict_yaml_rows(text, "skipped.yaml")
    for entry in rows:
        raw_number = _unquote(entry.get("pr_number", ""))
        if raw_number and not re.fullmatch(r"\d+", raw_number):
            raise ValueError("skipped.yaml has an invalid PR number")
        number = int(raw_number) if raw_number else 0
        if number < 0:
            raise ValueError("skipped.yaml has an invalid PR number")
        supplied_link = _unquote(entry.get("link", ""))
        link = normalize_url(supplied_link)
        if supplied_link and not link:
            raise ValueError("skipped.yaml has an invalid posting link")
        if number and number in prs:
            raise ValueError("skipped.yaml has duplicate PR identities")
        if link and link in links:
            raise ValueError("skipped.yaml has duplicate posting links")
        if not number and not link:
            raise ValueError("skipped.yaml has an entry with no posting identity")
        if number:
            prs.add(number)
        if link:
            links.add(link)
    return prs, links


def load_merged_pr_index():
    """Normalized posting link -> earliest merged PR number (via bodies)."""
    prs = gh_json(["pr", "list", "--repo", GH_REPO, "--state", "merged",
                   "--limit", "1000", "--json", "number,body,mergedAt,headRefName"])
    if not isinstance(prs, list):
        raise ValueError("merged PR list is malformed")
    if len(prs) >= 1000:
        raise ValueError("merged PR list may be truncated")
    idx = {}
    numbers = set()
    merged_at = {}
    for pr in prs:
        if not isinstance(pr, dict):
            raise ValueError("merged PR list contains a malformed entry")
        try:
            number = int(pr.get("number"))
        except (TypeError, ValueError):
            raise ValueError("merged PR list contains an invalid number")
        if number < 1 or number in numbers:
            raise ValueError("merged PR list has ambiguous PR identities")
        numbers.add(number)
        merged_at[number] = str(pr.get("mergedAt") or "")
        if not str(pr.get("headRefName") or "").startswith("app/"):
            continue
        body_links = set()
        for match in re.finditer(r"https?://[^\s)\]<>{\"']+", str(pr.get("body") or "")):
            link = normalize_url(match.group(0).rstrip(".,;"))
            if link and "github.com" not in urllib.parse.urlsplit(link).netloc:
                body_links.add(link)
        # A merged PR with no resolvable body link is not proof of an invalid
        # index: legacy bodies predate the posting-link convention, and enqueue's
        # guards are the authoritative duplicate backstop. Skip it rather than
        # blocking every merge on the whole index.
        if not body_links:
            continue
        # More than one non-GitHub link in a body (a posting plus a secondary
        # portal URL in prose) is still identifiable: index each distinct link
        # to this PR. A link already owned by a different PR is a historical
        # duplicate posting: report it and keep the earlier PR, rather than
        # hard-blocking every merge on merged history the lane cannot change.
        for link in sorted(body_links):
            if link in idx and idx[link] != number:
                held = idx[link]
                earlier = (number if merged_at.get(number, "") < merged_at.get(held, "")
                           else held)
                log("automerge: merged posting link shared by PRs #%d and #%d; keeping #%d"
                    % (held, number, earlier))
                idx[link] = earlier
                continue
            idx[link] = number
    return idx


def candidate_links(pr, work_item):
    """Resolve one posting identity and reject disagreement with the PR body."""
    work_link = normalize_url(work_item.get("link", ""))
    if not work_link:
        raise ValueError("work item has no valid posting link")
    body = str(pr.get("body") or "")
    body_links = set()
    for match in re.finditer(r"https?://[^\s)\]<>{\"']+", body):
        link = normalize_url(match.group(0).rstrip(".,;"))
        if link and "github.com" not in urllib.parse.urlsplit(link).netloc:
            body_links.add(link)
    if body_links and body_links != {work_link}:
        raise ValueError("PR body and work item have ambiguous posting links")
    return [work_link]


def _load_service_module(name, filename):
    path = os.path.join(SERVICE, filename)
    spec = importlib.util.spec_from_file_location(name, path)
    if not spec or not spec.loader:
        raise RuntimeError("cannot load " + filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_work_item(pr):
    branch = str(pr.get("headRefName") or "")
    match = re.fullmatch(r"app/([A-Za-z0-9][A-Za-z0-9._-]*)", branch)
    if not match:
        raise ValueError("PR branch has an invalid application identity")
    path = os.path.join(WORK_DIR, match.group(1) + ".json")
    with open(path, encoding="utf-8") as fh:
        item = json.load(fh, object_pairs_hook=_unique_json_object)
    if not isinstance(item, dict):
        raise ValueError("work item is malformed")
    return item


def _strict_rows(text, label, module):
    raw = strict_yaml_rows(text, label)
    parsed = module.parse_yaml_list(text)
    if not isinstance(parsed, list) or len(parsed) != len(raw):
        raise ValueError(label + " could not be parsed completely")
    if any(not isinstance(row, dict) for row in parsed):
        raise ValueError(label + " must contain mappings")
    return parsed


def _git_output(repo, *args):
    proc = run(["git", "-C", repo] + list(args), timeout=30)
    if proc.returncode != 0:
        raise ValueError(proc.stderr.strip() or "git provenance check failed")
    return proc.stdout.strip()


def _git_blob_sha256(repo, revision, path):
    proc = subprocess.run(["git", "-C", repo, "show", revision + ":" + path],
                          capture_output=True, timeout=30)
    if proc.returncode != 0:
        detail = proc.stderr.decode("utf-8", "replace").strip()
        raise ValueError(detail or "review artifact is unavailable")
    return hashlib.sha256(proc.stdout).hexdigest()


def preflight_candidate(pr, review, work_item=None, queue_module=None,
                        tailor_module=None, queue_file=None, gates_file=None,
                        repo_dir=None, max_age_days=None, today=None):
    """Fail closed on snapshot provenance, caps, queue duplicates and tracker state."""
    q = queue_module or _load_service_module("jobsearch_queue_for_automerge", "queue.py")
    tailor = tailor_module or _load_service_module("jobsearch_tailor_for_automerge", "tailor.py")
    work_item = work_item if work_item is not None else load_work_item(pr)
    try:
        valid, reason = approval_result(review, str(pr.get("headRefOid") or ""))
        if not valid:
            return False, reason
        links = candidate_links(pr, work_item)
        posting_link = links[0]
        provenance = review["provenance"]
        if normalize_url(review["audit"].get("posting_url", "")) != posting_link:
            return False, "review posting identity differs from the work item"
        if not isinstance(work_item.get("jd_text"), str) or not work_item["jd_text"].strip():
            return False, review_readiness.MESSAGE_JD_UNAVAILABLE
        observed = review_readiness.posting_evidence(work_item, work_item["jd_text"])
        allowed, detail = review_readiness.preflight_work_item_drift(review, work_item)
        if not allowed:
            return False, detail
        if work_item.get("master") != "master/resume.tex":
            return False, "work item has an unexpected master resume path"

        repo = repo_dir or q.REPO_DIR
        if not os.path.isdir(repo) or not os.path.exists(os.path.join(repo, ".git")):
            return False, "resume repository clone is unavailable"
        # One successful refresh pins every main read below to the fetched
        # commit. A failed refresh blocks readiness even if a cached copy exists.
        try:
            main_revision = q.refresh_main_tracker(repo, log)
        except q.QueueStateError as exc:
            return False, "current resume repository state is unavailable: " + str(exc)
        main_commit = main_revision.commit
        master_blob = _git_output(repo, "rev-parse", main_commit + ":master/resume.tex")
        source_blob = _git_output(
            repo, "rev-parse", provenance["master_commit"] + ":master/resume.tex")
        allowed, detail = review_readiness.preflight_master_provenance_drift(
            review, master_blob, source_blob)
        if not allowed:
            return False, detail
        profile_text = _git_output(repo, "show", main_commit + ":" + tailor.PROFILE_PATH)
        current_profile = tailor.parse_yaml_map(profile_text)
        allowed, detail = review_readiness.preflight_profile_drift(review, current_profile)
        if not allowed:
            return False, detail
        pr_number = int(pr["number"])
        fetched = q._git(repo, "fetch", "--quiet", "--no-tags", "origin",
                         "refs/pull/{}/head".format(pr_number))
        if fetched.returncode != 0:
            return False, "current PR head contents are unavailable"
        fetched_head = _git_output(repo, "rev-parse", "FETCH_HEAD")
        if fetched_head != pr.get("headRefOid"):
            return False, "fetched PR head changed during readiness check"
        if _git_output(repo, "rev-parse", "FETCH_HEAD:master/resume.tex") != master_blob:
            return False, "PR head contains a different master resume"
        if _git_output(repo, "show", "FETCH_HEAD:" + tailor.PROFILE_PATH) != profile_text:
            return False, "PR head contains a different profile"
        for artifact, digest in provenance["artifacts"].items():
            if _git_blob_sha256(repo, "FETCH_HEAD", artifact) != digest:
                return False, "PR artifact hash mismatch: " + artifact

        qfile = queue_file or q.QUEUE_FILE
        gfile = gates_file or tailor.GATE_FILE
        # A missing queue is a source error with the init command, never an
        # empty queue; a malformed one is named as malformed.
        try:
            queue_items = q.load_queue(qfile)
        except q.QueueMissingError as exc:
            return False, "queue is unavailable: " + str(exc)
        except q.QueueStateError as exc:
            return False, "queue is malformed or unreadable: " + str(exc)
        queue_keys = set()
        for item in queue_items:
            if item.get("status") not in q.STATUSES:
                return False, "queue snapshot has an unknown status"
            if (not str(item.get("company") or "").strip()
                    or not str(item.get("role") or "").strip()
                    or not normalize_url(item.get("link", ""))
                    or q.entry_pr_number(item) < 1):
                return False, "queue snapshot has an incomplete application identity"
            if item.get("status") in TERMINAL_QUEUE_STATUSES:
                continue
            key = q.active_key(item)
            if key in queue_keys:
                return False, "queue snapshot has duplicate application identities"
            queue_keys.add(key)
        if not os.path.isfile(gfile):
            return False, "employer gates snapshot is unavailable"
        with open(gfile, encoding="utf-8") as fh:
            gates_text = fh.read()
        gate_rows = _strict_rows(gates_text, "employer gates", tailor)
        for gate in gate_rows:
            if set(gate) - {"company_aliases", "host", "gate_until", "reason"}:
                return False, "employer gates snapshot has an unknown field"
            aliases = gate.get("company_aliases", [])
            if (not isinstance(aliases, list)
                    or any(not isinstance(alias, str) or not alias.strip() for alias in aliases)):
                return False, "employer gates snapshot has invalid company aliases"
            host = str(gate.get("host") or "").strip().lower()
            if host and not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
                return False, "employer gates snapshot has an invalid host"
            if not host and not aliases:
                return False, "employer gates snapshot has no matching identity"
            gate_until = str(gate.get("gate_until") or "").strip()
            if gate_until:
                try:
                    datetime.datetime.strptime(gate_until, "%Y-%m-%d")
                except ValueError:
                    return False, "employer gates snapshot has an invalid expiry date"
        old_gate_file = tailor.GATE_FILE
        tailor.GATE_FILE = gfile
        try:
            if tailor.gate_hold({"company": work_item.get("company", ""),
                                 "role": work_item.get("role", ""),
                                 "link": posting_link}):
                return False, "employer application cap is active"
        finally:
            tailor.GATE_FILE = old_gate_file

        company, role = str(work_item.get("company") or "").strip(), str(work_item.get("role") or "").strip()
        if not company or not role:
            return False, "work item company or role is missing"
        candidate = {key: work_item[key] for key in
                     ("requisition_id", "requisition_evidence", "apply_url",
                      "apply_url_evidence") if key in work_item}
        candidate.update({"company": company, "role": role, "link": posting_link,
                          "pr_number": int(pr["number"])})
        candidate_keys = posting_keys(candidate)
        unfinished = set(getattr(q, "UNFINISHED", ("queued", "in_progress"))) | {"outcome_unknown"}
        for item in queue_items:
            if (item.get("status") in unfinished
                    and candidate_keys & posting_keys(item)):
                return False, "posting already has an active queue item"

        tracker = q.parse_application_tracker(main_revision.text, "current applications tracker")
        tracker_links = set()
        for item in tracker:
            link = normalize_url(item.get("link", ""))
            if (not str(item.get("company") or "").strip()
                    or not str(item.get("role") or "").strip()
                    or not link or not str(item.get("status") or "").strip()):
                return False, "current applications tracker has an incomplete identity"
            if link in tracker_links:
                return False, "current applications tracker has duplicate posting identities"
            tracker_links.add(link)
            if (q.canonical_submitted(item.get("status"))
                    and candidate_keys & posting_keys(item)):
                return False, "posting already submitted in applications tracker"

        try:
            postings = json.loads(_git_output(repo, "show", main_commit + ":" + tailor.POSTINGS_PATH))
        except (ValueError, OSError):
            return False, "current posting store is unavailable or malformed"
        if not isinstance(postings, list) or any(not isinstance(row, dict) for row in postings):
            return False, "current posting store is malformed"
        matched = [posting for posting in postings
                   if normalize_url(posting.get("link")) == posting_link]
        if len(matched) != 1 or application_id(matched[0]) != observed["posting_identity"]:
            return False, "current posting identity is unavailable or conflicts with the review"
        posting = matched[0]
        reason = freshness_exclusion(posting, today=today,
                                     max_age_days=max_age_days)
        if reason:
            return False, reason
        fetched = None
        for _ in range(JD_FETCH_ATTEMPTS):
            fetched = tailor.fetch_jd(posting)
            if isinstance(fetched, dict):
                break
        if not isinstance(fetched, dict):
            return False, "current job description is unavailable"
        current = review_readiness.posting_evidence(posting, fetched.get("jd_text"))
        if tailor.is_explicitly_closed(fetched["jd_text"]):
            return False, "current posting is explicitly closed"
        if current != observed:
            return False, review_readiness.MESSAGE_CURRENT_JD_CHANGED
        return True, "clear"
    except Exception as exc:
        return False, "preflight failed: " + str(exc)


def open_app_prs():
    """Read all open tailoring PRs so stale and missing reviews are visible."""
    prs = gh_json(["pr", "list", "--repo", GH_REPO, "--state", "open",
                   "--limit", "1000", "--json",
                   "number,title,headRefName,headRefOid,createdAt,body,url"])
    if not isinstance(prs, list):
        raise ValueError("open PR list is malformed")
    if len(prs) >= 1000:
        raise ValueError("open PR list may be truncated")
    if any(not isinstance(pr, dict) for pr in prs):
        raise ValueError("open PR list contains a malformed entry")
    out = [pr for pr in prs
           if str(pr.get("headRefName") or "").startswith("app/")]
    out.sort(key=lambda p: str(p.get("createdAt") or ""))
    return out


def evaluate_readiness(prs, reviewed, skip_prs, skip_links, merged_index,
                       preflight=None, work_items=None):
    """Produce auditable ready/blocked rows without performing any write."""
    preflight = preflight or preflight_candidate
    prepared, numbers, identities = [], {}, {}
    for pr in prs:
        try:
            number = int(pr.get("number"))
        except (TypeError, ValueError):
            prepared.append({"pr": pr, "reason": "PR number is invalid"})
            continue
        if number < 1:
            prepared.append({"pr": pr, "reason": "PR number is invalid"})
            continue
        numbers[number] = numbers.get(number, 0) + 1
        try:
            item = (work_items[number] if work_items is not None
                    else load_work_item(pr))
            identity = candidate_links(pr, item)[0]
            keys = posting_keys(item)
            for key in keys:
                identities.setdefault(key, []).append(number)
            prepared.append({"pr": pr, "number": number, "item": item,
                             "link": identity, "identity_keys": keys})
        except Exception as exc:
            prepared.append({"pr": pr, "number": number,
                             "reason": "posting identity unavailable: " + str(exc)})

    unavailable_identity = any("link" not in row for row in prepared)
    results = []
    for row in prepared:
        pr = row["pr"]
        number = row.get("number")
        title = str(pr.get("title") or "")
        reason = row.get("reason")
        if number is not None and numbers.get(number, 0) > 1:
            reason = "open PR list has an ambiguous PR identity"
        review_key = str(number) if number is not None else ""
        if not reason and review_key not in reviewed:
            reason = "review is missing"
        if not reason:
            valid, review_reason = approval_result(
                reviewed[review_key], str(pr.get("headRefOid") or ""))
            if not valid:
                reason = review_reason
        if not reason and number in skip_prs:
            reason = "PR number is in skipped.yaml (owner skip)"
        link = row.get("link")
        if not reason and not link:
            reason = "posting identity is unavailable"
        if not reason and link in skip_links:
            reason = "posting link is in skipped.yaml (owner skip)"
        if not reason and link in merged_index:
            reason = "posting link already has a merged PR"
        if not reason and any(len(identities.get(key, [])) > 1
                              for key in row.get("identity_keys", ())):
            reason = "another open PR has the same posting identity"
        if not reason and unavailable_identity:
            reason = "another open app PR has an unavailable posting identity"
        if not reason:
            allowed, detail = preflight(pr, reviewed[review_key], row["item"])
            if not allowed:
                reason = detail
        results.append({"number": number, "title": title,
                        "ready": not bool(reason), "reason": reason or "clear"})
    return results


def auto_merge_enabled():
    """``auto_merge: true`` in config, mapped to JOBSEARCH_AUTO_MERGE by jobpipe."""
    return os.environ.get("JOBSEARCH_AUTO_MERGE", "").strip().lower() == "true"


def _reviewed_head_sha(entry):
    if not isinstance(entry, dict):
        raise ValueError("review is missing")
    sha = entry.get("review_head_sha")
    if not isinstance(sha, str) or not MERGE_SHA_RE.fullmatch(sha):
        raise ValueError("reviewed head SHA is missing or malformed")
    provenance = entry.get("provenance")
    if not isinstance(provenance, dict) or provenance.get("review_head_sha") != sha:
        raise ValueError("reviewed head SHA differs from review provenance")
    return sha


def pr_merge_state(number):
    """Read the live state, mergeability and head of one PR before merging."""
    state = gh_json(["pr", "view", str(number), "-R", GH_REPO,
                     "--json", "state,mergeable,headRefOid"])
    if not isinstance(state, dict):
        raise ValueError("PR merge state is malformed")
    return state


def merge_ready_pr(number, reviewed_head_sha, pr_head_sha):
    """Merge one PR only when its live head, state and mergeability still pass."""
    if pr_head_sha != reviewed_head_sha:
        raise ValueError("PR head changed since readiness evaluation")
    mergeable = ""
    for attempt in range(MERGE_STATE_ATTEMPTS):
        state = pr_merge_state(number)
        if str(state.get("state") or "").upper() != "OPEN":
            raise ValueError("PR state is %s, not OPEN"
                             % (str(state.get("state") or "unknown")))
        mergeable = str(state.get("mergeable") or "").upper()
        if mergeable != "UNKNOWN":
            break
        if attempt + 1 < MERGE_STATE_ATTEMPTS:
            time.sleep(MERGE_STATE_RETRY_SECONDS)
    if mergeable != "MERGEABLE":
        raise ValueError("PR mergeable state is %s, not MERGEABLE"
                         % (str(state.get("mergeable") or "unknown")))
    current = state.get("headRefOid")
    if current != reviewed_head_sha:
        raise ValueError("PR head changed since review (reviewed %s, current %s)"
                         % (reviewed_head_sha, current))
    proc = run(["gh", "pr", "merge", str(number), "-R", GH_REPO,
                MERGE_STRATEGY, "--match-head-commit", reviewed_head_sha],
               timeout=120)
    if proc.returncode != 0:
        detail = ((proc.stderr or "").strip() or (proc.stdout or "").strip()
                  or "gh pr merge failed")
        raise RuntimeError(detail)


def merge_ready_prs(results, reviewed, prs):
    """Merge ready rows one at a time, continuing past individual failures."""
    by_number, duplicates = {}, set()
    for pr in prs:
        try:
            number = int(pr.get("number"))
        except (TypeError, ValueError):
            continue
        if number < 1:
            continue
        if number in by_number:
            duplicates.add(number)
        else:
            by_number[number] = pr
    merged, errors = [], []
    for row in results:
        if not row.get("ready"):
            continue
        number = row.get("number")
        try:
            if number is None:
                raise ValueError("PR number is missing")
            if number in duplicates:
                raise ValueError("open PR list has an ambiguous PR identity")
            sha = _reviewed_head_sha(reviewed.get(str(number)))
            pr = by_number.get(number)
            if pr is None:
                raise ValueError("PR is no longer in the open app/* list")
            expected = pr.get("headRefOid")
            if not isinstance(expected, str) or not MERGE_SHA_RE.fullmatch(expected):
                raise ValueError("PR head SHA is missing or malformed")
            merge_ready_pr(number, sha, expected)
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            log("automerge: merge failed for #%s: %s"
                % (number if number is not None else "?", message))
            errors.append({"number": number,
                           "title": str(row.get("title") or "")[:160],
                           "error": message})
        else:
            merged.append(number)
    return merged, errors


def write_readiness_state(results, reviewed, path=None, merged=None,
                          merge_errors=None):
    """Persist the latest readiness rows for pipeline-health to inspect.

    The automerge unit exits 0 by design even when every approved PR is
    blocked, so the health gate reads this state instead of parsing the
    journal. Writes are atomic so a probe never sees a partial file.
    """
    target = path or AUTOMERGE_STATE
    blocked = []
    ready = []
    for row in results:
        number = row.get("number")
        entry = reviewed.get(str(number)) if number is not None else None
        verdict = entry.get("verdict") if isinstance(entry, dict) else None
        record = {
            "number": number,
            "title": str(row.get("title") or "")[:160],
            "verdict": verdict,
            "ready": bool(row.get("ready")),
            "reason": row.get("reason") or "clear",
        }
        if record["ready"]:
            ready.append(number)
        else:
            blocked.append(record)
    payload = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc)
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "job-search-automerge",
        "open_prs": len(results),
        "ready": ready,
        "blocked": blocked,
        "merged": list(merged or []),
        "merge_errors": list(merge_errors or []),
    }
    directory = os.path.dirname(os.path.abspath(target))
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".automerge-state.", suffix=".tmp",
                                     dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return payload


def main(argv=None):
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="report readiness without changing GitHub or local state")
    mode.add_argument("--apply", action="store_true",
                      help="merge ready PRs after rechecking their live head; "
                           "requires auto_merge: true in config")
    args = ap.parse_args(argv)
    if args.apply and not auto_merge_enabled():
        log("automerge: --apply requires auto_merge: true in config "
            "(JOBSEARCH_AUTO_MERGE=true); refusing to merge")
        return 2
    try:
        max_age_days = configured_max_age_days()
        run_date = datetime.date.today()
        reviewed = load_reviewed()
        skip_prs, skip_links = load_skips()
        merged_index = load_merged_pr_index()
        prs = open_app_prs()
    except (Exception, SystemExit) as exc:
        log("automerge: blocked because an input is unavailable or malformed: " + str(exc))
        return 2

    def command_preflight(pr, review, item):
        return preflight_candidate(pr, review, item, max_age_days=max_age_days,
                                   today=run_date)

    results = evaluate_readiness(prs, reviewed, skip_prs, skip_links, merged_index,
                                 preflight=command_preflight)
    merged, merge_errors = [], []
    if args.apply:
        merged, merge_errors = merge_ready_prs(results, reviewed, prs)
    try:
        write_readiness_state(results, reviewed, merged=merged,
                              merge_errors=merge_errors)
    except Exception as exc:
        log("automerge: could not write readiness state: " + str(exc))
    if not results:
        print("automerge: no open app/* PRs")
        return 0
    errors = {error["number"]: error["error"] for error in merge_errors}
    for row in results:
        if row["ready"]:
            if args.apply:
                number = row["number"]
                if number in errors:
                    print("merge-failed #{} {}: {}".format(
                        number, row["title"][:70], errors[number]))
                else:
                    print("merged #{} {}".format(number, row["title"][:70]))
            else:
                print("ready-for-owner-merge #{} {}".format(
                    row["number"], row["title"][:70]))
        else:
            print("blocked #{} {}: {}".format(
                row["number"] if row["number"] is not None else "?",
                row["title"][:70], row["reason"]))
    return 1 if merge_errors else 0


if __name__ == "__main__":
    sys.exit(main())
