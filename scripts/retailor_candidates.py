#!/usr/bin/env python3
"""Classify retailor candidates for the re-tailor lane.

Reads review_state.json and the live open-PR list, then prints one
machine-readable line per candidate split into ELIGIBILITY / CONTENT /
UNSURE, plus a GHOST section for entries whose PR is no longer open.

This exists so the retailor lane spends one exec call on candidate selection
instead of many, which is what starved it of tool budget previously.

Usage:
  python3 retailor_candidates.py            # human-readable report
  python3 retailor_candidates.py --json     # machine-readable
  python3 retailor_candidates.py --apply-ghosts
        # additionally mark ghost entries verdict=closed in review_state.json
"""
import json
import importlib.util
import os
import re
import subprocess
import sys

import review_readiness
from config import (default_repo_dir, default_runtime_path, github_repo_setting,
                    path_setting)

SERVICE = os.path.dirname(os.path.abspath(__file__))
STATE = path_setting("JOBSEARCH_REVIEW_STATE",
                     default_runtime_path("review_state.json"))
REPO = path_setting("JOBSEARCH_REPO", default_repo_dir())
GH_REPO = github_repo_setting("JOBSEARCH_GH_REPO", "your-user/your-resume-repo")
WORK = path_setting("JOBSEARCH_WORK", default_runtime_path("work"))
_UNSET = object()

# Grounds that make a posting impossible regardless of resume content.
ELIGIBILITY_MARKERS = (
    "graduat", "eligib", "citizen", "work-right", "work right", "pr requirement",
    "closed", "filled", "window conflict", "skipped", "polytechnic", "poly diploma",
    "final-year", "final year", "penultimate", "masters", "phd", "ruling",
    "cannot fit", "excludes", "demands minimum", "degree requirement",
)
CONTENT_MARKERS = (
    "bullet", "chronolog", "availab", "layout", "weak", "url", "body",
    "stale", "compress", "selection", "broken", "run-on", "misdated",
    "missing subheading", "cover-letter",
)


def load_state():
    with open(STATE) as fh:
        state = json.load(fh)
    reviewed = state.get("reviewed")
    if not isinstance(reviewed, dict):
        print("retailor_candidates: review_state.json has no reviewed map", file=sys.stderr)
        sys.exit(2)
    return state, reviewed


def open_prs():
    out = subprocess.run(
        ["gh", "pr", "list", "--repo", GH_REPO, "--state", "open",
         "--json", "number,headRefName,headRefOid", "--limit", "1000"],
        cwd=REPO, capture_output=True, text=True, timeout=180,
    )
    if out.returncode != 0:
        print("retailor_candidates: gh pr list failed: " + out.stderr[:300], file=sys.stderr)
        sys.exit(3)
    return [p for p in json.loads(out.stdout)
            if p["headRefName"].startswith("app/")]


def classify(top):
    t = str(top).lower()
    if any(m in t for m in ELIGIBILITY_MARKERS):
        return "ELIGIBILITY"
    if any(m in t for m in CONTENT_MARKERS):
        return "CONTENT"
    return "UNSURE"


def select_review_candidates(reviewed, open_prs, work_items=_UNSET,
                             current_profile=_UNSET, current_master_blob=_UNSET):
    """Select open PRs needing an initial or refreshed exact-head review.

    Escalated and closed records stay out until an owner resolves them. A legacy
    approve without a pinned SHA is stale; a different SHA is an explicit
    changed-head review. A fresh-approved PR whose reviewed profile, JD, or
    master resume provenance no longer matches current main is surfaced as
    profile-drift, jd-changed, or master-provenance-stale using the shared
    review_readiness predicate. This is a local ordering aid, not an approval
    check.
    """
    result = []
    contract = _contract_module()
    by_slug, by_link = _work_item_index(work_items)
    profile = _load_current_profile() if current_profile is _UNSET else current_profile
    master_blob = (_load_current_master_blob()
                   if current_master_blob is _UNSET else current_master_blob)
    for pr in open_prs:
        try:
            number = int(pr["number"])
        except (KeyError, TypeError, ValueError):
            continue
        head = str(pr.get("headRefOid") or "")
        entry = reviewed.get(str(number))
        reason = None
        if not isinstance(entry, dict):
            category, previous = "unreviewed", "unreviewed"
        else:
            previous = str(entry.get("verdict") or "unknown")
            if previous == "closed":
                continue
            if previous == "retailored":
                category = "retailored"
            elif previous == "approve" and not contract.approval_valid(entry, head):
                category, reason = "stale-approved", "invalid_approval"
            elif previous == "approve":
                work_item = _work_item_for(pr, entry, by_slug, by_link)
                drift = review_readiness.review_drift(
                    entry, work_item=work_item, current_profile=profile,
                    current_master_blob=master_blob)
                if drift:
                    drift_reason, detail = drift
                    category = {
                        review_readiness.PROFILE_DRIFT: "profile-drift",
                        review_readiness.JD_CHANGED: "jd-changed",
                        review_readiness.MASTER_PROVENANCE_STALE:
                            "master-provenance-stale",
                    }.get(drift_reason, "posting-drift")
                    reason = drift_reason
                    item = {"pr": number, "category": category,
                            "head_sha": head, "previous_verdict": previous,
                            "reason": reason, "detail": detail}
                    result.append(item)
                    continue
                continue
            elif entry.get("review_head_sha") and entry.get("review_head_sha") != head:
                category = "changed-head"
            else:
                continue
        item = {"pr": number, "category": category,
                "head_sha": head, "previous_verdict": previous}
        if reason:
            item["reason"] = reason
        result.append(item)
    priority = {"retailored": 0, "unreviewed": 1, "stale-approved": 2,
                "profile-drift": 3, "jd-changed": 3, "posting-drift": 3,
                "master-provenance-stale": 3, "changed-head": 4}
    result.sort(key=lambda row: (priority[row["category"]], row["pr"]))
    return result


def _work_item_index(work_items):
    """Return (by_slug, by_link) indexes from work_items or the live work/ dir."""
    if work_items is _UNSET:
        by_slug, by_link = {}, {}
        if not os.path.isdir(WORK):
            return by_slug, by_link
        for name in sorted(os.listdir(WORK)):
            if not name.endswith(".json"):
                continue
            try:
                with open(os.path.join(WORK, name), encoding="utf-8") as fh:
                    item = json.load(fh)
            except (OSError, ValueError):
                continue
            if not isinstance(item, dict):
                continue
            slug = name[:-5]
            by_slug[slug] = item
            link = _normalized_link(item.get("link"))
            if link:
                by_link.setdefault(link, item)
        return by_slug, by_link
    if work_items is None:
        return {}, {}
    if isinstance(work_items, tuple):
        return work_items
    return dict(work_items), {}


def _normalized_link(value):
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        from application_identity import normalize_posting_url
        return normalize_posting_url(text)
    except Exception:
        return text


def _work_item_for(pr, entry, by_slug, by_link):
    branch = str(pr.get("headRefName") or "")
    match = re.fullmatch(r"app/([A-Za-z0-9][A-Za-z0-9._-]*)", branch)
    if match:
        item = by_slug.get(match.group(1))
        if isinstance(item, dict):
            return item
    prov = entry.get("provenance") if isinstance(entry, dict) else None
    identity = str(prov.get("posting_identity") or "") if isinstance(prov, dict) else ""
    if identity.startswith("link:"):
        item = by_link.get(_normalized_link(identity[len("link:"):]))
        if isinstance(item, dict):
            return item
    audit = entry.get("audit") if isinstance(entry, dict) else None
    if isinstance(audit, dict):
        item = by_link.get(_normalized_link(audit.get("posting_url")))
        if isinstance(item, dict):
            return item
    return None


def _load_current_profile():
    """Load data/profile.yaml from origin/main (fallback HEAD, then disk)."""
    text = None
    for rev in ("origin/main", "HEAD"):
        try:
            proc = subprocess.run(
                ["git", "-C", REPO, "show", rev + ":data/profile.yaml"],
                capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            text = proc.stdout
            break
    if text is None:
        try:
            with open(os.path.join(REPO, "data", "profile.yaml"), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            return None
    try:
        module = _tailor_module()
        return module.parse_yaml_map(text)
    except Exception:
        return None


def _load_current_master_blob():
    """Return the current main master/resume.tex git blob, or None."""
    for rev in ("origin/main", "HEAD"):
        try:
            proc = subprocess.run(
                ["git", "-C", REPO, "rev-parse", rev + ":master/resume.tex"],
                capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    return None


def _tailor_module():
    path = os.path.join(SERVICE, "tailor.py")
    spec = importlib.util.spec_from_file_location("job_search_tailor_for_retailor", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"tailor module unavailable at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _contract_module():
    """Load the service's canonical review contract by its explicit file path."""
    path = os.path.join(SERVICE, "review_contract.py")
    spec = importlib.util.spec_from_file_location("job_search_review_contract", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"review contract unavailable at {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build():
    state, reviewed = load_state()
    live_prs = open_prs()
    live = {p["number"] for p in live_prs}
    cands, ghosts = [], []
    for key, entry in reviewed.items():
        if not isinstance(entry, dict):
            continue
        if entry.get("verdict") not in ("revise", "reject"):
            continue
        if entry.get("retails"):
            continue
        try:
            num = int(key)
        except ValueError:
            continue
        row = {"pr": num, "verdict": entry.get("verdict"),
               "top": str(entry.get("top", "")), "class": classify(entry.get("top", ""))}
        (cands if num in live else ghosts).append(row)
    cands.sort(key=lambda r: r["pr"])
    ghosts.sort(key=lambda r: r["pr"])
    review_candidates = select_review_candidates(
        reviewed, live_prs, current_master_blob=_load_current_master_blob())
    return state, cands, ghosts, review_candidates


def apply_ghosts(state, ghosts):
    import datetime as dt
    today = dt.date.today().isoformat()
    contract = _contract_module()
    n = 0
    with contract._locked(__import__("pathlib").Path(STATE)):
        try:
            with open(STATE, encoding="utf-8") as fh:
                latest = json.load(fh)
        except (ValueError, OSError) as exc:
            raise ValueError("review_state.json is corrupt; refusing ghost update") from exc
        reviewed = latest.get("reviewed") if isinstance(latest, dict) else None
        if not isinstance(reviewed, dict):
            raise ValueError("review_state.json has no reviewed map; refusing ghost update")
        for row in ghosts:
            key = str(row["pr"])
            entry = reviewed.get(key)
            if not isinstance(entry, dict):
                continue
            entry["verdict"] = "closed"
            entry["closed_on"] = today
            entry["close_reason"] = "PR no longer open"
            n += 1
        if n:
            contract._atomic_json(__import__("pathlib").Path(STATE), latest)
    return n


def main():
    as_json = "--json" in sys.argv
    do_apply = "--apply-ghosts" in sys.argv
    state, cands, ghosts, review_candidates = build()

    applied = apply_ghosts(state, ghosts) if do_apply else 0

    if as_json:
        print(json.dumps({"candidates": cands, "ghosts": ghosts,
                          "review_candidates": review_candidates,
                          "ghosts_closed": applied}, indent=1))
        return

    buckets = {"ELIGIBILITY": [], "CONTENT": [], "UNSURE": []}
    for row in cands:
        buckets[row["class"]].append(row)

    print("open-app candidates: %d   ghosts: %d%s"
          % (len(cands), len(ghosts), "  (closed %d)" % applied if applied else ""))
    if review_candidates:
        print("\n== REVIEW NEXT (%d)" % len(review_candidates))
        for row in review_candidates[:40]:
            extra = " [%s]" % row["reason"] if row.get("reason") else ""
            print("  PR %-4d %-16s %s%s" % (row["pr"], row["category"],
                                            row["head_sha"][:12], extra))
    for name in ("ELIGIBILITY", "CONTENT", "UNSURE"):
        rows = buckets[name]
        print("\n== %s (%d)" % (name, len(rows)))
        for row in rows[:30]:
            print("  PR %-4d %-7s %s" % (row["pr"], row["verdict"], row["top"][:100]))
        if len(rows) > 30:
            print("  ... +%d more" % (len(rows) - 30))
    if ghosts:
        print("\n== GHOSTS (%d, PR not open)" % len(ghosts))
        for row in ghosts[:20]:
            print("  PR %-4d %s" % (row["pr"], row["top"][:90]))


if __name__ == "__main__":
    main()
