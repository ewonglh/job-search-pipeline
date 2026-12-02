#!/usr/bin/env python3
"""Private, cached-only job-search dashboard plus an explicit legacy collector.

The ordinary CLI and HTTP reader consume the shared, sanitized projection.
Rendering is deterministic for a fixed snapshot and as-of date. The optional
``--legacy-collect`` path retains the old source collector for migration use.

The output is one self-contained HTML document with inline CSS and SVG. No
browser-side source reads, network calls, framework, or state-changing control.

Usage:
  dashboard.py [--db PATH] [--out PATH] [--json]
  dashboard.py --legacy-collect [--repo DIR] [--out PATH] [--json]
"""
import argparse
import copy
import datetime as dt
import hashlib
import html
import importlib.util
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from urllib.parse import parse_qs, urlencode, urlsplit

import summary as s
from config import default_repo_dir, default_runtime_path, path_setting
import dashboard_shell
import application_explorer as explorer

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = path_setting("JOBSEARCH_REPO", default_repo_dir())
OUT_PATH = path_setting("JOBSEARCH_DASHBOARD_OUT",
                        default_runtime_path(os.path.join("dashboard", "index.html")))
QUEUE_CMD = ["python3", os.path.join(HERE, "queue.py"), "list", "--json"]
RECORDED_DATE_COLUMN_LABEL = "Recorded"
RECORDED_DATE_COLUMN_INFO = (
    "Dates are recorded application dates, not confirmed submissions.")

# Kanban columns, in fixed display order (summary.ORDER).
COLUMNS = list(s.ORDER)

# Queue statuses that mean the item was already submitted; anything else
# (queued / in_progress / failed) stays on Tailored until the tracker advances.
QUEUE_SUBMITTED = "submitted"

def _build_detail_status_labels():
    import projection

    queue_path = os.path.join(os.path.dirname(__file__), "queue.py")
    queue_spec = importlib.util.spec_from_file_location(
        "_dashboard_queue_status_contract", queue_path)
    queue_contract = importlib.util.module_from_spec(queue_spec)
    queue_spec.loader.exec_module(queue_contract)

    stage_copy = {
        "Found": ("Found", "The tracker records this application as found; no submission is implied."),
        "Tailored": ("Tailored", "The tracker records this application as tailored; no submission is implied."),
        "Applied": ("Applied", "The tracker marks this application Applied; that does not confirm a submission."),
        "Callback": ("Callback", "The tracker records Callback as the current stage."),
        "OA": ("OA", "The tracker records OA as the current stage."),
        "Interview": ("Interview", "The tracker records Interview as the current stage."),
        "Accepted": ("Accepted", "The tracker records Accepted as the current stage."),
        "Rejected": ("Rejected", "The tracker records Rejected as the current stage."),
        "Unknown / unmatched": ("Stage unknown", "No recognised hiring stage is recorded for this application."),
    }
    unknown = stage_copy["Unknown / unmatched"]
    labels = {}
    for stage in s.ORDER:
        labels[("stage", stage.casefold())] = stage_copy.get(stage, unknown)
    labels[("stage", "unknown / unmatched")] = unknown

    tracker_codes = set(projection.TRACKER_STATUS_VALUES) | set(s.STATUS_ALIASES)
    tracker_codes.update(str(value).casefold() for value in s.STATUS_ALIASES.values())
    for code in tracker_codes:
        stage = s.canonical_stage(code)
        labels[("tracker", str(code).casefold())] = stage_copy.get(stage, unknown)

    queue_copy = {
        "queued": ("Queued", "The queue records this item as ready; no attempt is recorded."),
        "in_progress": ("In progress", "An automated attempt has started; its outcome is not recorded yet."),
        "submitted": ("Queue records submitted", "The queue records a submitted outcome for this attempt."),
        "failed": ("Failed", "The queue records a failed attempt; the tracked hiring stage may be unchanged."),
        "outcome_unknown": ("Outcome unverified", "An automated attempt started, but no confirmation was recorded, so it may or may not have been sent."),
        "blocked": ("Blocked", "The attempt stopped at a form question or check that needs you; no submission is implied."),
        "skipped": ("Skipped", "The queue records this item as skipped; no submission is implied."),
    }
    for code in queue_contract.STATUSES:
        labels[("queue", code)] = queue_copy[code]

    attempt_copy = {
        "authorized": ("Attempt authorised", "An attempt was authorised, but this state does not confirm it was sent."),
        "submitted": ("Attempt marked submitted", "The attempt state is marked submitted."),
        "outcome_unknown": queue_copy["outcome_unknown"],
        "failed": ("Attempt marked failed", "The attempt state is marked failed."),
        "blocked": queue_copy["blocked"],
    }
    for code in projection.QUEUE_ENUMS.get("attempt_state", set()):
        labels[("attempt_state", code)] = attempt_copy[code]
    return labels


APPLICATION_DETAIL_STATUS_LABELS = _build_detail_status_labels()


def _detail_status_entry(field, code):
    if isinstance(code, str):
        entry = APPLICATION_DETAIL_STATUS_LABELS.get((field, code.strip().casefold()))
        if entry:
            return entry
    return APPLICATION_DETAIL_STATUS_LABELS[("stage", "unknown / unmatched")]


SOURCE_MIN = 3   # sources with fewer postings collapse into "Other"
OTHER = "Other"
RUNS_PAGE_SIZE = 20
RUNS_MAX_PAGE = 50

# Named SVG colours (avoid the '#' in the inline HTML doc; fill via attribute).
FLOW_COLORS = ["#4c78a8", "#f58518", "#54a24b", "#e45756", "#72b7b2",
               "#b279a2", "#eeca3b", "#9d755d", "#bab0ac"]


# ---------------------------------------------------------------- queue input
def load_queue(cmd=None, log=lambda *a: None):
    """Drain-queue items from ``queue.py list --json``, or ``[]`` on failure.

    Any failure (missing script, non-zero exit, timeout, bad JSON) degrades to
    an empty list so the board still renders; the reason goes to ``log``.
    """
    argv = list(cmd if cmd is not None else QUEUE_CMD)
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001 - missing python/queue.py is expected
        log(f"dashboard: queue check failed: {exc}")
        return []
    if proc.returncode != 0:
        log(f"dashboard: queue check failed: {proc.stderr.strip() or proc.returncode}")
        return []
    try:
        items = json.loads(proc.stdout or "[]")
    except ValueError:
        log("dashboard: queue check returned invalid JSON")
        return []
    return [it for it in items if isinstance(it, dict)]


# ---------------------------------------------------------------- date / age
def card_age(card, today):
    """Return elapsed days and their actual date basis; never imply a stage age."""
    for key in ("stage_since", "applied_date", "enqueued_at", "added"):
        d = s.parse_date(card.get(key))
        if d is not None:
            return max(0, (today - d).days), key
    return None, None


def card_pr_number(card):
    """PR number as an int, or None (accepts a URL in ``pr``/``pr_number``)."""
    for key in ("pr_number", "pr"):
        v = card.get(key)
        if v is None:
            continue
        v = str(v).strip()
        if not v:
            continue
        if v.isdigit():
            return int(v)
        tail = v.rstrip("/").rsplit("/", 1)[-1]
        if tail.isdigit():
            return int(tail)
    return None


def card_pr_url(card):
    """Canonical PR URL: the tracker/queue ``pr`` field, else number-derived."""
    v = str(card.get("pr") or "").strip()
    if v.startswith("http"):
        return v
    num = card_pr_number(card)
    if num is not None:
        return f"https://github.com/{s.GH_REPO_DEFAULT}/pull/{num}"
    return None


# ---------------------------------------------------------------- board build
def _card(status, company, role, date_key=None, date_val=None, pr=None, today=None,
          stage_since=None):
    card = {
        "company": s.norm_text(company) or "?",
        "role": s.norm_text(role) or "?",
        "status": status,
        "applied_date": date_val if date_key == "applied_date" else None,
        "enqueued_at": date_val if date_key == "enqueued_at" else None,
        "added": date_val if date_key == "added" else None,
        "stage_since": stage_since,
        "pr": pr,
    }
    days, src = card_age(card, today) if today is not None else (None, None)
    card["days"] = days
    card["age_from"] = src
    return card


def build_board(apps, postings, prs, queue, today, links=None):
    """Compose the six kanban columns as lists of cards.

    * tailors   -- ``effective_tailor_prs`` (open PRs not yet in the tracker)
    * queue     -- queue items keyed by work slug / PR number (submission data)
    * Tailored  -- tracker entries bucketed Tailored + each effective open PR
    * Found     -- postings with no tracker entry and no open tailor PR
    * other     -- tracker rows in Applied/Interview/Offer/Rejected
    """
    apps = [a for a in apps if isinstance(a, dict)]
    postings = [p for p in postings if isinstance(p, dict)]

    # ``tracked_links`` is the tracker's own link set; ``links`` stays the
    # caller's out-dict for posting-link -> column (do not shadow it, or the
    # sankey loses every Found/Tailored posting).
    tracked_links, names = s.tracker_keys(apps)
    tracker_slugs = {s.work_slug(a) for a in apps}
    legacy_tracker_slugs = {s._legacy_work_slug(a) for a in apps}
    tracker_pr_nums = s.tracker_pr_numbers(apps)
    tailor_prs = s.effective_tailor_prs(prs, apps) if prs is not None else []
    pr_nums = {p.get("number") for p in tailor_prs}
    pr_links, pr_slugs = set(), set()
    for p in tailor_prs:
        pr_links |= s.pr_body_links(p)
        pr_slugs.add(s.pr_branch_slug(p))

    def best_queue(app):
        """Queue item for a tracker/PR app: work-slug first, then PR number."""
        if not queue:
            return None
        num = card_pr_number(app)
        if num is not None:
            for it in queue:
                if it.get("pr_number") == num:
                    return it
        slug = s.work_slug(app)
        for it in queue:
            if (s.work_slug(it) == slug or s.pr_branch_slug(it) == slug
                    or not s.posting_keys(it) and s._legacy_work_slug(it) == s._legacy_work_slug(app)):
                return it
        return None

    board = {k: [] for k in COLUMNS}
    card_links = {}   # normalised posting link -> column, for the sankey join

    def pr_for_posting(posting):
        """The open tailor PR covering this posting, as a URL (or None)."""
        for pr in tailor_prs:
            if s.posting_pr_matched(posting, s.pr_body_links(pr), {s.pr_branch_slug(pr)}):
                num = pr.get("number")
                repo = s.GH_REPO_DEFAULT
                return f"https://github.com/{repo}/pull/{num}"
        return None

    def place(posting, status, date_val, pr=None):
        """Add a posting-derived card and remember its link for the sankey."""
        board[status].append(_card(status, posting.get("company"),
                                   posting.get("role"), "added", date_val,
                                   pr, today))
        key = s.normalize_url(posting.get("link", ""))
        if key:
            card_links[key] = status

    # Unfinished queue items (merged tailor PR, submission pending/failed) are
    # tailored work in flight: their postings must leave Found and show as
    # Tailored cards with the queue state. Keyed by PR number and work slug.
    q_unfinished = [q for q in (queue or [])
                    if isinstance(q, dict)
                    and str(q.get("status", "")) in ("queued", "in_progress", "failed")]
    q_pr_nums = {q.get("pr_number") for q in q_unfinished}
    q_slugs = {s.pr_branch_slug(q) for q in q_unfinished
               if s.pr_branch_slug(q).startswith("app/")}
    q_links = {s.normalize_url(str(q.get("link") or ""))
               for q in q_unfinished if q.get("link")}

    def queue_in_flight(q):
        """True when this queue item is represented by an open PR or a
        tracker entry -- a queue-derived card would then be a duplicate."""
        if prs is not None and q.get("pr_number") in pr_nums:
            return True
        if q.get("pr_number") in tracker_pr_nums:
            return True
        if s.work_slug(q) in tracker_slugs:
            return True
        if not s.posting_keys(q) and s._legacy_work_slug(q) in legacy_tracker_slugs:
            return True
        slug = s.pr_branch_slug(q)
        if slug and slug in tracker_slugs:
            return True
        link = s.normalize_url(str(q.get("link") or ""))
        return bool(link and link in tracked_links)

    # Queue items still in flight get a Tailored card only when they are not
    # already shown via an open tailor PR or a tracker entry.
    for q in q_unfinished:
        if queue_in_flight(q):
            continue
        note = {"failed": "blocked on submission",
                "in_progress": "submitting"}.get(str(q.get("status")),
                                                 "awaiting submission")
        board["Tailored"].append(_card(
            "Tailored", q.get("company"),
            f"{s.norm_text(q.get('role', '')) or '?'} ({note})",
            "added", str(q.get("enqueued_at") or "")[:10],
            str(q.get("pr") or "") or None, today))

    # Found: postings neither tracked, nor PR-covered, nor queue-unfinished.
    for p in postings:
        if s.is_tracked(p, tracked_links, names):
            continue
        if prs is not None and s.posting_pr_matched(p, pr_links, pr_slugs):
            continue
        plink = s.normalize_url(str(p.get("link") or ""))
        if plink and plink in q_links:
            continue
        if s.work_slug(p) in q_slugs:
            continue
        place(p, "Found", p.get("added"))

    # Postings an open tailor PR covers (matched by body link or work slug).
    for p in postings:
        if s.is_tracked(p, tracked_links, names):
            continue
        if prs is not None and s.posting_pr_matched(p, pr_links, pr_slugs):
            place(p, "Tailored", p.get("added"), pr_for_posting(p))

    # Postings already in the tracker: record the link join for the sankey
    # only — the tracker loop below adds each tracked row exactly once, so
    # adding a posting-level card here would double-count it.
    for p in postings:
        key = s.normalize_url(p.get("link", ""))
        if not key or key not in tracked_links:
            continue
        for a in apps:
            if s.normalize_url(a.get("link", "")) == key:
                bucket = s.row_stage(a)
                if bucket:
                    card_links[key] = bucket
                break

    # Tailored + submitted statuses from the tracker.
    for a in apps:
        bucket = s.row_stage(a)
        if not bucket:
            continue
        q = best_queue(a)
        card = _card(bucket, a.get("company"), a.get("role"),
                     "applied_date", a.get("applied_date"),
                     card_pr_url(a), today, stage_since=a.get("stage_since"))
        if bucket == "Tailored":
            if q and q.get("enqueued_at") and not card["applied_date"]:
                card["enqueued_at"] = q["enqueued_at"]
                card["days"], card["age_from"] = card_age(card, today)
            if not card["pr"] and q:
                card["pr"] = card_pr_url(q)
            if q and q.get("status") == QUEUE_SUBMITTED and not card["applied_date"]:
                card["enqueued_at"] = q.get("submitted_at") or card["enqueued_at"]
                card["days"], card["age_from"] = card_age(card, today)
            # Tracker-Tailored entries always belong on the board, with or
            # without a PR link / queue item (summary.py counts them too).
            board["Tailored"].append(card)
            cl = s.normalize_url(a.get("link", ""))
            if cl:
                card_links[cl] = "Tailored"
        else:
            board[bucket].append(card)
            cl = s.normalize_url(a.get("link", ""))
            if cl:
                card_links[cl] = bucket

    # Tailored: one card per effective open tailor PR that matched no untracked
    # posting — those PRs' postings no longer exist in postings.json (purged or
    # re-keyed), so the PR card is the only trace of that tailored CV. PRs
    # whose posting IS on the board are already represented by it.
    for pr in tailor_prs:
        one_links = s.pr_body_links(pr)
        one_slug = {s.pr_branch_slug(pr)}
        if any(s.posting_pr_matched(p, one_links, one_slug) for p in postings
               if isinstance(p, dict) and not s.is_tracked(p, tracked_links, names)):
            continue
        num = pr.get("number")
        url = f"https://github.com/{s.GH_REPO_DEFAULT}/pull/{num}"
        work = str(pr.get("title") or "")
        work = work.split(": tailored", 1)[0]
        work = work[work.find("(") + 1:work.rfind(")")] if "(" in work else ""
        board["Tailored"].append(_card("Tailored", work or "tailored CV",
                                       "tailored CV (posting gone)",
                                       None, None, url, today))

    for col in board:
        board[col].sort(key=lambda c: (c.get("days") is None, -(c.get("days") or 0),
                                       c["company"].lower(), c["role"].lower()))
    if links is not None:
        links.update(card_links)
    return board


# ---------------------------------------------------------------- sankey
def bucket_sources(postings, min_count=SOURCE_MIN):
    """Left-side sankey buckets: a source, or "Other" when it has < min_count."""
    counts = {}
    for p in postings:
        if not isinstance(p, dict):
            continue
        src = s.norm_text(p.get("source")) or "Unknown"
        counts[src] = counts.get(src, 0) + 1
    out = {}
    for p in postings:
        if not isinstance(p, dict):
            continue
        src = s.norm_text(p.get("source")) or "Unknown"
        out.setdefault(OTHER if counts[src] < min_count else src, 0)
        out[OTHER if counts[src] < min_count else src] += 1
    return out


def build_sankey(postings, board, min_count=SOURCE_MIN, status_of=None):
    """Flows from posting source -> current status bucket, with counts.

    Each posting contributes 1. ``status_of`` maps a normalised posting link to
    its kanban column (built by :func:`build_board`); linked cards map directly.
    Only the real source (not a collapsed bucket) is deterministic here.
    """
    status_of = dict(status_of or {})
    for col, cards in board.items():
        for c in cards:
            if c.get("link"):
                status_of.setdefault(s.normalize_url(c["link"]), col)
    sources = {}
    flows = {}
    for p in postings:
        if not isinstance(p, dict):
            continue
        src = s.norm_text(p.get("source")) or "Unknown"
        key = s.normalize_url(p.get("link", ""))
        status = status_of.get(key, "Unknown/unmatched")
        sources[src] = sources.get(src, 0) + 1
        flows[(src, status)] = flows.get((src, status), 0) + 1
    # Collapse sources with < min_count postings into a single "Other" band,
    # moving (not copying) their flow weight so totals stay == len(postings).
    major = sorted({k[0] for k in flows if sources.get(k[0], 0) >= min_count})
    collapsed = {}      # status -> n for all minor sources
    kept = {}           # flows for major sources only
    for (src, status), n in flows.items():
        if src in major:
            kept[(src, status)] = n
        else:
            collapsed[status] = collapsed.get(status, 0) + n
    for status, n in collapsed.items():
        kept[(OTHER, status)] = kept.get((OTHER, status), 0) + n
    flows = kept
    left = major + ([OTHER] if collapsed else [])
    left = [n for n in left if any((n, c) in flows for c in COLUMNS + ["Unknown/unmatched"])]
    right = [c for c in COLUMNS + ["Unknown/unmatched"] if any((n, c) in flows for n in left)]
    return {"left": left, "right": right,
            "flows": [{"from": a, "to": b, "count": n}
                      for (a, b), n in sorted(flows.items()) if n]}


# ---------------------------------------------------------------- svg
def _layout(counts, gap, pad, min_band):
    n = max(1, len(counts))
    total = sum(counts.values()) or 1
    avail = min_band * n + gap * (n - 1)
    space = max(avail, 160)
    scale = (space - gap * (n - 1)) / total
    ys, y = {}, pad
    for name in counts:
        h = max(4, counts[name] * scale)
        ys[name] = (y, h)
        y += h + gap
    return ys, y


def render_sankey_svg(sankey, width=860, pad=8):
    """Hand-rolled inline-SVG sankey. Returns (svg_string, height)."""
    flows = sankey["flows"]
    if not flows:
        return ("<svg class='sankey' viewBox='0 0 860 60' role='img' "
                "aria-label='no postings'>"
                "<text x='12' y='34'>No postings to chart.</text></svg>", 60)
    lc, rc = {}, {}
    for f in flows:
        lc[f["from"]] = lc.get(f["from"], 0) + f["count"]
        rc[f["to"]] = rc.get(f["to"], 0) + f["count"]
    ly, lh = _layout(lc, gap=10, pad=pad, min_band=14)
    ry, rh = _layout(rc, gap=10, pad=pad, min_band=14)
    height = int(max(lh, rh) + pad * 2)
    lx, rx, nw = 8, width - 8, 12
    colors = {n: FLOW_COLORS[i % len(FLOW_COLORS)] for i, n in enumerate(lc)}
    off_l = {n: ly[n][0] for n in lc}
    off_r = {n: ry[n][0] for n in rc}
    total = sum(lc.values()) or 1
    scale_l = (max(1, lh - 10 * (len(lc) - 1)) / total) if len(lc) > 1 else 0
    scale_l = scale_l or (lc and (lh / total)) or 1
    total_r = sum(rc.values()) or 1
    scale_r = (rh / total_r) if len(rc) == 1 else \
        ((max(1, rh - 10 * (len(rc) - 1))) / total_r)
    parts = [f"<svg class='sankey' viewBox='0 0 {width} {height}' role='img' "
             f"aria-label='posting source to status flows'>"]
    for f in sorted(flows, key=lambda f: (ly[f["from"]][0], ry[f["to"]][0])):
        h = max(1.5, f["count"] * ((lh / total) if len(lc) == 1 else scale_l))
        y1 = off_l[f["from"]]
        y2 = off_r[f["to"]]
        off_l[f["from"]] += h
        off_r[f["to"]] += h
        x1, x2 = lx + nw, rx - nw
        cx = (x1 + x2) / 2
        col = colors.get(f["from"], FLOW_COLORS[0])
        parts.append(
            f"<path d='M{x1:.1f},{y1:.1f} C{cx:.1f},{y1:.1f} {cx:.1f},{y2:.1f} "
            f"{x2:.1f},{y2:.1f} L{x2:.1f},{y2 + h:.1f} C{cx:.1f},{y2 + h:.1f} "
            f"{cx:.1f},{y1 + h:.1f} {x1:.1f},{y1 + h:.1f} Z' "
            f"fill='{col}' fill-opacity='0.55' stroke='{col}' stroke-width='.4'>"
            f"<title>{html.escape(f['from'])} \u2192 {html.escape(f['to'])}: "
            f"{f['count']}</title></path>")
        parts.append(f"<text x='{(x1 + x2) / 2:.1f}' y='{(y1 + y2) / 2 - 1:.1f}' "
                     f"font-size='10' fill='currentColor' text-anchor='middle'>"
                     f"{f['count']}</text>")
    for name, (y, h) in ly.items():
        parts.append(f"<rect x='{lx}' y='{y:.1f}' width='{nw}' height='{h:.1f}' "
                     f"fill='{colors[name]}'/>")
        parts.append(f"<text x='{lx + nw + 6}' y='{y + h / 2 + 4:.1f}' font-size='12' "
                     f"fill='currentColor'>{html.escape(name)}"
                     f"<tspan font-size='10' opacity='.75'> ({lc[name]})</tspan></text>")
    for name, (y, h) in ry.items():
        col = FLOW_COLORS[[*rc].index(name) % len(FLOW_COLORS)]
        parts.append(f"<rect x='{rx - nw}' y='{y:.1f}' width='{nw}' height='{h:.1f}' "
                     f"fill='{col}'/>")
        parts.append(f"<text x='{rx - nw - 6}' y='{y + h / 2 + 4:.1f}' font-size='12' "
                     f"fill='currentColor' text-anchor='end'>{html.escape(name)}"
                     f"<tspan font-size='10' opacity='.75'> ({rc[name]})</tspan></text>")
    parts.append("</svg>")
    return "".join(parts), height


# ---------------------------------------------------------------- html
CSS = """
:root{color-scheme:dark light}
*{box-sizing:border-box}
body{margin:0;font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
background:#0f1115;color:#e6e6e6}
header{padding:18px 20px 8px}
h1{margin:0 0 4px;font-size:20px}
h2{margin:26px 20px 10px;font-size:16px;color:#cdd3db}
.meta{color:#8b949e;font-size:12px}
.board{display:flex;gap:12px;padding:8px 20px 4px;align-items:flex-start;overflow-x:auto}
.col{background:#161b22;border:1px solid #232a33;border-radius:10px;min-width:210px;flex:1 1 210px}
.col h3{margin:0;padding:10px 12px;font-size:13px;border-bottom:1px solid #232a33;display:flex;justify-content:space-between}
.count{color:#8b949e;font-variant-numeric:tabular-nums}
.cards{list-style:none;margin:0;padding:8px;display:flex;flex-direction:column;gap:8px;max-height:62vh;overflow:auto}
.card{background:#1e242d;border:1px solid #2b333d;border-radius:8px;padding:8px 10px}
.card .co{font-weight:600}
.card .ro{color:#b8c0ca;font-size:12px;margin-top:1px}
.card .foot{display:flex;justify-content:space-between;gap:6px;margin-top:6px;color:#8b949e;font-size:11px}
.card a{color:#6ea8fe;text-decoration:none}
.card a:hover{text-decoration:underline}
.empty{color:#5a626c;font-size:12px;padding:6px 4px}
.sankey{display:block;width:100%;height:auto;padding:0 20px 20px;color:#e6e6e6}
svg.sankey text{font-family:inherit}
footer{color:#6b7280;font-size:11px;padding:10px 20px 30px}
@media (prefers-color-scheme:light){
body{background:#f6f8fa;color:#1f2328}
.col{background:#fff;border-color:#d0d7de}.col h3{border-color:#d0d7de}
.card{background:#f6f8fa;border-color:#d8dee4}.card .ro{color:#57606a}
.card .foot,.meta,.count,.empty{color:#6e7781}
h2{color:#424a53}.sankey{color:#1f2328}
}
"""


def render_html(data, generated=None):
    """Full self-contained HTML document for the computed board+sankey."""
    board, sankey = data["board"], data["sankey"]
    counts = data["counts"]
    cards_total = sum(counts.values())
    gen = generated or dt.datetime.now().isoformat(timespec="seconds")
    out = ["<!doctype html><html lang='en'><head><meta charset='utf-8'>",
           "<meta name='viewport' content='width=device-width,initial-scale=1'>",
           "<title>Job search dashboard</title>", f"<style>{CSS}</style></head><body>",
           "<header><h1>Job search dashboard</h1>",
            f"<div class='meta'>Generated {html.escape(gen)} \u00b7 {cards_total} "
           f"cards \u00b7 {sum(f['count'] for f in sankey['flows'])} postings sourced</div>",
           "</header>", "<section class='board'>"]
    for col in COLUMNS:
        cards = board.get(col, [])
        out.append(f"<div class='col'><h3><span>{col}</span>"
                   f"<span class='count'>{len(cards)}</span></h3><ul class='cards'>")
        if not cards:
            out.append("<li class='empty'>none</li>")
        for c in cards:
            out.append("<li class='card'>")
            out.append(f"<div class='co'>{html.escape(c['company'])}</div>")
            out.append(f"<div class='ro'>{html.escape(c['role'])}</div>")
            day = _age_label(c)
            href = _safe_http_url(c.get("pr"))
            pr = (f"<a href='{html.escape(href, quote=True)}' rel='noreferrer'>PR</a>"
                  if href else "")
            out.append(f"<div class='foot'><span>{html.escape(day)}</span>{pr}</div>")
            out.append("</li>")
        out.append("</ul></div>")
    out.append("</section>")
    out.append("<h2>Sankey \u2014 posting source \u2192 current status</h2>")
    svg, _h = render_sankey_svg(sankey)
    out.append(svg)
    out.append("<footer>Private local dashboard \u00b7 read-only sanitized projection</footer>")
    out.append("<script type='application/json' id='dashboard-state'>"
               + _safe_json_for_script({"date": data.get("date"),
                                        "counts": data.get("counts", {})})
               + "</script></body></html>")
    return "".join(out)


# ---------------------------------------------------------------- compute
def build_data(repo_dir=REPO_DIR, queue_cmd=None, log=lambda *a: None,
               today=None, prs="live"):
    """Compute the board + sankey data object. ``prs`` may be injected for tests."""
    apps, postings = s.load_inputs(repo_dir, log=log)
    if prs == "live":
        prs = s.fetch_open_tailor_prs(log=log)
        if prs is None:
            log("dashboard: tailor-PR check unavailable; Found may over-count")
    queue = load_queue(queue_cmd, log=log)
    if not queue:
        log("dashboard: no queue data; Tailored cards lack submission dates")
    today = today or s.sgt_today()
    card_links = {}
    board = build_board(apps, postings, prs, queue, today, links=card_links)
    counts = {k: len(v) for k, v in board.items()}
    return {
        "generated": dt.datetime.now().isoformat(timespec="seconds"),
        "date": today.isoformat(),
        "counts": counts,
        "board": board,
        "sankey": build_sankey(postings, board, status_of=card_links),
        "degraded": {"gh": prs is None, "queue": not queue},
    }


APPLICATION_STATUS_ORDER = (
    "Found", "Tailored", "Applied", "Callback", "OA", "Interview",
    "Accepted", "Rejected", "Unknown / unmatched",
)
SOURCE_COLORS = ("#2563eb", "#c2410c", "#0f766e", "#7c3aed", "#b42318",
                 "#0e7490", "#475569", "#a16207")

DASHBOARD_CSS = r"""
:root {
  color-scheme: light dark;
  --bg: #f4f0e6; --surface: #fcf9f0; --surface-muted: #eae4d6;
  --text: #211f19; --muted: #61594d; --border: #d0c6b4;
  --primary: #37533f; --on-primary: #fff; --success: #375f44; --warning: #6b5130;
  --danger: #a52f22; --focus: #37533f; --plot: #56775d;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #191813; --surface: #231f18; --surface-muted: #302a20;
    --text: #f7efdf; --muted: #c7bda9; --border: #52493a;
    --primary: #b4d2b5; --on-primary: #1b211a; --success: #b4d2b5; --warning: #e0c496;
    --danger: #ff9c88; --focus: #b4d2b5; --plot: #9dbca1;
  }
}
* { box-sizing: border-box; }
html { scroll-behavior: auto; }
body {
  margin: 0; background: var(--bg); color: var(--text);
  font: 16px/1.5 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
}
::selection { background: var(--surface-muted); color: var(--primary); }
a { color: var(--primary); text-decoration-thickness: .08em; text-underline-offset: .16em; }
a:hover { text-decoration-thickness: .14em; }
a:focus-visible, summary:focus-visible, button:focus-visible, input:focus-visible, select:focus-visible {
  outline: 3px solid var(--focus); outline-offset: 3px; border-radius: 4px;
}
.skip { position: absolute; left: -9999px; top: 8px; z-index: 1; padding: 10px 14px; background: var(--surface); }
.skip:focus { left: 8px; }
.ui-icon { flex: none; display: inline-block; vertical-align: middle; }
.shell { width: min(100%, 1240px); margin-inline: auto; padding: 16px 16px 40px; }
.masthead { border-bottom: 2px solid var(--text); padding: 0 0 6px; }
.masthead-row { display: flex; align-items: baseline; flex-wrap: wrap; gap: 2px 20px; justify-content: space-between; }
.wordmark { font-size: 1.3rem; letter-spacing: -.03em; font-weight: 800; color: var(--text); text-decoration: none; padding-block: 9px; }
.wordmark span { color: var(--danger); }
.wordmark:hover { text-decoration: underline; }
h1 { margin: 0 0 12px; font: 600 2.4rem/1.08 Fraunces, Georgia, serif; letter-spacing: -.035em; text-wrap: balance; }
h2 { margin: 0 0 12px; font-size: 1.45rem; line-height: 1.3; }
h3 { margin: 0 0 8px; font-size: 1.08rem; line-height: 1.35; }
p { margin: 8px 0; }
.masthead .provenance { margin-top: 0; font-size: .875rem; }
.masthead .provenance summary { display: flex; align-items: center; gap: 5px; color: var(--muted); }
.masthead .provenance summary::-webkit-details-marker { display: none; }
.masthead .provenance summary .ui-icon { width: 16px; height: 16px; }
.masthead .provenance summary:hover { color: var(--primary); }
.masthead .provenance[open] { flex-basis: 100%; }
.provenance dl { display: grid; grid-template-columns: minmax(0, 10rem) minmax(0, 1fr); gap: 4px 12px; margin: 8px 0; }
.provenance dl div { display: contents; }
.provenance dt { color: var(--muted); }
.provenance dd { margin: 0; overflow-wrap: anywhere; font: .9rem/1.5 ui-monospace, SFMono-Regular, Consolas, monospace; }
.workspace { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
.nav { --fade-left: 0px; --fade-right: 28px; position: relative; min-width: 0; padding: 4px 0; border-bottom: 1px solid var(--border); overflow-x: auto; overscroll-behavior-inline: contain; scrollbar-width: none; scroll-padding-inline: 32px; -webkit-mask-image: linear-gradient(90deg, transparent 0, #000 var(--fade-left), #000 calc(100% - var(--fade-right)), transparent 100%); mask-image: linear-gradient(90deg, transparent 0, #000 var(--fade-left), #000 calc(100% - var(--fade-right)), transparent 100%); }
.nav::-webkit-scrollbar { display: none; }
.nav[data-overflow-left='true'] { --fade-left: 28px; }
.nav[data-overflow-right='false'] { --fade-right: 0px; }
.nav ul { display: flex; flex-wrap: nowrap; width: max-content; min-width: 100%; gap: 4px; margin: 0; padding: 2px 20px 2px 4px; list-style: none; }
.nav li { min-width: 0; }
.nav a { display: flex; align-items: center; gap: 8px; min-width: max-content; min-height: 44px; padding: 6px 10px; border-radius: 3px; color: var(--text); font-size: .875rem; font-weight: 620; text-decoration: none; }
.nav a:hover { background: var(--surface-muted); }
.nav a:focus-visible { scroll-margin-inline: 0; }
.nav a[aria-current='page'] { background: var(--surface-muted); color: var(--primary); font-weight: 750; box-shadow: inset 0 -2px var(--primary); }
.view { padding: 26px 0 10px; scroll-margin-top: 12px; }
main { min-width: 0; padding-top: 12px; }
.intro { max-width: 72ch; color: var(--muted); margin: 0 0 16px; }
.metrics { display: grid; grid-template-columns: 1fr; gap: 12px; }
.metric, .panel, .application-card, .run-card, .cohort {
  border: 1px solid var(--border); border-radius: 8px; background: var(--surface);
}
.metric { padding: 14px; }
.metric-label { display: block; font-size: .9rem; color: var(--muted); font-weight: 600; }
.metric-value { display: block; margin-top: 4px; font-size: 1.45rem; line-height: 1.35; font-variant-numeric: tabular-nums; font-weight: 700; overflow-wrap: anywhere; }
.edition-status { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 4px 20px; padding-block: 10px; border-bottom: 1px solid var(--border); font-size: .875rem; }
.edition-status time { font-variant-numeric: tabular-nums; }
.edition-status > span { color: var(--muted); }
.edition-status a { display: inline-flex; align-items: center; min-height: 32px; gap: 8px; }
.edition-status a, .edition-checks a { font-weight: 650; text-decoration: none; }
.edition-status a:hover { color: var(--text); }
.edition-chevron { flex: none; inline-size: .42em; block-size: .42em; margin-inline-end: .2em; border-block-start: .12em solid; border-inline-end: .12em solid; transform: rotate(45deg); }
.edition-lead { padding-block: 22px 4px; }
.edition-headline { max-width: 28ch; margin: 0 0 10px; }
.edition-context { color: var(--muted); max-width: 52ch; }
.edition-brief { max-width: 72ch; }
.edition-grid { display: grid; gap: 22px; }
.edition-ready { max-width: 22rem; margin: 14px 0 0; padding: 12px 0; border-top: 1px solid var(--border); }
.edition-ready dd { margin: 4px 0 0; }
.snapshot-value { display: block; overflow-wrap: anywhere; }
.snapshot-value strong { display: block; font-size: 1.6rem; line-height: 1.2; font-variant-numeric: tabular-nums; letter-spacing: -.03em; }
.snapshot-value small { color: var(--muted); display: block; margin-top: 4px; font-size: .82rem; }
.snapshot-value.stale strong, .snapshot-value.unknown strong { color: var(--muted); }
.snapshot-value.unavailable strong { color: var(--danger); }
.application-tasks { margin-top: 12px; }
.application-tasks h2 { margin-bottom: 2px; font-size: 1.18rem; }
.task-count { margin: 2px 0 8px; color: var(--muted); font-size: .9rem; }
.application-task-list { margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--border); }
.application-task { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 8px 16px; padding: 10px 0; border-bottom: 1px solid var(--border); }
.task-identity { min-width: 0; }
.task-identity strong, .task-role, .task-reason { display: block; overflow-wrap: anywhere; }
.task-role { color: var(--text); font-size: .93rem; }
.task-reason { margin-top: 3px; color: var(--muted); font-size: .84rem; }
.task-link { display: inline-flex; min-height: 44px; align-items: center; padding: 0 8px; font-weight: 700; text-decoration: none; white-space: nowrap; }
.task-link:hover { color: var(--text); text-decoration: underline; }
.more-tasks { margin: 0; border-bottom: 1px solid var(--border); }
.more-tasks summary { min-height: 44px; padding-block: 10px; }
.unmatched-task { padding: 8px 0; color: var(--muted); border-top: 1px solid var(--border); }
.edition-progress { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px 20px; margin: 14px 0 0; padding-top: 10px; border-top: 2px solid var(--text); }
.edition-progress > div { min-width: 0; }
.edition-progress dt { color: var(--muted); font-size: .84rem; font-weight: 650; }
.edition-progress dd { margin: 2px 0 0; font-variant-numeric: tabular-nums; font-weight: 700; }
.edition-progress small { display: block; color: var(--muted); }
.edition-checks { align-self: start; padding: 18px 20px; background: var(--surface-muted); border-top: 2px solid var(--text); }
.edition-checks h2 { margin-bottom: 4px; font-size: 1.2rem; }
.edition-checks p { color: var(--muted); }
.edition-checks ul { padding: 0; margin: 0; list-style: none; }
.edition-checks li { border-top: 1px solid var(--border); }
.edition-checks li:first-child { border-top: 0; }
.edition-checks a { display: flex; align-items: center; justify-content: space-between; min-height: 44px; gap: 10px; padding-block: 4px; }
.edition-checks a:hover { background: var(--surface); }
.edition-checks a.unavailable { color: var(--danger); }
.edition-week .bar-chart { background: transparent; border: 0; border-top: 2px solid var(--text); border-radius: 0; padding: 14px 0 0; margin-top: 24px; }
.edition-week .caveat { margin-bottom: 0; }
.recent-applications { margin-top: 24px; }
.recent-applications h2 { margin-bottom: 8px; }
.recent-note { margin-bottom: 8px; }
.recent-list { margin: 0; padding: 0; list-style: none; border-top: 2px solid var(--text); }
.recent-list li { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; gap: 4px 16px; min-height: 54px; padding: 7px 0; border-bottom: 1px solid var(--border); }
.recent-identity { min-width: 0; }
.recent-identity a { color: var(--text); font-weight: 700; text-decoration: none; }
.recent-identity a:hover { color: var(--primary); text-decoration: underline; }
.recent-identity .role { display: block; }
.recent-date { white-space: nowrap; font-size: .9rem; font-variant-numeric: tabular-nums; }
.panel { margin-top: 16px; padding: 16px; }
.panel > .intro, .panel > .meta { max-width: 70ch; }
.source-ledger-head { display: none; }
.source-list { border-top: 2px solid var(--text); }
.source-row { min-width: 0; margin: 0; border-bottom: 1px solid var(--border); }
.source-row > summary { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 4px 16px; padding: 10px 12px; }
.source-row > summary:hover, .source-row[open], .source-row:target { background: var(--surface); }
.source-row > summary::-webkit-details-marker { display: none; }
.source-name { font-weight: 700; overflow-wrap: anywhere; }
.source-row .source-meta { grid-column: 1 / -1; font-weight: 400; }
.source-name::before { content: "+"; display: inline-block; width: 1.4em; color: var(--muted); }
.source-row[open] .source-name::before { content: "−"; }
.source-detail { max-width: 68ch; padding: 0 12px 12px; overflow-wrap: anywhere; }
.state { display: inline-flex; align-items: center; gap: 7px; font-size: .92rem; font-weight: 700; }
.state::before { content: ""; width: 9px; height: 9px; border-radius: 50%; background: currentColor; }
.fresh { color: var(--success); }
.stale { color: var(--warning); }
.unavailable { color: var(--danger); }
.unknown { color: var(--muted); }
.source-meta, .meta { color: var(--muted); font-size: .92rem; overflow-wrap: anywhere; }
.compact { margin: 0; white-space: pre-wrap; overflow-wrap: anywhere; font: .9rem/1.55 ui-monospace, SFMono-Regular, Consolas, monospace; }
.board { display: grid; grid-template-columns: 1fr; gap: 12px; }
.board-column { min-width: 0; padding: 13px; border: 1px solid var(--border); border-radius: 12px; background: var(--surface-muted); }
.board-column h3 { display: flex; justify-content: space-between; gap: 8px; }
.count { color: var(--muted); font-variant-numeric: tabular-nums; }
.application-list, .run-list { display: grid; gap: 10px; }
.application-card, .run-card { padding: 14px; min-width: 0; }
.explorer-views, .pagination, .explorer-filters { display: flex; flex-wrap: wrap; align-items: end; gap: 10px; margin: 12px 0; }
.result-toolbar { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 4px 12px; }
.result-toolbar > * { margin-block: 4px; }
.application-controls { margin-top: 0; }
.application-controls .explorer-filters { margin-block: 0 8px; padding: 12px 0; border-block: 1px solid var(--border); }
.application-controls label { min-width: 0; max-width: 100%; }
.application-controls .explorer-filters input[type='search'] { width: min(20rem, 75vw); }
.explorer-views a, .pagination a, .load-more, .detail-link, .explorer-filters button { min-height: 44px; display: inline-flex; align-items: center; padding: 8px 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); text-decoration: none; }
.explorer-views a:hover, .pagination a:hover, .load-more:hover, .detail-link:hover { background: var(--surface-muted); text-decoration: underline; }
.explorer-views a[aria-current='page'] { background: var(--primary); color: var(--on-primary); }
.explorer-filters label { display: grid; gap: 4px; font-weight: 600; }
.explorer-filters input, .explorer-filters select { min-height: 44px; max-width: 100%; padding: 8px; border: 1px solid var(--border); border-radius: 6px; font: inherit; }
.explorer-filters input[type='search'] { width: min(28rem, 80vw); }
.explorer-filters button { color: var(--text); font: inherit; cursor: pointer; }
.explorer-table table { table-layout: fixed; }
.explorer-table th, .explorer-table td { padding: 10px 12px; }
.explorer-table th:last-child, .explorer-table td:last-child { white-space: nowrap; }
.explorer-table th a { color: var(--text); text-decoration: none; }
.explorer-table th a:hover, .explorer-table .application-company a:hover { color: var(--primary); text-decoration: underline; }
.sort-indicator { display: inline-block; min-width: .8em; margin-left: 3px; font-variant-numeric: tabular-nums; }
.explorer-table tbody tr:hover { background: var(--surface); }
.explorer-table .application-company { display: block; font-weight: 700; overflow-wrap: anywhere; }
.explorer-table .application-company a, .card-title a { color: var(--text); text-decoration: none; }
.explorer-table .application-company a:hover, .card-title a:hover { color: var(--primary); text-decoration: underline; }
.explorer-table .role { font-size: .9rem; }
.stage-tag { display: inline-block; max-width: 100%; padding: 3px 8px; background: var(--surface-muted); border-radius: 3px; font-size: .84rem; font-weight: 650; white-space: normal; overflow-wrap: normal; }
.phone-cards { display: none; }
.result-count { color: var(--muted); }
.board { align-items: start; }
.board-column { align-self: start; }
.load-more { margin-top: 10px; }
.card-top { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; flex-wrap: wrap; }
.card-title { font-weight: 700; font-size: 1.02rem; overflow-wrap: anywhere; }
.card-title a, .run-card h3 a, th a, .chart-data td a { display: inline-flex; align-items: center; min-height: 24px; }
.application-detail-cue { display: none; }
.role { color: var(--muted); overflow-wrap: anywhere; }
.badge { display: inline-block; padding: 3px 9px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface-muted); font-size: .88rem; font-weight: 650; }
.details { margin-top: 8px; color: var(--muted); overflow-wrap: anywhere; }
.link-list { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin-top: 4px; }
.link-list a { display: inline-flex; align-items: center; min-height: 44px; padding: 6px 8px; border-radius: 6px; }
.timeline { margin: 12px 0 0; padding-left: 21px; }
.timeline li { margin: 4px 0; }
.empty { padding: 12px; color: var(--muted); border: 1px dashed var(--border); border-radius: 10px; }
.chart { margin-top: 16px; }
.chart svg { display: block; width: 100%; height: auto; color: var(--text); }
.chart text { fill: currentColor; font: 15px system-ui, sans-serif; }
.chart .flow { fill: none; stroke-linecap: round; opacity: .42; }
.chart .node { fill: var(--surface); stroke: var(--border); stroke-width: 1.5; }
.bar-chart { min-width: 0; }
.chart-bars { display: grid; grid-template-columns: repeat(var(--mobile-bins), minmax(0, 1fr)); gap: 12px 4px; margin-top: 16px; }
.trend-chart { display: block; width: 100%; height: auto; margin-top: 12px; color: var(--text); }
.trend-chart text { fill: currentColor; font: 12px system-ui, sans-serif; }
.trend-chart polyline { fill: none; stroke: var(--plot); stroke-width: 3; }
.trend-chart circle { fill: var(--plot); stroke: var(--surface); stroke-width: 2; }
.trend-chart a:focus circle { stroke: var(--focus); stroke-width: 4; }
.chart-track { display: grid; grid-template-rows: 1.35rem 3rem auto; gap: 3px; min-width: 0; text-align: center; color: var(--text); text-decoration: none; border-radius: 4px; }
a.chart-track:hover { background: var(--surface-muted); }
.chart-count { align-self: center; font: 700 .75rem/1.15 system-ui, sans-serif; font-variant-numeric: tabular-nums; white-space: nowrap; }
.chart-column { display: flex; min-width: 0; align-items: end; justify-content: center; border-bottom: 1px solid var(--border); }
.chart-fill { width: min(64%, 2rem); height: var(--bar-height); background: var(--plot); border-radius: 3px 3px 0 0; }
.chart-fill.partial { background: repeating-linear-gradient(135deg, var(--plot) 0 3px, var(--surface-muted) 3px 5px); }
.chart-label { font-size: .75rem; line-height: 1.25; font-variant-numeric: tabular-nums; }
.chart-label span { display: block; }
.industry-bar { display: block; height: 10px; margin-top: 4px; border-radius: 5px; background: var(--surface-muted); }
.industry-bar span { display: block; height: 100%; border-radius: inherit; background: var(--primary); }
.dimension-list .industry-row { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: center; gap: 4px 10px; }
.industry-row .industry-bar { grid-column: 1 / -1; }
.chart-data { margin-top: 12px; }
.chart-data table { font-size: .92rem; }
.chart-grid { display: grid; grid-template-columns: minmax(0, 1fr); align-items: start; gap: 12px; }
.chart-grid > .panel { margin-top: 0; }
.section-title { margin: 26px 0 10px; }
.range-form { display: flex; flex-wrap: wrap; align-items: end; gap: 10px; margin: 12px 0 18px; }
.range-form label { display: grid; gap: 4px; font-weight: 600; }
.range-form select, .range-form input, .range-form button { min-height: 44px; max-width: 100%; padding: 8px; border: 1px solid var(--border); border-radius: 6px; background: var(--surface); color: var(--text); font: inherit; }
.range-form input { width: 100%; min-width: 0; }
.range-form button, .explorer-filters button { background: var(--primary); border-color: var(--primary); color: var(--on-primary); cursor: pointer; font-weight: 650; padding-inline: 14px; }
.range-form button:hover, .explorer-filters button:hover { filter: brightness(.88); }
.range-options { display: flex; flex-wrap: wrap; align-items: center; gap: 4px; margin: 12px 0; }
.range-options a { display: inline-flex; min-height: 44px; align-items: center; padding: 4px 10px; border: 1px solid var(--border); border-radius: 5px; color: var(--text); text-decoration: none; }
.range-options a:hover { background: var(--surface-muted); }
.range-options a[aria-current='true'] { background: var(--primary); border-color: var(--primary); color: var(--on-primary); font-weight: 700; }
.report-disclosure { border-bottom: 1px solid var(--border); padding-bottom: 4px; }
.report-disclosure > summary { font-size: 1.06rem; }
.dimension-list { display: grid; gap: 6px; margin: 8px 0 0; padding: 0; list-style: none; }
.dimension-list li { display: flex; justify-content: space-between; gap: 12px; padding: 7px 0; border-bottom: 1px solid var(--border); }
.health-link { display: inline-flex; min-height: 44px; align-items: center; }
.data-table-wrap { width: 100%; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
th, td { padding: 9px 10px; border-bottom: 1px solid var(--border); text-align: left; vertical-align: top; }
th { font-size: .92rem; }
td { overflow-wrap: anywhere; }
caption { padding: 0 0 8px; text-align: left; font-weight: 700; }
.stage-table { max-width: 34rem; }
.stage-table th, .stage-table td { padding-inline: 6px; }
.stage-table .numeric { text-align: right; white-space: nowrap; }
.stage-table .share-plot { width: clamp(2.5rem, 18vw, 9rem); padding-inline: 6px; vertical-align: middle; }
.share-track { display: block; height: .375rem; border-radius: 3px; background: var(--surface-muted); }
.share-track span { display: block; width: var(--stage-share); height: 100%; border-radius: inherit; background: var(--plot); }
.cohorts, .quality-grid { display: grid; grid-template-columns: 1fr; gap: 12px; }
.cohort { padding: 16px; min-width: 0; }
.cohort h3 { font-size: 1.15rem; }
.key-value { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 5px 12px; margin: 10px 0; }
.key-value dt { color: var(--muted); overflow-wrap: anywhere; }
.key-value dd { margin: 0; text-align: right; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }
.quality-freshness { display: flex; flex-wrap: wrap; gap: 4px 16px; color: var(--muted); }
.review-comparison { max-width: 44rem; }
.review-comparison th, .review-comparison td { padding: 10px 12px; }
.review-comparison th:first-child { width: 45%; }
.review-comparison .numeric { text-align: right; white-space: nowrap; }
.decision-rate { display: block; color: var(--muted); white-space: nowrap; }
.quality-section { margin-top: 24px; }
.quality-section h2 { margin-bottom: 8px; }
.reason-list { display: flex; flex-wrap: wrap; gap: 8px; padding: 0; list-style: none; }
.reason-list li { padding: 5px 9px; border: 1px solid var(--border); border-radius: 8px; overflow-wrap: anywhere; }
details { margin-top: 10px; }
summary { min-height: 44px; display: list-item; padding: 10px 0; cursor: pointer; font-weight: 650; }
.caveat { color: var(--muted); font-size: .94rem; }
footer { margin-top: 32px; padding-top: 14px; border-top: 1px solid var(--border); color: var(--muted); font-size: .92rem; }
@media (min-width: 48rem) {
  .nav::before, .nav::after { display: none; }
  .shell { padding: 28px 24px 56px; }
  .metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .source-row > summary { grid-template-columns: minmax(0, 1fr) 9rem minmax(0, 1fr); }
  .source-row .source-meta { grid-column: auto; }
  .source-ledger-head { display: grid; grid-template-columns: minmax(0, 1fr) 9rem minmax(0, 1fr); gap: 4px 16px; padding: 6px 12px; color: var(--muted); font-size: .82rem; font-weight: 700; }
  .board { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .cohorts, .quality-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .chart-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .nav ul { gap: 4px; }
  .edition-grid { grid-template-columns: minmax(0, 1fr) minmax(15rem, .45fr); }
  .edition-checks { margin-top: 25px; }
  .status-summary { max-width: 70rem; }
}
@container (min-width: 26rem) {
  .chart-bars { grid-template-columns: repeat(var(--bins), minmax(0, 1fr)); }
  .chart-track { grid-template-rows: 1.35rem 5rem auto; }
}
@container (max-width: 25.999rem) {
  .trend-chart text { font-size: 27px; }
  .trend-chart .dense-label { display: none; }
}
.bar-chart { container-type: inline-size; }
.status-summary { margin-bottom: 28px; }
.status-summary > h2, .submission-activity > h2 { margin-bottom: 4px; }
.status-group { margin: 14px 0 18px; }
.status-group h3 { display: flex; justify-content: space-between; gap: 12px; margin-bottom: 0; }
.status-group > .meta { margin: 0 0 6px; font-size: .82rem; }
.status-bars { margin: 0; padding: 0; list-style: none; border-top: 1px solid var(--border); }
.status-bars li { display: grid; grid-template-columns: minmax(8rem, .55fr) minmax(4rem, 1fr) 3rem; align-items: center; gap: 8px 14px; min-height: 37px; border-bottom: 1px solid var(--border); }
.status-stage { overflow-wrap: anywhere; }
.status-stage a { color: var(--text); font-weight: 650; text-decoration: none; }
.status-stage a:hover { color: var(--primary); text-decoration: underline; }
.status-track { display: block; height: .56rem; overflow: hidden; border-radius: 2px; background: var(--surface-muted); }
.status-track span { display: block; height: 100%; background: var(--plot); }
.status-bars .numeric { text-align: right; font-variant-numeric: tabular-nums; font-weight: 700; }
.submission-activity { margin-top: 22px; padding-top: 18px; border-top: 2px solid var(--text); }
.metric-notice { margin: 8px 0 16px; }
.metric-notice h2 { margin-bottom: 2px; font-size: 1.08rem; }
.metric-notice p { margin-block: 2px; }
.chart-unknown .chart-fill { background: repeating-linear-gradient(135deg, transparent 0 4px, var(--border) 4px 6px); }
.unknown-interval { fill: var(--muted); font-size: 18px; }
@media (max-width: 47.999rem) {
  .shell { padding-top: 6px; }
  .masthead-row { align-items: center; }
  .nav { margin-right: -16px; padding-block: 2px; }
  .nav a:focus-visible { outline-offset: 0; }
  .nav a { flex-direction: row; justify-content: center; gap: 6px; padding-inline: 10px; text-align: left; }
  .nav .ui-icon { width: 16px; height: 16px; }
  main { padding-top: 4px; }
  h1 { font-size: 1.8rem; margin-bottom: 8px; }
  .phone-cards { display: grid; gap: 0; border-top: 1px solid var(--border); }
  .phone-cards .application-card {
    display: flex; flex-direction: column; align-items: flex-start;
    min-width: 0; padding: 8px 0 9px; border: 0; border-bottom: 1px solid var(--border);
    border-radius: 0; background: transparent;
  }
  .phone-cards .card-top { display: contents; }
  .phone-cards .card-title { order: 0; width: 100%; font-size: 1rem; line-height: 1.35; }
  .phone-cards .card-title a { max-width: 100%; min-height: 44px; gap: 8px; overflow-wrap: anywhere; }
  .phone-cards .application-detail-cue { display: block; flex: none; width: 13px; height: 13px; }
  .phone-cards .role { order: 1; margin-top: 0; color: var(--text); font-size: .94rem; line-height: 1.4; }
  .phone-cards .badge {
    order: 2; margin-top: 4px; padding: 0; border: 0; border-radius: 0;
    background: transparent; color: var(--muted); font-size: .82rem; font-weight: 600;
  }
  .phone-cards .details { order: 3; margin-top: 2px; font-size: .84rem; line-height: 1.4; }
  .explorer-table { display: none; }
  .source-ledger-head { display: none; }
  .range-form { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .range-form label:first-child { grid-column: 1 / -1; }
  .range-form button { justify-self: start; }
  .application-controls .explorer-filters { display: grid; grid-template-columns: minmax(0, 1fr) auto; align-items: end; gap: 8px; }
  .application-controls .explorer-filters label:first-child { grid-column: 1 / -1; }
  .application-controls .explorer-filters input[type='search'] { width: 100%; }
  .application-controls .explorer-filters label:nth-child(2) { min-width: 0; }
  .application-controls .explorer-filters select { width: 100%; }
  .application-controls .explorer-filters button { white-space: nowrap; }
  .recent-list li { grid-template-columns: minmax(0, 1fr) auto; gap: 3px 10px; }
  .recent-list .badge { grid-column: 2; grid-row: 1 / span 2; }
  .recent-date { grid-column: 1; grid-row: 2; color: var(--muted); font-size: .84rem; }
}
@media (max-width: 23rem) {
  .nav a { font-size: .8125rem; padding-inline: 4px; }
}
@media (max-width: 30rem) {
  .edition-progress { grid-template-columns: minmax(0, 1fr); gap: 6px; }
  .application-task { grid-template-columns: minmax(0, 1fr); gap: 3px; }
  .task-link { justify-self: start; margin-left: -8px; }
  .status-bars li { grid-template-columns: minmax(6rem, .75fr) minmax(2.5rem, 1fr) 2.25rem; gap: 8px; }
}
@media (min-width: 64rem) {
  .shell { padding-inline: 32px; }
  .edition-status + .edition-grid { column-gap: 40px; }
  .board { grid-template-columns: repeat(3, minmax(0, 1fr)); }
}
@media (min-width: 88rem) {
  .board { grid-template-columns: repeat(4, minmax(0, 1fr)); }
}
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after { scroll-behavior: auto !important; transition-duration: .01ms !important; }
}
"""


def _safe_http_url(value):
    """Return an absolute HTTP(S) URL, excluding credentials and controls."""
    if not isinstance(value, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() not in ("http", "https") or not parsed.hostname
                or parsed.username is not None or parsed.password is not None):
            return None
        return value
    except ValueError:
        return None


def _safe_json_for_script(value):
    """JSON text safe inside an HTML script data block, including hostile ``</script>``."""
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"),
                         allow_nan=False)
    return (encoded.replace("&", "\\u0026").replace("<", "\\u003c")
            .replace(">", "\\u003e").replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def _safe_json_response(value):
    """Serialize an API payload without emitting raw HTML-significant bytes."""
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return (encoded.replace("&", "\\u0026").replace("<", "\\u003c")
            .replace(">", "\\u003e").replace("\u2028", "\\u2028")
            .replace("\u2029", "\\u2029"))


def _age_label(card):
    days = card.get("days")
    basis = card.get("age_from")
    if days is None or basis is None:
        return "No date recorded"
    if basis == "stage_since":
        status = card.get("status")
        if status and status != "Unknown / unmatched":
            return "{} days in {} · stage since {}".format(
                days, str(status).lower(), card.get("stage_since"))
        return "{} days since recorded stage date ({})".format(
            days, card.get("stage_since"))
    labels = {"applied_date": "applied date", "enqueued_at": "queue date",
              "added": "posting added date"}
    return "{} days since {}".format(days, labels.get(basis, basis.replace("_", " ")))


def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _display(value, fallback="Unknown", limit=240):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return fallback
    result = " ".join(str(value).split())
    if not result:
        return fallback
    if len(result) > limit:
        return result[:limit - 1] + "…"
    return result


def _status_for_row(row):
    return s.row_stage(_as_dict(row)) or "Unknown / unmatched"


def _application_rows(snapshot):
    """Build compact rows; detailed timelines are resolved only on detail requests."""
    facts = _as_dict(snapshot.get("facts"))
    raw_apps = [row for row in facts.get("applications", []) if isinstance(row, dict)]
    try:
        today = dt.date.fromisoformat(snapshot.get("as_of"))
    except (TypeError, ValueError):
        today = None
    result = []
    for app in raw_apps:
        row = _as_dict(app.get("row"))
        status = (_application_board_status(row) or
                  _status_for_row(row))
        stage_since = row.get("stage_since")
        days, age_from = card_age(row, today) if today else (None, None)
        pr = _safe_http_url(row.get("pr"))
        if not pr and str(row.get("pr_number", "")).isdigit():
            pr = "https://github.com/{}/pull/{}".format(s.GH_REPO_DEFAULT, row["pr_number"])
        result.append({
            "company": _display(row.get("company"), "Company unknown"),
            "role": _display(row.get("role"), "Role unknown"),
            "source": _display(row.get("source"), "Unknown source", 120),
            "application_key": explorer.opaque_key(app.get("application_id")),
            "status": status,
            "stage_since": _display(stage_since, "", 40) if stage_since else None,
            "applied_date": _display(row.get("applied_date"), "", 40) if row.get("applied_date") else None,
            "days": days, "age_from": age_from,
            "age_label": _age_label({"days": days, "age_from": age_from,
                                      "stage_since": stage_since, "status": status}),
            "link": _safe_http_url(row.get("link")), "pr": pr,
        })
    known_ids = {app.get("application_id") for app in raw_apps}
    for attempt in facts.get("attempts", []):
        if not isinstance(attempt, dict) or attempt.get("application_id") in known_ids:
            continue
        code = attempt.get("blocker_code")
        result.append({
            "company": _display(attempt.get("company"), "Company unknown"),
            "role": _display(attempt.get("role"), "Role unknown"),
            "source": _display(attempt.get("source"), "Unknown source", 120),
            "application_key": None, "status": "Unknown / unmatched",
            "stage_since": None, "applied_date": None, "days": None, "age_from": None,
            "age_label": "No matched application or stage date",
            "link": _safe_http_url(attempt.get("link")),
            "pr": _safe_http_url(attempt.get("pr")),
            "attempt_summary": "Unmatched queue attempt · {}{}".format(
                _display(attempt.get("status"), "unknown", 48),
                " · blocker " + _display(code, "", 80) if code else ""),
        })
    return sorted(result, key=lambda item: (
        APPLICATION_STATUS_ORDER.index(item["status"])
        if item["status"] in APPLICATION_STATUS_ORDER else len(APPLICATION_STATUS_ORDER),
        item["company"].casefold(), item["role"].casefold()))


def _application_detail(snapshot, key):
    """Resolve exactly one canonical application from its opaque route key."""
    facts = _as_dict(snapshot.get("facts"))
    matches = [app for app in facts.get("applications", [])
               if isinstance(app, dict)
               and explorer.opaque_key(app.get("application_id")) == key]
    if len(matches) != 1:
        return "ambiguous" if len(matches) > 1 else None
    app = matches[0]
    app_id = app.get("application_id")
    row = _as_dict(app.get("row"))
    aliases = _as_dict(facts.get("application_aliases"))
    conflicts = set(facts.get("conflicted_application_aliases", []))
    timeline = []
    claims = app.get("submission_date_claims", [])
    if isinstance(claims, list) and claims:
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            source = _display(claim.get("source"), "unknown source", 80)
            source = SOURCE_LABELS.get(source, source)
            value = claim.get("value")
            if claim.get("invalid"):
                timeline.append("Recorded submission-date claim is invalid in {} record".format(source))
            elif claim.get("missing") or not value:
                timeline.append("Recorded submission-date claim is unknown in {} record".format(source))
            else:
                timeline.append("Recorded date claim {} · {} record".format(
                    _visible_datetime(value), source))
    else:
        timeline.append("No submission-date claim recorded")

    status = _status_for_row(row)
    stage_entry = _detail_status_entry("stage", status)
    stage_since = row.get("stage_since")
    timeline.append("Current hiring stage: {}{}".format(
        stage_entry[0], " since " + _visible_datetime(stage_since)
        if stage_since else " · stage date unknown"))
    raw_events = []
    for event in facts.get("events", []):
        if not isinstance(event, dict):
            continue
        event_id = event.get("application_id")
        if isinstance(event_id, str) and event_id not in conflicts and aliases.get(event_id, event_id) == app_id:
            timeline.append("{} recorded event · {}".format(
                _visible_datetime(event.get("occurred_at")),
                "verified" if event.get("verification") == "verified" else "unverified"))
            if isinstance(event.get("event_type"), str):
                raw_events.append(event.get("event_type"))

    all_attempts = facts.get("attempts")
    if not isinstance(all_attempts, list):
        all_attempts = []
    attempts = [attempt for attempt in all_attempts
                if isinstance(attempt, dict) and attempt.get("application_id") == app_id]
    if not attempts:
        attempts = [attempt for attempt in app.get("queue_rows", [])
                    if isinstance(attempt, dict)]
    needs_outcome_check = False
    for attempt in attempts:
        queue_status = attempt.get("status")
        attempt_state = attempt.get("attempt_state")
        if queue_status == "outcome_unknown" or attempt_state == "outcome_unknown":
            needs_outcome_check = True
        line = "Queue attempt: {}".format(
            _detail_status_entry("queue", queue_status)[0])
        if attempt_state:
            line += " · attempt state: {}".format(
                _detail_status_entry("attempt_state", attempt_state)[0])
        timeline.append(line)

    stale_targets = _queue_check_targets(snapshot).get("stale_in_progress", [])
    application_href = "/jobs/applications/{}".format(explorer.opaque_key(app_id))
    needs_stalled_check = any(
        isinstance(target, dict) and target.get("href") == application_href
        for target in stale_targets)
    needs_blocker_check = any(
        attempt.get("status") == "failed" and attempt.get("blocker_code")
        for attempt in attempts)
    needs_queue_evidence_link = (
        needs_outcome_check or needs_stalled_check or needs_blocker_check)
    status_entry = (_detail_status_entry("queue", "outcome_unknown")
                    if needs_outcome_check else stage_entry)
    own_next_check = _display(row.get("next_action"), "", 200)
    derived_next_check = (
        "Look for a confirmation email or check the employer's portal. "
        "Record what you find outside this dashboard."
        if needs_outcome_check else
        "Check System health for the recorded in-progress attempt and its latest queue evidence."
        if needs_stalled_check else
        "Review the recorded queue blocker in System health."
        if needs_blocker_check else None)
    next_check = own_next_check or derived_next_check
    next_check_info = (
        "Use the queue's reconcile step to update the recorded outcome after checking."
        if needs_outcome_check else None)
    pr = _safe_http_url(row.get("pr"))
    if not pr and str(row.get("pr_number", "")).isdigit():
        pr = "https://github.com/{}/pull/{}".format(s.GH_REPO_DEFAULT, row["pr_number"])
    source_code = _display(app.get("source"), "unknown", 80)
    source_label = SOURCE_LABELS.get(source_code, source_code)
    raw_stage = row.get("stage") or row.get("status")
    return {"company": _display(row.get("company"), "Company unknown"),
            "role": _display(row.get("role"), "Role unknown"),
            "status": status_entry[0], "status_meaning": status_entry[1],
            "stage_code": _display(raw_stage, "", 80) if raw_stage else None,
            "applied_date": _display(row.get("applied_date"), "", 40) if row.get("applied_date") else None,
            "stage_since": _display(stage_since, "", 40) if stage_since else None,
            "source": source_label, "source_code": source_code,
            "link": _safe_http_url(row.get("link")), "pr": pr, "timeline": timeline,
            "next_check": next_check, "next_check_info": next_check_info,
            "next_check_info_aria_label": "Information about the next check",
            "needs_outcome_check": needs_outcome_check,
            "needs_queue_evidence_link": needs_queue_evidence_link,
            "attempt_details": [{
                "status": _display(attempt.get("status"), "", 48),
                "attempt_state": _display(attempt.get("attempt_state"), "", 48),
                "blocker_code": _display(attempt.get("blocker_code"), "", 80),
            } for attempt in attempts],
            "event_details": [_display(event_type, "", 80) for event_type in raw_events],
            "provenance": "Tracked application record · source {}".format(source_label)}


def build_application_detail_view_model(snapshot, key, from_href=None):
    """Build the React detail model while keeping the classic renderer unchanged."""
    detail = _application_detail(snapshot, key)
    if not isinstance(detail, dict):
        return detail
    back_href = "/jobs/applications/"
    if isinstance(from_href, str) and len(from_href) <= 2048:
        candidate = urlsplit(from_href)
        if (not candidate.scheme and not candidate.netloc and not candidate.fragment
                and candidate.path == "/jobs/applications/"):
            try:
                state = explorer.parse_query(candidate.query)
            except ValueError:
                pass
            else:
                back_href = explorer.query_href(state).replace(
                    "/jobs/applications/", "/jobs/applications/", 1)
    model = dict(detail)
    model.update({
        "title": detail["company"],
        "back_href": back_href,
        "status_icon": _application_stage_icon(detail["status"]),
        "status_info_aria_label": "Information about {} status".format(
            detail["status"]),
    })
    return model


def build_snapshot_sankey(snapshot):
    """Count unique canonical applications by posting source and current status."""
    facts = _as_dict(snapshot.get("facts"))
    applications = [row for row in facts.get("applications", []) if isinstance(row, dict)]
    flow_counts = Counter()
    for app in applications:
        row = _as_dict(app.get("row"))
        source = _display(row.get("source"), "Unknown source", 120)
        flow_counts[(source, _status_for_row(row))] += 1
    left = sorted({source for source, _status in flow_counts})
    right = [status for status in APPLICATION_STATUS_ORDER
             if any(target == status for _source, target in flow_counts)]
    return {"left": left, "right": right,
            "flows": [{"from": source, "to": status, "count": count}
                      for (source, status), count in sorted(flow_counts.items())],
            "total": len(applications)}


def build_snapshot_data(snapshot, timezone_name=None):
    """Return the deterministic dashboard view model from one shared snapshot."""
    import funnel_report
    import pipeline_health
    import projection
    import dashboard_charts

    zone = timezone_name or os.environ.get("JOBSEARCH_TIMEZONE", "Asia/Singapore")
    today = pipeline_health.build_report(
        snapshot, timezone_name=zone, weekday_goal=1, weekend_goal=0,
        ready_buffer=1, as_of=snapshot.get("as_of"))
    funnel = funnel_report.build_report(
        snapshot, as_of=snapshot.get("as_of"), timezone_name=zone)
    traces = projection.build_trace_report(snapshot)
    facts = _as_dict(snapshot.get("facts"))
    quality_source = _as_dict(facts.get("review_quality"))
    quality = {key: value for key, value in quality_source.items() if key != "records"}
    raw_heads = quality_source.get("records")
    heads = [row for row in raw_heads if isinstance(row, dict)] if isinstance(raw_heads, list) else []
    version_heads = [row for row in heads
                     if isinstance(row.get("artifact_head"), str) and row.get("artifact_head")]
    quality["evidence_available"] = isinstance(raw_heads, list)
    comparable_heads = [
        row for row in version_heads
        if row.get("model_acceptance") in ("accepted", "not_accepted")
        and row.get("owner_acceptance") in ("accepted", "not_accepted")
    ]
    quality["unknown_decision_version_count"] = (
        sum(row.get("model_acceptance") not in ("accepted", "not_accepted")
            or row.get("owner_acceptance") not in ("accepted", "not_accepted")
            for row in version_heads) if isinstance(raw_heads, list) else None)
    quality["comparable_version_count"] = (
        len(comparable_heads) if isinstance(raw_heads, list) else None)
    quality["potential_mistailor_heuristic"] = sum(
        row.get("model_acceptance") == "accepted"
        and row.get("owner_acceptance") == "not_accepted"
        for row in comparable_heads) if isinstance(raw_heads, list) else None
    quality["mistailor_unknown_owner"] = sum(
        row.get("model_acceptance") == "accepted"
        and row.get("owner_acceptance") not in ("accepted", "not_accepted")
        for row in version_heads) if isinstance(raw_heads, list) else None
    quality["source_status"] = {
        name: _as_dict(snapshot.get("sources", {}).get(name)).get("status", "unknown")
        for name in ("reviews", "preflight")}
    quality["source_age_seconds"] = {
        name: _as_dict(snapshot.get("sources", {}).get(name)).get("age_seconds")
        for name in ("reviews", "preflight")}
    provenance_counts = Counter(
        _display(row.get("provenance_status"), "unknown", 80)
        for row in quality_source.get("records", []) if isinstance(row, dict))
    quality["provenance_status_counts"] = dict(sorted(provenance_counts.items()))
    funnel = copy.deepcopy(funnel)
    for cohort in funnel.get("mature_cohorts", []):
        if isinstance(cohort, dict):
            # The report groups by resume hash for analysis; the dashboard only
            # needs aggregate mature outcomes and coverage, not artifact IDs.
            cohort.pop("grouped_observed_rates", None)
    return {
        "schema_version": 1,
        "snapshot_id": snapshot.get("snapshot_id"),
        "as_of": snapshot.get("as_of"),
        "generated_at": snapshot.get("generated_at"),
        "compact": projection.format_compact(snapshot),
        "today": today,
        "confirmed_today": dashboard_charts.build_report(
            snapshot, "custom", start=today.get("as_of"), end=today.get("as_of")),
        "applications": _application_rows(snapshot),
        "queue_check_targets": _queue_check_targets(snapshot),
        "sankey": build_snapshot_sankey(snapshot),
        "runs": traces,
        "quality": quality,
        "funnel": funnel,
        "analytics": dashboard_charts.build_view(snapshot),
        "sources": _as_dict(snapshot.get("sources")),
    }


def _e(value):
    return html.escape(str(value), quote=True)


def _count(value):
    return "Unavailable" if value is None else _display(value, "Unavailable", 40)


def _age_seconds(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return "Age unknown"
    seconds = max(0, int(value))
    if seconds < 3600:
        return "{}m ago".format(seconds // 60)
    if seconds < 86400:
        return "{}h ago".format(seconds // 3600)
    return "{}d ago".format(seconds // 86400)


def _seconds_since(value, now=None):
    """Return whole seconds since an ISO timestamp, or None when it is unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.timezone.utc)
    now = now or dt.datetime.now(dt.timezone.utc)
    return max(0, int((now - moment).total_seconds()))


def _source_age_label(source, now=None):
    """Prefer the observation age; fall back to the last successful collection."""
    if _as_dict(source).get("age_seconds") is not None:
        return _age_seconds(source.get("age_seconds"))
    success = _seconds_since(_as_dict(source).get("last_success_at"), now)
    if success is not None:
        return "Last success " + _age_seconds(success)
    return "Age unknown"


SOURCE_ERROR_REASONS = {
    "unsupported_version": "the installed OpenClaw version is not on the collector's supported list",
    "source_missing": "its source file is missing",
    "source_invalid": "its source data failed validation",
    "source_unreadable": "its source file cannot be read",
    "source_unavailable": "its source could not be read",
    "collection_timeout": "collection timed out",
    "collector_unavailable": "the collector returned no usable result",
    "configuration_invalid": "the collector configuration is invalid",
    "partial_coverage": "only part of the source was collected",
    "observation_time_unknown": "the source has no observation time",
}


def _state(value):
    state = value if value in ("fresh", "stale", "unavailable") else "unknown"
    return state, state.capitalize()


def parse_runs_query(query=""):
    """Parse a deliberately small, bounded Runs page query."""
    if query == "":
        return 1
    try:
        values = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=1)
    except (ValueError, TypeError):
        raise ValueError("invalid runs query")
    if not values:
        return 1
    if set(values) != {"page"} or len(values["page"]) != 1:
        raise ValueError("invalid runs query")
    raw = values["page"][0]
    if not raw.isdigit() or len(raw) > 2:
        raise ValueError("invalid runs page")
    page = int(raw)
    if page < 1 or page > RUNS_MAX_PAGE:
        raise ValueError("invalid runs page")
    return page


def run_detail_key(run):
    """Hash native identity, or supported session/time facts when run ID is absent."""
    job_id = run.get("job_id")
    run_id = run.get("run_id")
    if (not isinstance(job_id, str) or not job_id or len(job_id) > 100
            or (run_id is not None and
                (not isinstance(run_id, str) or not run_id or len(run_id) > 100))):
        return None
    if run_id is not None:
        identity = [job_id, run_id]
    else:
        identity = [job_id, None] + [run.get(field) for field in
            ("session_id", "session_key", "started_at", "finished_at")]
    # Identical incomplete identities resolve to the existing ambiguous state.
    return hashlib.sha256(json.dumps(identity, separators=(",", ":"),
                                    ensure_ascii=True).encode("utf-8")).hexdigest()


def _run_field(run, key_name):
    """Return a run field, naming an absent optional tool trace plainly."""
    value = run.get(key_name)
    if key_name == "tool_trace_status" and value == "missing":
        return "not collected"
    return value


def _run_priority(run):
    execution = run.get("execution_result")
    completion = run.get("completion_status")
    if execution in ("failed", "interrupted") or completion == "failed":
        return 0
    # Tool traces are an optional source. A missing trace means no detail was
    # collected, not that the run is in doubt; partial traces still count.
    if (execution in (None, "unknown") or completion in (None, "unknown")
            or run.get("tool_trace_status") in ("partial", "incomplete", "unsupported_schema")):
        return 1
    if execution == "succeeded" and completion == "succeeded":
        return 2
    return 3


def _ordered_runs(runs):
    return sorted((run for run in runs if isinstance(run, dict)), key=lambda run: (
        _run_priority(run), str(run.get("finished_at") or ""),
        str(run.get("job_id") or ""), str(run.get("run_id") or "")))


def _run_detail(snapshot, key):
    facts = _as_dict(_as_dict(snapshot.get("facts")).get("traces"))
    matches = [run for run in facts.get("runs", [])
               if isinstance(run, dict) and run_detail_key(run) == key]
    if len(matches) > 1:
        return "ambiguous"
    return matches[0] if matches else None


SOURCE_LABELS = {
    "tracker": "Application tracker",
    "queue": "Submission records",
    "snapshots": "Submission snapshots",
    "reviews": "Review decisions",
    "preflight": "Pre-submission checks",
    "traces": "Run history",
    "events": "Recruiter and interview events",
    "ingestion": "Source ingestion",
    "activities": "Application activity",
    "activity": "Application activity",
    "companies": "Company classifications",
    "intake": "Intake",
}
SOURCE_IMPACTS = {
    "tracker": "Application stages may be out of date.",
    "queue": "Submission attempts and outcomes may be out of date.",
    "snapshots": "Confirmed submission counts may be incomplete.",
    "reviews": "Model review decisions may be incomplete.",
    "preflight": "Your review decisions and recorded rework reasons may be incomplete.",
    "traces": "Run history may be incomplete.",
    "events": "Recorded recruiter and interview outcomes may be incomplete.",
    "ingestion": "Some source data may not have been collected.",
    "activities": "Recorded tailoring activity may be incomplete.",
    "activity": "Recorded tailoring activity may be incomplete.",
}


def _render_sources(sources):
    out = ["<div class='source-list' aria-label='Source freshness'>"]
    if not sources:
        out.append("<p class='empty'>No source health records in this snapshot.</p>")
    else:
        out.append("<div class='source-ledger-head'><span>Source</span>"
                   "<span>Freshness</span><span>Last update</span></div>")
    priority = {"unavailable": 0, "stale": 1, "unknown": 2, "fresh": 3}
    for name, value in sorted(sources.items(), key=lambda pair: (
            priority[_state(_as_dict(pair[1]).get("status"))[0]], pair[0])):
        value = _as_dict(value)
        state, state_label = _state(value.get("status"))
        age = _age_seconds(value.get("age_seconds"))
        label = SOURCE_LABELS.get(name, _display(name, "unknown", 80))
        impact = SOURCE_IMPACTS.get(name)
        error = value.get("error_code")
        coverage = value.get("coverage_status")
        if error and state == "stale":
            impact = ("The latest collection failed; " + impact.lower()
                      if impact else "The latest collection failed; last-good cached facts may be out of date.")
            next_step = "Check the collection result, then refresh the cache when safe."
        elif error or state == "unavailable":
            impact = ("No usable cached facts are available. " + impact
                      if impact else "No usable cached facts are available from this source.")
            next_step = "Check the source configuration and collection result before relying on this data."
        elif coverage in ("partial", "incomplete"):
            impact = ("Only part of this source was collected; " + impact.lower()
                      if impact else "Only part of this source was collected, so some records may be missing.")
            next_step = "Review the coverage reasons and resolve the collection gap."
        elif state == "stale":
            impact = ("The last recorded data is older than its freshness window; " + impact.lower()
                      if impact else "The last observed data is older than its freshness window.")
            next_step = "Review the source and refresh its cached data when appropriate."
        elif state == "fresh":
            impact = "The latest cached information is within its freshness window."
            next_step = "No source action is indicated by this snapshot."
        else:
            impact = ("Source freshness is unknown. " + impact
                      if impact else "Source freshness is unknown.")
            next_step = "Check collection metadata before relying on its coverage."
        out.append("<details class='source-row' id='source-{}'><summary>"
                   "<span class='source-name'>{}</span><span class='state {}'>{}</span>"
                   "<span class='source-meta'>{}</span></summary><div class='source-detail'>".format(
                       _e(name), _e(label), state, state_label,
                       _e(age)))
        out.append("<p>{}</p><details><summary>Source provenance</summary>"
                   "<p><strong>Next step:</strong> {}</p><dl class='key-value'>"
                   "<dt>Source identifier</dt><dd>{}</dd>".format(
                       _e(impact), _e(next_step), _e(name)))
        for detail_label, key in (("Observed at", "observed_at"),
                           ("Collected", "collected_at"),
                           ("Last successful collection", "last_success_at"),
                           ("Freshness window (seconds)", "freshness_seconds"),
                           ("Source error code", "error_code"),
                           ("Coverage status", "coverage_status"),
                           ("Coverage reasons", "coverage_reasons"),
                           ("Record count", "record_count"),
                           ("Quarantined count", "quarantined_count"),
                           ("Redacted count", "redacted_count")):
            source_value = value.get(key)
            if source_value is not None:
                if isinstance(source_value, (list, dict)):
                    source_value = json.dumps(source_value, ensure_ascii=True, sort_keys=True)
                out.append("<dt>{}</dt><dd>{}</dd>".format(
                    _e(detail_label), _e(_display(source_value, "unknown", 180))))
        out.append("</dl></details></div></details>")
    out.append("</div>")
    return "".join(out)


def _fmt_rate(rate):
    if not isinstance(rate, (int, float)) or isinstance(rate, bool):
        return "Unavailable"
    return "{:.1f}%".format(rate * 100)


def _render_sankey_svg(sankey):
    left = sankey.get("left", [])
    right = sankey.get("right", [])
    flows = sankey.get("flows", [])
    if not flows:
        return "<p class='empty'>No tracked applications are available for this source-to-current-status view.</p>"
    width = 940
    row_gap = 42
    height = max(130, 34 + max(len(left), len(right)) * row_gap)
    left_y = {label: 26 + index * row_gap for index, label in enumerate(left)}
    right_y = {label: 26 + index * row_gap for index, label in enumerate(right)}
    out = ["<svg role='img' aria-labelledby='flow-title flow-desc' viewBox='0 0 {} {}' "
           "xmlns='http://www.w3.org/2000/svg'><title id='flow-title'>Posting source to current application status</title>"
           "<desc id='flow-desc'>Counts of tracked applications grouped by recorded source and their current status. This is not transition history.</desc>".format(width, height)]
    for index, flow in enumerate(flows):
        source, status, count = flow["from"], flow["to"], flow["count"]
        y1, y2 = left_y[source], right_y[status]
        color = SOURCE_COLORS[index % len(SOURCE_COLORS)]
        stroke = min(18, max(2, 2 + count * 3))
        out.append("<path class='flow' d='M 245 {} C 390 {}, 550 {}, 700 {}' "
                   "stroke='{}' stroke-width='{}'><title>{} to {}: {}</title></path>".format(
                       y1, y1, y2, y2, color, stroke, _e(source), _e(status), count))
    for label, y in left_y.items():
        out.append("<rect class='node' x='12' y='{}' width='232' height='28' rx='6'/><text x='22' y='{}'>{}</text>".format(
            y - 14, y + 5, _e(label)))
    for label, y in right_y.items():
        out.append("<rect class='node' x='700' y='{}' width='228' height='28' rx='6'/><text x='710' y='{}'>{}</text>".format(
            y - 14, y + 5, _e(label)))
    out.append("</svg>")
    return "".join(out)


def _submitted_date(value):
    if not value:
        return "Unknown"
    try:
        date = dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return _e(value)
    return "<time datetime='{}'>{}</time>".format(
        date.isoformat(), _e(_visible_date(date.isoformat())))


def _submitted_date_text(value):
    """Plain-text date for JSON view models; the client escapes and adds markup."""
    if not value:
        return "Unknown"
    try:
        return _visible_date(dt.date.fromisoformat(value).isoformat())
    except (TypeError, ValueError):
        return str(value)


def _visible_date(value):
    """Format an ISO calendar date as an unpadded day, month, and year."""
    try:
        date = dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return str(value) if value else "Unknown"
    return "{} {} {}".format(date.day, date.strftime("%b"), date.year)


def _visible_datetime(value):
    """Use date-only labels for calendar evidence and local labels for timestamps."""
    try:
        dt.date.fromisoformat(value)
    except (TypeError, ValueError):
        return _visible_timestamp(value)
    return _visible_date(value)


def _visible_timestamp(value, timezone_name="Asia/Singapore"):
    """Format zoned timestamps in the requested zone; leave naive values unzoned."""
    try:
        recorded = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return _display(value, "Timestamp unknown", 64)
    if recorded.tzinfo is None:
        return "{} {} · {}".format(
            recorded.day, recorded.strftime("%b"), recorded.strftime("%H:%M"))
    try:
        from zoneinfo import ZoneInfo
        recorded = recorded.astimezone(ZoneInfo(timezone_name))
        zone_label = "SGT" if timezone_name == "Asia/Singapore" else recorded.tzname()
    except (ImportError, KeyError, ValueError):
        zone_label = recorded.tzname() or "UTC"
    return "{} {} · {} {}".format(
        recorded.day, recorded.strftime("%b"), recorded.strftime("%H:%M"), zone_label)


def _application_card(app, compact=False):
    title = _e(app.get("company", "Company unknown"))
    role = _e(app.get("role", "Role unknown"))
    if app.get("application_key"):
        title = ("<a href='/jobs/applications/{}'><span class='application-detail-label'>{}</span>"
                 "<svg class='application-detail-cue' viewBox='0 0 12 12' aria-hidden='true' focusable='false'>"
                 "<path d='M4 2.5 7.5 6 4 9.5' fill='none' stroke='currentColor' stroke-width='1.8' "
                 "stroke-linecap='round' stroke-linejoin='round'/></svg></a>").format(
                     app["application_key"], title)
    out = ["<article class='application-card'><div class='card-top'><div class='card-title'>"
           "{}</div><span class='badge'>{}</span></div><div class='role'>{}</div>".format(
               title, _e(app.get("status", "Unknown / unmatched")), role)]
    meta = _e(app.get("source", "Unknown source"))
    if app.get("applied_date"):
        meta += " · Recorded {}".format(_submitted_date(app["applied_date"]))
    out.append("<div class='details'>{}</div>".format(meta))
    if not compact and app.get("attempt_summary"):
        out.append("<div class='details'>{}</div>".format(_e(app["attempt_summary"])))
    return "".join(out) + "</article>"


ANALYTICS_PREPARATION_ORDER = {
    "Found": 0, "Tailored": 1, "Queued": 2, "In progress": 3,
    "Failed": 4, "Blocked": 5, "Skipped": 6,
}
ANALYTICS_HIRING_ORDER = {
    stage: index for index, stage in enumerate(
        ("Applied", "Callback", "OA", "Interview", "Accepted", "Rejected"))
}
APPLICATION_BOARD_STAGE_ORDER = (
    "Applied", "Callback", "OA", "Interview", "Accepted", "Rejected",
    "Found", "Tailored", "Queued", "In progress", "Failed", "Blocked", "Skipped",
    "Outcome unverified",
)
APPLICATION_STAGE_FILTER_GROUPS = (
    ("Hiring status", tuple((stage, stage) for stage in APPLICATION_BOARD_STAGE_ORDER[:6])),
    ("Preparation and automation", tuple(
        (stage, stage) for stage in APPLICATION_BOARD_STAGE_ORDER[6:13])),
    ("Unresolved", (
        ("Outcome unverified", "Outcome unverified"),
        ("unknown_stage", "Unknown stage"),
        ("unmatched_queue_attempts", "Unmatched queue attempts"),
    )),
)
_APPLICATION_QUEUE_BOARD_CODES = frozenset((
    "queued", "in_progress", "failed", "blocked", "skipped", "outcome_unknown",
))


def _analytics_queue_status_label(normalized):
    code = normalized.replace(" ", "_")
    if code in _APPLICATION_QUEUE_BOARD_CODES:
        return _detail_status_entry("queue", code)[0]
    return None


def _application_board_status(row):
    """Return the shared Analytics label for a tracked record's board status."""
    row = _as_dict(row)
    status = s.row_stage(row)
    if status:
        return status
    for field in ("stage", "status"):
        value = row.get(field)
        if not isinstance(value, str) or not value.strip():
            continue
        normalized = re.sub(r"[\s_-]+", " ", value).strip().casefold()
        label = _analytics_queue_status_label(normalized)
        if label:
            return label
    return None


def _application_lane_key(stage):
    if stage == "Unknown stage":
        return "unknown"
    return re.sub(r"[^a-z0-9]+", "_", stage.casefold()).strip("_")


def _application_board_groups(rows, include_unmatched_attempts=False):
    """Group tracked records into Analytics lanes and optionally queue attempts."""
    grouped = {stage: [] for stage in APPLICATION_BOARD_STAGE_ORDER}
    unknown = []
    unmatched_attempts = []
    for row in rows:
        if row.get("attempt_summary"):
            if include_unmatched_attempts:
                unmatched_attempts.append(row)
            continue
        status = row.get("status")
        if isinstance(status, str) and status in grouped:
            grouped[status].append(row)
        else:
            unknown.append(row)
    if unknown:
        grouped["Unknown stage"] = unknown
    if unmatched_attempts:
        grouped["Unmatched queue attempts"] = unmatched_attempts
    return grouped


def _render_applications(applications, sankey, sources, state=None, selection_note=None):
    state = state or explorer.parse_query("")
    sources = _as_dict(sources)
    app_source_status = {name: _as_dict(sources.get(name)).get("status", "unavailable")
                         for name in ("tracker", "queue")}
    rows = explorer.filtered_rows(applications, state)
    out = []

    def sort_heading(field, label):
        current = state["sort"] == field
        direction = ("desc" if state["dir"] == "asc" else "asc") if current else "asc"
        href = _e(explorer.query_href(state, sort=field, dir=direction, page=1))
        sort_attr = " aria-sort='{}'".format(
            "ascending" if state["dir"] == "asc" else "descending") if current else ""
        if current:
            label_text = "{}, sorted {}. Activate to sort {}.".format(
                label, "ascending" if state["dir"] == "asc" else "descending",
                "descending" if state["dir"] == "asc" else "ascending")
            paths = ("<path d='m5 12 7-7 7 7'/><path d='M12 19V5'/>"
                     if state["dir"] == "asc" else
                     "<path d='m19 12-7 7-7-7'/><path d='M12 5v14'/>")
        else:
            label_text = "Sort by {} {}".format(label.lower(), direction)
            paths = ("<path d='m21 16-4 4-4-4'/><path d='M17 20V4'/>"
                     "<path d='m3 8 4-4 4 4'/><path d='M7 4v16'/>")
        visible_indicator = (
            " <svg class='sort-indicator' aria-hidden='true' focusable='false' "
            "viewBox='0 0 24 24' fill='none' stroke='currentColor' "
            "stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>{}</svg>"
        ).format(paths)
        return "<th scope='col'{}><a href='{}' aria-label='{}'>{}{}</a></th>".format(
            sort_attr, href, _e(label_text), _e(label), visible_indicator)

    if selection_note:
        out.append("<p class='result-count' role='status'>{}</p>".format(_e(selection_note)))
    if all(value == "unavailable" for value in app_source_status.values()):
        out.append("<p class='caveat' role='status'>Application data unavailable. <a href='/jobs/system-health/'>Source health</a></p>")
    elif any(value != "fresh" for value in app_source_status.values()):
        states = ", ".join("{}: {}".format(name, value)
                            for name, value in sorted(app_source_status.items()))
        out.append("<p class='caveat' role='status'>{} · <a href='/jobs/system-health/'>Source health</a></p>".format(_e(states.capitalize())))
    out.append("<nav class='explorer-views' aria-label='Application view'>")
    for view, label in (("table", "Table"), ("board", "Board")):
        current = " aria-current='page'" if state["view"] == view else ""
        out.append("<a{} href='{}'>{}</a>".format(current,
            _e(explorer.query_href(state, view=view, page=1)), label))
    out.append("</nav><div class='application-controls'>"
               "<form class='explorer-filters' method='get' action='/jobs/applications/' aria-label='Application filters'>")
    out.append("<label>Search <input type='search' name='q' maxlength='120' value='{}'></label>".format(_e(state["q"])))
    out.append("<label>Stage <select name='stage'>")
    for stage in ("all",) + explorer.STAGES:
        selected = " selected" if state["stage"] == stage else ""
        out.append("<option value='{}'{}>{}</option>".format(_e(stage), selected,
            "All stages" if stage == "all" else _e(stage)))
    out.append("</select></label><input type='hidden' name='view' value='{}'>".format(state["view"]))
    for key in ("sort", "dir", "period", "start", "end", "metric", "from", "to", "company"):
        if state.get(key):
            out.append("<input type='hidden' name='{}' value='{}'>".format(key, _e(state[key])))
    out.append("<button type='submit'>Apply filters</button></form></div>")
    if not rows:
        out.append("<p class='empty' role='status'>No applications match these filters.</p>")
    elif state["view"] == "table":
        start = (state["page"] - 1) * explorer.PAGE_SIZE
        page_rows = rows[start:start + explorer.PAGE_SIZE]
        pages = max(1, (len(rows) + explorer.PAGE_SIZE - 1) // explorer.PAGE_SIZE)
        links = []
        if state["page"] > 1:
            links.append("<a href='{}'>Previous page</a>".format(_e(explorer.query_href(state, page=state["page"] - 1))))
        if state["page"] < pages:
            links.append("<a href='{}'>Next page</a>".format(_e(explorer.query_href(state, page=state["page"] + 1))))
        out.append("<div class='result-toolbar'><p class='result-count' role='status'>{} applications · page {} of {}</p>".format(
            len(rows), min(state["page"], pages), pages))
        if links:
            out.append("<nav class='pagination' aria-label='Application pages, top'>{}</nav>".format("".join(links)))
        out.append("</div>")
        table_head = ("<div class='data-table-wrap explorer-table'><table><caption>Applications</caption>"
                      "<colgroup><col style='width:24%'><col style='width:27%'><col style='width:15%'>"
                      "<col style='width:17%'><col style='width:17%'></colgroup><thead><tr>")
        for field, label in (("company", "Company"), ("role", "Role"),
                             ("status", "Stage"), ("source", "Source"),
                             ("applied_date", RECORDED_DATE_COLUMN_LABEL)):
            table_head += sort_heading(field, label)
        out.append(table_head)
        out.append("</tr></thead><tbody>")
        for app in page_rows:
            company = _e(app.get("company", "Company unknown"))
            if app.get("application_key"):
                company = "<a href='/jobs/applications/{}'>{}</a>".format(app["application_key"], company)
            out.append("<tr><td><span class='application-company'>{}</span></td><td class='role'>{}</td>"
                       "<td><span class='stage-tag'>{}</span></td><td>{}</td><td>{}</td></tr>".format(
                           company, _e(app.get("role")), _e(app.get("status")),
                           _e(app.get("source")), _submitted_date(app.get("applied_date"))))
        out.append("</tbody></table></div><div class='phone-cards'>")
        out.extend(_application_card(app, compact=True) for app in page_rows)
        out.append("</div>")
        if links:
            out.append("<nav class='pagination' aria-label='Application pages, bottom'>{}</nav>".format("".join(links)))
    else:
        grouped = _application_board_groups(rows)
        stage_order = list(APPLICATION_BOARD_STAGE_ORDER)
        if "Unknown stage" in grouped:
            stage_order.append("Unknown stage")
        out.append("<div class='board'>")
        for stage in stage_order:
            lane = _application_lane_key(stage)
            cards = grouped.get(stage, [])
            limit = state["loads"].get(lane, explorer.LANE_SIZE)
            shown = cards[:limit]
            out.append("<section class='board-column' aria-label='{} applications'><h3><span>{}</span><span class='count'>{}</span></h3>".format(_e(stage), _e(stage), len(cards)))
            if not cards:
                out.append("<p class='empty'>None in this stage</p>")
            else:
                out.append("<div class='application-list'>")
                out.extend(_application_card(app) for app in shown)
                out.append("</div>")
                if len(cards) > limit:
                    loads = dict(state["loads"])
                    loads[lane] = min(10000, limit + explorer.LANE_SIZE)
                    out.append("<a class='load-more' href='{}'>Load 10 more ({} remaining)</a>".format(
                        _e(explorer.query_href(state, loads=loads)), len(cards) - limit))
            out.append("</section>")
        out.append("</div>")
    out.extend(["<details class='panel chart'><summary>Posting source by current stage</summary>",
                "<p class='caveat'>Each tracked application is counted once. This diagram shows current status by recorded posting source; it is not a history of stage transitions.</p>",
                _render_sankey_svg(sankey)])
    out.append("</details>")
    return "".join(out)


def _render_application_detail(detail):
    if detail == "ambiguous":
        return "<div class='empty' role='status'>This application key matches multiple records. Open the application list and choose a specific record.</div>"
    if detail is None:
        return "<div class='empty' role='status'>Application details are unavailable for this record.</div>"
    out = ["<p class='role detail-role'>{}</p><section class='panel detail-summary'>".format(
               _e(detail["role"])),
           "<p class='detail-status'><strong>{}</strong> · {}</p>".format(
               _e(detail["status"]), _e(detail["status_meaning"])),
           "<h2>Submission evidence</h2><ul class='timeline'>"]
    for item in detail["timeline"]:
        out.append("<li>{}</li>".format(_e(item)))
    next_check = detail.get("next_check") or "No next step recorded."
    out.append("</ul><h2>Next check</h2><p>{}</p>".format(_e(next_check)))
    if detail.get("next_check_info"):
        out.append("<details class='next-check-info'><summary>About this next check</summary>"
                   "<p>{}</p></details>".format(_e(detail["next_check_info"])))
    out.append("<div class='link-list' aria-label='Related evidence'>")
    if detail.get("link"):
        out.append("<a href='{}' rel='noreferrer'>Posting</a>".format(_e(detail["link"])))
    if detail.get("pr"):
        out.append("<a href='{}' rel='noreferrer'>Review pull request</a>".format(_e(detail["pr"])))
    if detail.get("needs_queue_evidence_link"):
        out.append("<a href='/jobs/system-health/#source-queue'>System health · queue evidence</a>")
    out.append("</div><details class='record-details'><summary>Record details</summary>"
               "<p>{}</p><dl>".format(_e(detail["provenance"])))
    if detail.get("source_code"):
        out.append("<div><dt>Source code</dt><dd><code>{}</code></dd></div>".format(
            _e(detail["source_code"])))
    if detail.get("stage_code"):
        out.append("<div><dt>Recorded stage code</dt><dd><code>{}</code></dd></div>".format(
            _e(detail["stage_code"])))
    for index, attempt in enumerate(detail.get("attempt_details", []), 1):
        for field, label in (("status", "Queue status"), ("attempt_state", "Attempt state"),
                             ("blocker_code", "Blocker code")):
            value = attempt.get(field)
            if value:
                out.append("<div><dt>{} {}</dt><dd><code>{}</code></dd></div>".format(
                    _e(label), index, _e(value)))
    for event_type in detail.get("event_details", []):
        if event_type:
            out.append("<div><dt>Event code</dt><dd><code>{}</code></dd></div>".format(
                _e(event_type)))
    out.append("</dl><p>Dated evidence above comes from recorded claims and events only.</p>"
               "</details></section>"
               "<p class='detail-back'><a href='/jobs/applications/'>"
               "<svg aria-hidden='true' focusable='false' viewBox='0 0 24 24' "
               "fill='none' stroke='currentColor' stroke-width='2' "
               "stroke-linecap='round' stroke-linejoin='round'>"
               "<path d='m12 19-7-7 7-7'/><path d='M19 12H5'/></svg>"
               "All applications</a></p>")
    return "".join(out)


_EDITION_CHEVRON = "<span class='edition-chevron' aria-hidden='true'></span>"


def _render_edition_status(generated_at, sources):
    timestamp = "Snapshot time unknown"
    if isinstance(generated_at, str) and generated_at:
        try:
            dt.datetime.fromisoformat(generated_at.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            pass
        else:
            label = _visible_timestamp(generated_at)
            timestamp = "Snapshot <time datetime='{}'>{}</time>".format(_e(generated_at), _e(label))
    counts = Counter(_state(_as_dict(source).get("status"))[0] for source in sources.values())
    summary = " · ".join("{} {}".format(counts[state], state)
                         for state in ("stale", "unavailable", "unknown") if counts[state])
    if not summary:
        summary = "Sources up to date" if counts else "Source status unknown"
    return ("<div class='edition-status'><span>{}</span>"
            "<a href='/jobs/system-health/' aria-label='Source health: {}'>{}{}</a></div>").format(
                timestamp, _e(summary), _e(summary), _EDITION_CHEVRON)


def build_shell_view_model(sources, current_path="/jobs/"):
    """Build navigation and source freshness strings for the React shell."""
    source_rows = _as_dict(sources)
    counts = Counter(_state(_as_dict(value).get("status"))[0]
                     for value in source_rows.values())
    summary = " · ".join(
        "{} {}".format(counts[state], state)
        for state in ("stale", "unavailable", "unknown") if counts[state])
    short_summary = " · ".join(
        "{} {}".format(counts[state], label)
        for state, label in (("stale", "stale"), ("unavailable", "down"),
                             ("unknown", "unknown")) if counts[state])
    if not summary:
        summary = "Sources up to date" if counts else "Source status unknown"
        short_summary = summary
    priorities = {"unavailable": 0, "stale": 1, "unknown": 2, "fresh": 3}
    icons = {"fresh": "check", "stale": "clock",
             "unavailable": "circle-alert", "unknown": "circle-help"}
    rows = []
    for name, value in sorted(source_rows.items(), key=lambda pair: (
            priorities[_state(_as_dict(pair[1]).get("status"))[0]], pair[0])):
        state, label = _state(_as_dict(value).get("status"))
        anchor = re.sub(r"[^a-z0-9_-]", "", str(name).lower())
        rows.append({
            "name": SOURCE_LABELS.get(name, _display(name, "Unknown source", 80)),
            "state": state, "state_label": label, "icon": icons[state],
            "age": _age_seconds(_as_dict(value).get("age_seconds")),
            "href": ("/jobs/system-health/#source-{}".format(anchor)
                     if anchor else "/jobs/system-health/"),
        })
    tabs = (
        ("Today", "/jobs/"),
        ("Applications", "/jobs/applications/"),
        ("Analytics", "/jobs/analytics/"),
        ("Runs", "/jobs/runs/"),
        ("Tailoring", "/jobs/tailoring/"),
        ("System health", "/jobs/system-health/"),
    )
    phone_labels = {
        "Today": "Today", "Applications": "Apps", "Analytics": "Analytics",
        "Runs": "Runs", "Tailoring": "Tailoring", "System health": "Health",
    }
    current_path = current_path if isinstance(current_path, str) else "/jobs/"

    def is_current(href):
        if href == "/jobs/":
            return current_path in ("/jobs", "/jobs/")
        if href == "/jobs/applications/":
            return current_path.startswith("/jobs/applications")
        if href == "/jobs/runs/":
            return current_path.startswith("/jobs/runs/")
        return current_path in (href, href[:-1])

    return {
        "navigation": {
            "aria_label": "Dashboard pages",
            "items": [{"label": label, "href": href,
                       "phone_label": phone_labels[label],
                       "current": is_current(href)}
                      for label, href in tabs],
        },
        "sync": {
            "summary": summary,
            "short_summary": short_summary,
            "aria_label": "Source status: {}".format(summary),
            "health_href": "/jobs/system-health/",
            "health_label": "System health",
            "sources": rows,
            "counts": {state: counts[state] for state in
                       ("fresh", "stale", "unavailable", "unknown")},
        },
    }


def _queue_check_targets(snapshot):
    import pipeline_health

    facts = _as_dict(snapshot.get("facts"))
    applications = [app for app in facts.get("applications", []) if isinstance(app, dict)]
    identities = Counter(app.get("application_id") for app in applications)
    matched = {app.get("application_id"): app for app in applications
               if identities[app.get("application_id")] == 1 and app.get("application_id")}
    reference = pipeline_health._local_datetime(snapshot.get("generated_at"), dt.timezone.utc)
    attempts = facts.get("attempts", [row for app in applications for row in app.get("queue_rows", [])])
    targets = {"outcome_unknown": {}, "stale_in_progress": {}}
    for attempt in attempts:
        if not isinstance(attempt, dict):
            continue
        kind = attempt.get("status")
        if kind == "in_progress":
            claimed = pipeline_health._local_datetime(attempt.get("claimed_at"), dt.timezone.utc)
            if not reference or not claimed or (reference - claimed).total_seconds() <= pipeline_health.STALE_CLAIM_SECONDS:
                continue
            kind = "stale_in_progress"
        app = matched.get(attempt.get("application_id"))
        if kind not in targets or app is None:
            continue
        key = explorer.opaque_key(app.get("application_id"))
        if key:
            entry = targets[kind].setdefault(key, {
                "company": _display(_as_dict(app.get("row")).get("company"), "Company unknown"),
                "role": _display(_as_dict(app.get("row")).get("role"), "Role unknown"),
                "href": "/jobs/applications/{}".format(key), "attempt_count": 0})
            entry["attempt_count"] += 1
    return {kind: list(entries.values()) for kind, entries in targets.items()}


def _today_task_rows(report, queue_check_targets):
    attempts = _as_dict(report.get("attempts"))
    tasks, unmatched = {}, {}
    for kind in ("outcome_unknown", "stale_in_progress"):
        total = attempts.get(kind)
        if type(total) is not int or total <= 0:
            continue
        targets = _as_dict(queue_check_targets).get(kind, [])
        matched = 0
        for target in targets if isinstance(targets, list) else []:
            if not isinstance(target, dict) or not target.get("href"):
                continue
            count = target.get("attempt_count")
            count = count if type(count) is int and count > 0 else 1
            matched += count
            task = tasks.setdefault(target["href"], {
                "company": target.get("company", "Company unknown"),
                "role": target.get("role", "Role unknown"), "href": target["href"],
                "attempts": {"outcome_unknown": 0, "stale_in_progress": 0}})
            task["attempts"][kind] += count
        if type(total) is int and total > matched:
            unmatched[kind] = total - matched
    ordered = sorted(tasks.values(), key=lambda task: (
        0 if task["attempts"]["outcome_unknown"] else 1,
        task["company"].casefold(), task["role"].casefold(), task["href"]))
    return ordered, unmatched


def _render_today_tasks(report, queue_check_targets, queue_href, task_data=None):
    if task_data is None:
        tasks, unmatched = _today_task_rows(report, queue_check_targets)
    else:
        tasks, unmatched = task_data["rows"], task_data["unmatched"]
    unmatched_count = sum(unmatched.values())
    parts = []
    for kind, label in (("outcome_unknown", "outcome-unknown"),
                        ("stale_in_progress", "stalled")):
        count = unmatched.get(kind, 0)
        if count:
            parts.append("{} {} {}".format(count, label, "attempt" if count == 1 else "attempts"))
    total_attempts = sum(
        task["attempts"][kind] for task in tasks for kind in task["attempts"])
    total_attempts += sum(unmatched.values())
    if not tasks and not unmatched:
        return "", 0, {}
    out = ["<section class='application-tasks' aria-labelledby='task-heading'>"
           "<h2 id='task-heading'>{}</h2>".format(
               "Applications to check" if tasks else "Queue evidence to inspect")]
    if tasks:
        out.append("<p class='task-count'>{} identified application{} · {} queue attempt{}</p>".format(
            len(tasks), "" if len(tasks) == 1 else "s", total_attempts,
            "" if total_attempts == 1 else "s"))
        def render_tasks(rows, start=1):
            rendered = ["<ol class='application-task-list' start='{}'>".format(start)]
            for task in rows:
                reasons = []
                for kind, label in (("outcome_unknown", "Outcome unverified"),
                                    ("stale_in_progress", "Stalled attempt")):
                    count = task["attempts"][kind]
                    if count:
                        reasons.append("{} · {} {}".format(
                            label, count, "attempt" if count == 1 else "attempts"))
                rendered.append(
                    "<li class='application-task'><div class='task-identity'>"
                    "<strong>{}</strong><span class='task-role'>{}</span>"
                    "<span class='task-reason'>{}</span></div>"
                    "<a class='task-link' href='{}'>View application</a></li>".format(
                        _e(task["company"]), _e(task["role"]), _e("; ".join(reasons)),
                        _e(task["href"])))
            return "".join(rendered) + "</ol>"
        out.append(render_tasks(tasks[:3]))
        if len(tasks) > 3:
            more = len(tasks) - 3
            out.append("<details class='more-tasks'><summary>See {} more application{}</summary>{}</details>".format(
                more, "" if more == 1 else "s", render_tasks(tasks[3:], start=4)))
    elif not unmatched:
        out.append("<p class='task-count'>No attributable application needs inspection.</p>")
    if unmatched:
        details = " and ".join(parts)
        out.append("<p class='unmatched-task'>{} queue attempt{} {} no identified application "
                   "({}). <a href='{}'>Inspect queue records</a>.</p>".format(
                       unmatched_count, "" if unmatched_count == 1 else "s",
                       "has" if unmatched_count == 1 else "have",
                       _e(details), _e(queue_href)))
    out.append("</section>")
    return "".join(out), len(tasks), unmatched


def build_today_view_model(data):
    """Build the Today page's JSON-safe labels and values from shared dashboard data."""
    report = _as_dict(data.get("today"))
    confirmed_today = data.get("confirmed_today")
    sources = _as_dict(data.get("sources"))
    snapshot = {"sources": sources, "facts": data.get("facts", {})}
    confirmed = None
    observed = None
    coverage = "unknown"
    if isinstance(confirmed_today, dict):
        coverage = _analytics_coverage(
            confirmed_today, "confirmed_submissions", snapshot)
        observed = _as_dict(confirmed_today.get("observed_totals")).get(
            "confirmed_submissions")
        confirmed = _as_dict(confirmed_today.get("totals")).get(
            "confirmed_submissions")

    task_rows, unmatched = _today_task_rows(
        report, _as_dict(data.get("queue_check_targets")))
    unmatched_count = sum(unmatched.values())
    attempts = _as_dict(report.get("attempts"))
    has_attempt_check = any(
        type(attempts.get(key)) is int and attempts[key] > 0
        for key in ("outcome_unknown", "stale_in_progress"))
    if task_rows:
        headline = "{} application{} {} checking".format(
            len(task_rows), "" if len(task_rows) == 1 else "s",
            "needs" if len(task_rows) == 1 else "need")
        context = "Recorded queue outcomes or completion need review."
    elif unmatched_count:
        headline = "{} queue attempt{} {} checking".format(
            unmatched_count, "" if unmatched_count == 1 else "s",
            "needs" if unmatched_count == 1 else "need")
        context = "The application is unidentified; inspect the queue evidence."
    elif coverage == "complete" and confirmed is not None:
        headline = "{} confirmed submission{} today".format(
            confirmed, "" if confirmed == 1 else "s")
        context = ""
    elif coverage == "stale":
        headline = "Submission count unverified"
        context = "Submission evidence is stale; today's count may have changed."
    elif coverage == "unavailable":
        headline = "Submission records unavailable"
        context = "No usable submission evidence is available for today."
    else:
        headline = "Submission count unverified"
        context = ("Submission evidence is partial; today's count may be incomplete."
                   if coverage == "partial" else
                   "Submission coverage is unknown; no zero is inferred.")

    queue_source = _as_dict(sources.get("queue"))
    queue_state, queue_state_label = _state(queue_source.get("status"))
    ready = _as_dict(report.get("ready_buffer")).get("queued")
    if queue_state == "stale" and ready is not None:
        ready_label = "Last recorded queue count"
        ready_note = "{} · stale source".format(
            _age_seconds(queue_source.get("age_seconds")))
    elif queue_state == "stale":
        ready_label = "Queue count unavailable"
        ready_note = "Stale source · {}".format(
            _age_seconds(queue_source.get("age_seconds")))
    else:
        ready_label = {"fresh": "Ready in queue",
                       "unavailable": "Queue count unavailable",
                       "unknown": "Queue count unknown"}[queue_state]
        ready_note = (_age_seconds(queue_source.get("age_seconds"))
                      if queue_state == "fresh" else "Count not available")
    if ready is None:
        ready = "Unavailable" if queue_state == "unavailable" else "Unknown"
    if queue_state == "stale" and has_attempt_check:
        context = "Queue data is stale; recorded checks may have changed."
    confirmed_label = (
        "{} confirmed today".format(confirmed)
        if coverage == "complete" and confirmed is not None else
        "Not verified today" if coverage == "stale" and observed is not None else
        "At least {} recorded".format(observed) if observed else
        "Unavailable" if coverage == "unavailable" else
        "Unknown · {} coverage".format(coverage))
    if coverage == "stale" and observed is None:
        confirmed_label = "Unknown · stale evidence"
    reporting_day = (_visible_date(report.get("as_of"))
                     if report.get("as_of") else "Unknown")
    reporting_zone = _display(report.get("timezone"), "unknown", 80)
    goal_value = _as_dict(report.get("submission_goal")).get("target")
    progress_note = "Daily submission goal: {} · reporting day: {} ({})".format(
        _count(goal_value), reporting_day, reporting_zone)
    confirmation_scope = (
        "Confirmed means an exact manifest confirmation for this reporting date.")
    if coverage == "stale" and observed is not None:
        confirmation_scope = (
            "Last recorded value: {} confirmed. The source is stale, so this is "
            "not today's count. {}").format(_count(observed), confirmation_scope)

    queue_href = ("/jobs/system-health/#source-queue"
                  if "queue" in sources else "/jobs/system-health/")
    rendered_tasks = []
    for task in task_rows:
        statuses = []
        for kind, label, state, icon_name in (
                ("outcome_unknown", "Outcome unverified", "unknown", "circle-help"),
                ("stale_in_progress", "Stalled attempt", "stale", "clock")):
            count = task["attempts"][kind]
            if count:
                statuses.append({
                    "label": "{} · {} {}".format(
                        label, count, "attempt" if count == 1 else "attempts"),
                    "state": state, "icon": icon_name})
        rendered_tasks.append({
            "company": task["company"], "role": task["role"],
            "href": task["href"].replace(
                "/jobs/applications/", "/jobs/applications/", 1),
            "link_label": "View application for {}".format(task["company"]),
            "statuses": statuses})
    status_parts = []
    for kind, label in (("outcome_unknown", "outcome-unknown"),
                        ("stale_in_progress", "stalled")):
        count = unmatched.get(kind, 0)
        if count:
            status_parts.append("{} {} {}".format(
                count, label, "attempt" if count == 1 else "attempts"))
    unmatched_task = None
    if unmatched_count:
        unmatched_task = {
            "label": "{} queue attempt{} {} no identified application ({})".format(
                unmatched_count, "" if unmatched_count == 1 else "s",
                "has" if unmatched_count == 1 else "have",
                " and ".join(status_parts)),
            "href": queue_href, "link_label": "Inspect queue records",
            "state": "unknown", "icon": "circle-alert"}

    def stat(label, value, display, state, state_label, info):
        if state == "stale":
            value_state = "stale"
        elif state == "unavailable":
            value_state = "unavailable"
        elif state == "partial":
            value_state = "partial"
        elif state == "unknown" or value is None:
            value_state = "unknown"
        else:
            value_state = "known"
        return {"label": label, "value": value, "display": display,
                "state": state, "value_state": value_state,
                "state_label": state_label, "note": None,
                "info": info,
                "info_aria_label": "Information about {}".format(label)}

    confirmed_value = (observed if coverage in ("stale", "partial") else
                       confirmed if coverage == "complete" else None)
    if type(confirmed_value) is not int or confirmed_value < 0:
        confirmed_value = None
    if coverage == "complete" and type(confirmed) is int and confirmed >= 0:
        submitted_state = "zero" if confirmed == 0 else "complete"
        submitted_display = str(confirmed)
        submitted_state_label = "Verified zero" if confirmed == 0 else "Confirmed"
    elif coverage == "stale":
        submitted_state = "stale"
        submitted_display = "Not verified today" if observed is not None else "Unknown"
        submitted_state_label = "Stale"
    elif coverage == "unavailable":
        submitted_state, submitted_display, submitted_state_label = (
            "unavailable", "Unavailable", "Unavailable")
    elif coverage == "partial":
        submitted_state = "partial"
        submitted_display = ("At least {}".format(observed)
                             if type(observed) is int and observed > 0 else "Unknown")
        submitted_state_label = "Partial coverage"
    else:
        submitted_state, submitted_display, submitted_state_label = (
            "unknown", "Unknown", "Unknown coverage")
    submitted_info = (
        "Counts exact manifest confirmations for {} ({}). A recorded application "
        "date does not confirm a submission.").format(reporting_day, reporting_zone)
    if coverage == "stale":
        stale_value = _count(observed) if observed is not None else "unknown"
        submitted_info += (
            " Last recorded value {} is historical, not today's count.").format(
                stale_value)
    elif coverage == "partial":
        submitted_info += " Coverage is partial; no complete count is inferred."
    elif coverage == "unknown":
        submitted_info += " Unknown coverage does not establish a zero."
    submitted = stat("Submitted today", confirmed_value, submitted_display,
                     submitted_state, submitted_state_label, submitted_info)

    goal_number = (goal_value if type(goal_value) is int and goal_value >= 0
                   else None)
    goal_display = _count(goal_number) if goal_number is not None else "Not set"
    goal_state = "configured" if goal_number is not None else "unknown"
    goal_info = (
        "Daily submission goal: {}. Reporting day: {} ({}).".format(
            goal_display, reporting_day, reporting_zone)
        if goal_number is not None else
        "No daily submission goal is set. Reporting day: {} ({}).".format(
            reporting_day, reporting_zone))
    daily_goal = stat(
        "Daily goal", goal_number, goal_display, goal_state,
        None, goal_info)

    queue_value = (ready if queue_state in ("fresh", "stale")
                   and type(ready) is int and ready >= 0 else None)
    if queue_state == "stale":
        queue_display = ("Last recorded {}".format(queue_value)
                         if queue_value is not None else "Not verified")
        queue_label = "Stale"
        queue_info = (
            "Shows items recorded as ready in the queue. The last recorded value is "
            "historical because this source is stale. Source age is in System health.")
    elif queue_state == "fresh":
        queue_state = "zero" if queue_value == 0 else "fresh"
        queue_display = str(queue_value) if queue_value is not None else "Unknown"
        queue_label = "Verified zero" if queue_state == "zero" else "Current"
        queue_info = (
            "Shows items recorded as ready in the queue. Source freshness is listed "
            "in the top bar.")
    else:
        queue_display = "Unavailable" if queue_state == "unavailable" else "Unknown"
        queue_label = queue_state_label
        queue_info = (
            "Shows items recorded as ready in the queue. Source status is listed "
            "in the top bar.")
    queue_stat = stat(
        "Queue", queue_value, queue_display, queue_state, queue_label, queue_info)
    try:
        reporting_year = dt.date.fromisoformat(report.get("as_of")).year
    except (TypeError, ValueError):
        reporting_year = None
    recent_rows = _recent_application_view_rows(
        data.get("applications", []), reporting_year=reporting_year)
    return {
        "title": "Today",
        "tasks": {
            "heading": "Check {} application{}".format(
                len(rendered_tasks), "" if len(rendered_tasks) == 1 else "s"),
            "empty_text": "No applications need checking.",
            "has_items": bool(rendered_tasks),
            "initial": rendered_tasks[:3], "more": rendered_tasks[3:],
            "more_label": ("Show {} more".format(len(rendered_tasks) - 3)
                           if len(rendered_tasks) > 3 else None),
            "less_label": "Show fewer", "unmatched": unmatched_task,
        },
        "stats": {"submitted_today": submitted, "daily_goal": daily_goal,
                  "queue": queue_stat},
        "recent": {"heading": "Recent applications",
                    "info": "Dates are recorded application dates, not confirmed submissions.",
                    "info_aria_label": "Information about recent application dates",
                    "has_rows": bool(recent_rows), "rows": recent_rows},
        "task_data": {"rows": task_rows, "unmatched": unmatched},
        "classic": {
            "headline": headline, "context": context,
            "confirmed_label": confirmed_label, "progress_note": progress_note,
            "confirmation_scope": confirmation_scope,
            "queue_label": ("Last recorded queue count" if queue_state == "stale"
                            else ready_label),
            "queue_value": ready, "queue_note": ready_note,
            "queue_href": queue_href,
        },
    }


def _render_today(report, confirmed_today, snapshot, queue_check_targets=None,
                  view_model=None):
    if view_model is None:
        view_model = build_today_view_model({
            "today": report,
            "confirmed_today": confirmed_today,
            "sources": _as_dict(snapshot.get("sources")),
            "queue_check_targets": queue_check_targets or {},
            "applications": [],
        })
    classic = view_model["classic"]
    task_html, _task_count, _unmatched = _render_today_tasks(
        report, queue_check_targets or {}, classic["queue_href"],
        task_data=view_model["task_data"])
    out = ["<div class='edition-lead'><h1 class='edition-headline' id='page-heading'>Today</h1>"
           "<p class='edition-context'>{}</p></div>".format(
               _e(classic["headline"] + (
                   ". " + classic["context"] if classic["context"] else "."))),
           task_html,
           "<dl class='edition-progress'><div><dt>Submission progress</dt><dd>{}</dd>"
           "<small>{}</small><small>{}</small></div><div><dt>{}</dt><dd>{}</dd>"
           "<small>{}</small></div></dl>".format(
               _e(classic["confirmed_label"]), _e(classic["progress_note"]),
               _e(classic["confirmation_scope"]), _e(classic["queue_label"]),
               _e(classic["queue_value"]), _e(classic["queue_note"]))]
    return "".join(out)

def _recent_application_view_rows(applications, reporting_year=None):
    """Return the five latest canonical records using their recorded dates."""
    canonical = [row for row in applications
                 if isinstance(row, dict) and row.get("application_key")]

    def recent_key(row):
        try:
            date = dt.date.fromisoformat(row.get("applied_date"))
        except (TypeError, ValueError):
            date = None
        return (date is None, -(date.toordinal() if date else 0),
                str(row.get("company") or "").casefold(),
                str(row.get("role") or "").casefold())

    rows = sorted(canonical, key=recent_key)[:5]
    result = []
    for row in rows:
        applied_date = row.get("applied_date")
        try:
            parsed_date = dt.date.fromisoformat(applied_date)
        except (TypeError, ValueError):
            parsed_date = None
        if parsed_date is None:
            display_date = _visible_date(applied_date) if applied_date else "Date not recorded"
        else:
            display_date = "{} {}".format(parsed_date.day, parsed_date.strftime("%b"))
            if reporting_year != parsed_date.year:
                display_date += " {}".format(parsed_date.year)
        result.append({
            "company": row.get("company", "Company unknown"),
            "role": row.get("role", "Role unknown"),
            "href": "/jobs/applications/{}".format(row["application_key"]),
            "react_href": "/jobs/applications/{}".format(row["application_key"]),
            "link_label": "View application details for {}".format(
                row.get("company", "Company unknown")),
            "recorded_date": ("Recorded " + _visible_date(applied_date)
                              if applied_date else "Date not recorded"),
            "display_date": display_date,
            "applied_date": applied_date,
            "status": row.get("status", "Unknown / unmatched"),
        })
    return result


def _render_recent_applications(applications, sources, view_rows=None):
    """Render canonical records from the shared Today view model."""
    rows = (view_rows if view_rows is not None else
            _recent_application_view_rows(applications))
    if not rows:
        return ""

    tracker_state = _state(_as_dict(_as_dict(sources).get("tracker")).get("status"))[0]
    out = ["<section class='recent-applications' aria-labelledby='recent-heading'>"
           "<h2 id='recent-heading'>Recent applications</h2>"]
    if tracker_state == "stale":
        out.append("<p class='caveat recent-note'>Application tracker evidence is stale; recorded stages may have changed.</p>")
    elif tracker_state == "unavailable":
        out.append("<p class='caveat recent-note'>Application tracker evidence is unavailable.</p>")
    out.append("<ol class='recent-list'>")
    for row in rows:
        out.append("<li><div class='recent-identity'><a href='{}'>{}</a>"
                   "<span class='role'>{}</span></div><span class='badge'>{}</span>".format(
                       _e(row["href"]),
                       _e(row.get("company", "Company unknown")),
                       _e(row.get("role", "Role unknown")),
                       _e(row.get("status", "Unknown / unmatched"))))
        if row.get("applied_date"):
            out.append("<span class='recent-date'>Recorded application date {}</span>".format(
                _submitted_date(row["applied_date"])))
        out.append("</li>")
    return "".join(out) + "</ol></section>"

def _analytics_coverage(report, metric, snapshot):
    coverage = _as_dict(report.get("metrics")).get(metric)
    facts = _as_dict(snapshot.get("facts"))
    sources = _as_dict(snapshot.get("sources"))
    if metric == "confirmed_submissions":
        relevant = [sources.get("snapshots", {})]
    elif metric == "recorded_claims":
        relevant = [sources.get("tracker", {}), sources.get("queue", {})]
    else:
        activity = facts.get("activity_coverage")
        if not isinstance(activity, dict) or activity.get("complete") is not True:
            return "unknown"
        relevant = [sources[key] for key in ("activities", "activity") if key in sources]
    states = [row.get("status", "unavailable") for row in relevant if isinstance(row, dict)]
    if states and all(state == "unavailable" for state in states):
        return "unavailable"
    if coverage != "complete":
        return "partial"
    if "stale" in states:
        return "stale"
    return "complete"


def _chart_interval_label(item):
    start, end = item.get("start"), item.get("end")
    if not start:
        return "Unknown date"
    if end == start:
        return start
    return "{} to {}".format(start, end)


def _short_interval_label(item):
    """Use readable calendar dates while retaining ISO values in machine text."""
    try:
        start = dt.date.fromisoformat(item.get("start") or "")
        end = dt.date.fromisoformat(item.get("end") or "")
    except ValueError:
        return _chart_interval_label(item)
    def fmt(day):
        return "{} {} {}".format(day.day, day.strftime("%b"), day.year)
    if end == start:
        return fmt(start)
    return "{} \u2013 {}".format(fmt(start), fmt(end))


def _column_label(item, granularity):
    """Use the bin start on the axis and retain the precise interval in the link."""
    try:
        start = dt.date.fromisoformat(item["start"])
    except (KeyError, TypeError, ValueError):
        return "<span>Unknown date</span>"
    if granularity == "month":
        return "<span>{}</span><span>{}</span>".format(_e(start.strftime("%b")), start.year)
    return "<span>{}</span><span>{}</span>".format(start.day, _e(start.strftime("%b")))


def _stage_label(stage):
    """Readable stage name; raw keys such as new_status become 'New status'."""
    text = str(stage).replace("_", " ").strip()
    return text[:1].upper() + text[1:] if text else "Unknown"


def _render_metric_chart(report, snapshot, metric, title, state=None, *, limit=None, trend=False, hide_empty=False):
    import dashboard_charts
    state = state or explorer.parse_query("")
    items = report.get("series", [])
    items = items[-limit:] if limit else items
    status = _analytics_coverage(report, metric, snapshot)
    selected_population = _as_dict(report.get("applications")).get("selected_count", 0)
    observed_total = _as_dict(report.get("observed_totals")).get(metric, 0)
    complete_total = _as_dict(report.get("totals")).get(metric)
    granularity = report.get("period", {}).get("granularity", "unknown")
    chart_id = "chart-{}{}".format(metric, "-trend" if trend else "")
    out = ["<section class='panel bar-chart' aria-labelledby='{}'>".format(_e(chart_id)),
           "<h2 id='{}'>{}</h2>".format(_e(chart_id), _e(title))]

    def empty_chart(message):
        if hide_empty:
            return ""
        sources = _as_dict(snapshot.get("sources"))
        targets = {"confirmed_submissions": ("snapshots", "submission snapshot"),
                   "recorded_claims": ("queue", "submission records"),
                   "initial_tailoring": ("activities", "application activity"),
                   "retailoring": ("activities", "application activity")}
        source_name, label = targets.get(metric, (None, "source"))
        if metric in ("initial_tailoring", "retailoring") and source_name not in sources:
            source_name = "activity" if "activity" in sources else source_name
        href = ("/jobs/system-health/#source-{}".format(_e(source_name))
                if source_name in sources else "/jobs/system-health/")
        link = " <a href='{}'>Review {} source health</a>".format(_e(href), _e(label))
        return ("<section class='metric-notice' aria-labelledby='{}'><h2 id='{}'>{}</h2>"
                "<p class='empty' role='status'>{}{}{}</p></section>").format(
                    _e(chart_id), _e(chart_id), _e(title), _e(message),
                    "" if message.endswith(".") else ".", link)

    if status == "unavailable":
        return empty_chart("This metric is unavailable; no zero is inferred.")
    if selected_population == 0 and not (report.get("period", {}).get("name") == "alltime"
                                         and snapshot.get("facts", {}).get("applications")):
        return empty_chart("No applications with dated evidence are in this range.")
    if status in ("partial", "unknown"):
        label = status.capitalize()
        if not observed_total:
            return empty_chart("{} coverage · no observations (not a confirmed zero).".format(label))
        out.append("<p class='caveat' role='status'>{} coverage · observed counts only.</p>".format(label))
    elif status == "stale":
        if not observed_total:
            return empty_chart("Stale data · no counts to chart from this snapshot.")
        out.append("<p class='caveat' role='status'>Stale data · last observed values.</p>")
    elif complete_total == 0:
        out.append("<p class='meta' role='status'>Complete coverage · genuine zero observations.</p>")
    if not items:
        return empty_chart("No dated observations are available for this chart.")
    plot_items = items if trend else items[-12:]

    def interval_value(item):
        value = _as_dict(item.get("observed_values")).get(metric)
        if type(value) is not int or value < 0:
            return None
        if status in ("partial", "unknown") and value == 0:
            return None
        return value

    values = [interval_value(item) for item in plot_items]
    max_value = max([value for value in values if value is not None] + [1])
    if trend:
        plot = []
        for index, item in enumerate(items):
            value = interval_value(item)
            x = 42 + int(index * 676 / max(1, len(items) - 1))
            y = 142 - int(value / max_value * 100) if value is not None else None
            plot.append((x, y, item, value))
        out.append("<svg class='trend-chart' role='img' aria-label='{} line chart; unknown intervals are gaps and exact values are in the data table' viewBox='0 0 760 190' xmlns='http://www.w3.org/2000/svg'>".format(
            _e(title)))
        segment = []
        for x, y, _item, value in plot + [(None, None, None, None)]:
            if value is not None:
                segment.append((x, y))
            elif segment:
                if len(segment) > 1:
                    out.append("<polyline points='{}'/>".format(
                        _e(" ".join("{},{}".format(px, py) for px, py in segment))))
                segment = []
        for index, (x, y, item, value) in enumerate(plot):
            month = item.get("key", "")[:7]
            try:
                month = dt.date.fromisoformat(month + "-01").strftime("%b %y")
            except ValueError:
                pass
            if value is None:
                out.append("<text class='unknown-interval' x='{}' y='{}' text-anchor='middle'>?</text>"
                           "<text x='{}' y='176' text-anchor='middle'>{}</text>".format(
                               x, 30 if index % 2 == 0 else 46, x, _e(month)))
                continue
            ids = dashboard_charts.metric_application_ids(report, metric, item.get("start"), item.get("end"))
            href = explorer.query_href(state, metric=metric, **{"from": item.get("start"), "to": item.get("end"), "page": 1, "company": None}) if ids else None
            count = str(value) if status in ("complete", "stale") else "≥ {}".format(value)
            dense = " class='dense-label'" if len(plot) > 5 and index not in (0, len(plot) - 1) and index % 3 else ""
            point = ("<circle cx='{}' cy='{}' r='6'><title>{}: {}</title></circle><text{} x='{}' y='{}' text-anchor='middle'>{}</text>"
                     "<text{} x='{}' y='176' text-anchor='middle'>{}</text>").format(
                         x, y, _e(_chart_interval_label(item)), _e(count), dense,
                         x, max(26, y - 13), _e(count), dense, x, _e(month))
            out.append("<a href='{}' tabindex='0' aria-label='{}: {} applications; open matching applications'>{}</a>".format(
                _e(href), _e(_chart_interval_label(item)), _e(len(ids)), point) if href else point)
        out.append("</svg>")
    else:
        if len(items) > len(plot_items):
            out.append("<p class='meta'>Latest 12 intervals shown. Chart data covers the full range.</p>")
        out.append("<div class='chart-bars' role='list' aria-label='{}' style='--bins:{};--mobile-bins:{}'>".format(
            _e(title), len(plot_items), min(6, len(plot_items))))
        for item in plot_items:
            value = interval_value(item)
            label = _chart_interval_label(item)
            app_ids = dashboard_charts.metric_application_ids(
                report, metric, item.get("start"), item.get("end")) if item.get("start") and item.get("end") else []
            href = explorer.query_href(state, metric=metric, **{"from": item.get("start"),
                 "to": item.get("end"), "page": 1, "company": None}) if app_ids else None
            height = max(3, int(value / max_value * 100)) if value else 0
            count_label = ("Unknown" if value is None else
                           str(value) if status in ("complete", "stale") else "≥ {} observed".format(value))
            description = "{}: {}".format(label, count_label)
            link_open = ("<a class='chart-track' aria-label='{}, open matching applications' href='{}'>".format(
                _e(description), _e(href)) if href else
                "<div class='chart-track' role='img' aria-label='{}'>".format(_e(description)))
            link_close = "</a>" if href else "</div>"
            count = ("?" if value is None else
                     str(value) if status in ("complete", "stale") else "≥{}".format(value))
            out.append("<div role='listitem' title='{}'>{}<span class='chart-count' aria-hidden='true'>{}</span>"
                       "<span class='chart-column{}' aria-hidden='true'><span class='chart-fill{}' style='--bar-height:{}%'></span></span>"
                       "<span class='chart-label' aria-hidden='true'>{}</span>{}</div>".format(
                           _e(description), link_open, _e(count),
                           " chart-unknown" if value is None else "",
                           " partial" if status in ("partial", "unknown") else "", height,
                           _column_label(item, granularity), link_close))
        out.append("</div>")
    out.append("<details class='chart-data'><summary>Chart data</summary><div class='data-table-wrap'><table><caption>{} · Singapore dates</caption><thead><tr><th scope='col'>Interval</th><th scope='col'>Observed</th><th scope='col'>Coverage</th><th scope='col'>Applications</th></tr></thead><tbody>".format(_e(title)))
    for item in items:
        value = interval_value(item)
        ids = dashboard_charts.metric_application_ids(report, metric, item.get("start"), item.get("end"))
        link = explorer.query_href(state, metric=metric, **{"from": item.get("start"),
             "to": item.get("end"), "page": 1, "company": None}) if ids else None
        label = _short_interval_label(item)
        app_count = len(ids)
        app_html = "<a href='{}'>{} applications</a>".format(_e(link), app_count) if link else "{} applications".format(app_count)
        observed_label = ("Unknown" if value is None else
                          ("≥ " if status not in ("complete", "stale") else "") + str(value))
        out.append("<tr><th scope='row' title='{}'>{}</th><td class='numeric'>{}</td><td>{}</td><td class='numeric'>{}</td></tr>".format(
            _e(_chart_interval_label(item)), _e(label), _e(observed_label), _e(status), app_html))
    out.append("</tbody></table></div></details></section>")
    return "".join(out)


def _render_range_form(state):
    out = ["<nav class='range-options' aria-label='Time range'>"]
    for value, label in (("last12weeks", "Last 12 weeks"), ("thisweek", "This week"),
                         ("thismonth", "This month"), ("last3months", "Last 3 months"),
                         ("alltime", "All time")):
        selected = " aria-current='true'" if state.get("period") == value else ""
        params = [("period", value)]
        if state.get("company"):
            params.append(("company", state["company"]))
        out.append("<a href='/jobs/analytics/?{}'{}>{}</a>".format(
            _e(urlencode(params)), selected, label))
    out.append("</nav><details{}><summary>Custom dates</summary>".format(
        " open" if state.get("period") == "custom" else ""))
    out.append("<form class='range-form' method='get' action='/jobs/analytics/'>"
               "<input type='hidden' name='period' value='custom'>"
               "<label>Start date <input type='date' name='start' required value='{}'></label>".format(
        _e(state.get("start") or "")))
    out.append("<label>End date <input type='date' name='end' required value='{}'></label>".format(
        _e(state.get("end") or "")))
    if state.get("company"):
        out.append("<input type='hidden' name='company' value='{}'>".format(_e(state["company"])))
    out.append("<button type='submit'>Apply range</button></form></details>")
    return "".join(out)


def _render_company_analytics(view, state):
    company_view = view["companies"]
    if not company_view.get("companies"):
        return "<p class='meta'>No classified companies in this range. Unresolved applications: {}.</p>".format(
            _e(company_view.get("unresolved_applications", 0)))
    out = ["<section class='panel'><p class='meta'>Counts of companies and applications in the selected range. Unresolved applications: {}.</p>".format(
        _e(company_view.get("unresolved_applications", 0)))]
    labels = (("size", "Company size"), ("footprint", "Footprint"), ("industry", "Industry"))
    out.append("<div class='chart-grid'>")
    for key, label in labels:
        out.append("<section><h4>{}</h4><ul class='dimension-list'>".format(_e(label)))
        rows = company_view["dimensions"].get(key, [])
        max_applications = max([row.get("applications", 0) for row in rows] + [1])
        if not rows:
            out.append("<li>No classified companies</li>")
        for row in rows:
            if key == "industry":
                width = int(row.get("applications", 0) * 100 / max_applications)
                out.append("<li class='industry-row'><span>{}</span><span>{} companies · {} applications</span><span class='industry-bar' role='img' aria-label='{}: {} companies and {} applications'><span style='width:{}%'></span></span></li>".format(
                    _e(row["label"]), _e(row["companies"]), _e(row["applications"]),
                    _e(row["label"]), _e(row["companies"]), _e(row["applications"]), width))
            else:
                out.append("<li><span>{}</span><span>{} companies · {} applications</span></li>".format(
                    _e(row["label"]), _e(row["companies"]), _e(row["applications"])))
        out.append("</ul></section>")
    out.append("</div><h4>Companies</h4><ul class='dimension-list'>")
    companies = company_view.get("companies", [])
    for row in companies[:20]:
        href = explorer.query_href(state, company=row["key"], page=1, metric=None,
                                  **{"from": None, "to": None})
        out.append("<li><a href='{}'>{}</a><span>1 company · {} applications</span></li>".format(
            _e(href), _e(row["label"]), _e(row["applications"])))
    if len(companies) > 20:
        out.append("<li>{} additional companies are omitted from this summary.</li>".format(len(companies) - 20))
    out.append("</ul></section>")
    return "".join(out)


def _render_runs(trace_report, page=1):
    source = _as_dict(trace_report.get("source"))
    state, state_label = _state(source.get("status"))
    collection = _as_dict(trace_report.get("collection"))
    incomplete = (state != "fresh" or source.get("coverage_status") in ("partial", "incomplete")
                  or collection.get("status") in ("partial", "incomplete"))
    all_runs = _ordered_runs(trace_report.get("runs", []))
    page_count = min(RUNS_MAX_PAGE, max(1, (len(all_runs) + RUNS_PAGE_SIZE - 1) // RUNS_PAGE_SIZE))
    page = min(max(1, page), page_count)
    runs = all_runs[(page - 1) * RUNS_PAGE_SIZE:page * RUNS_PAGE_SIZE]
    opening = ("Run history is unverified. Incomplete history cannot establish whether runs occurred."
               if incomplete else "Cached run records appear below, with failures and incomplete runs first.")
    if not runs:
        message = ("Run history is unverified; incomplete history cannot establish whether runs occurred."
                   if incomplete else "No run records were observed in this snapshot.")
        out = ["<p class='empty' role='status'>{} <a href='/jobs/system-health/#source-traces'>"
               "Inspect run history source</a></p>".format(_e(message)),
               "<details class='report-disclosure'><summary>Run collection details</summary>"
               "<p>Tool details are sanitized. Application and artifact joins remain unknown when the source cannot establish them; cost is not estimated.</p>"]
        if source.get("error_code") or collection:
            out.append("<dl class='key-value'>")
            for label, value in (("Source error code", source.get("error_code")),
                                 ("Collection status", collection.get("status"))):
                if value is not None:
                    out.append("<dt>{}</dt><dd>{}</dd>".format(
                        _e(label), _e(_display(value, "unknown", 80))))
            out.append("</dl>")
        return "".join(out) + "</details>"
    out = ["<p class='intro'>{}</p>".format(_e(opening)),
           "<p><span class='state {}'>Run history: {}</span></p>".format(
               state, _e(state_label)),
           "<details class='report-disclosure'><summary>How run history is collected</summary>"
           "<p>Tool details are sanitized. Application and artifact joins remain unknown when the source cannot establish them; cost is not estimated.</p>"]
    if source.get("error_code") or collection:
        out.append("<dl class='key-value'>")
        for label, value in (("Source error code", source.get("error_code")),
                             ("Collection status", collection.get("status"))):
            if value is not None:
                out.append("<dt>{}</dt><dd>{}</dd>".format(
                    _e(label), _e(_display(value, "unknown", 80))))
        out.append("</dl>")
    out.append("</details>")
    out.append("<p class='result-count' role='status'>{} runs · page {} of {}</p>".format(
        len(all_runs), page, page_count))
    if len(all_runs) > RUNS_MAX_PAGE * RUNS_PAGE_SIZE:
        out.append("<p class='caveat'>This view is limited to the first {} prioritized runs.</p>".format(
            RUNS_MAX_PAGE * RUNS_PAGE_SIZE))
    out.append("<div class='run-list'>")
    for run in runs:
        job = _display(run.get("job_id"), "Unknown job", 100)
        run_id = _display(run.get("run_id"), "Unknown run", 100)
        priority = _run_priority(run)
        label = {0: "Failure", 1: "Incomplete / unknown", 2: "Successful"}.get(priority, "Needs review")
        key = run_detail_key(run)
        heading = "{} · {}".format(_e(job), _e(run_id))
        if key:
            heading = "<a href='/jobs/runs/{}'>{}</a>".format(key, heading)
        out.append("<article class='run-card'><h3><span class='state'>{}</span> {}</h3>".format(
            _e(label), heading))
        out.append("<dl class='key-value'>")
        for label, key_name in (("Execution", "execution_result"),
                                ("Completion", "completion_status"),
                                ("Tool trace", "tool_trace_status")):
            out.append("<dt>{}</dt><dd>{}</dd>".format(
                _e(label), _e(_display(_run_field(run, key_name), "unknown", 100))))
        out.append("</dl><details><summary>Additional run evidence</summary>")
        attention = run.get("attention_codes") or []
        out.append("<p class='details'>Attention codes: {}</p>".format(
            _e(", ".join(_display(code, "unknown", 80) for code in attention) or "none")))
        out.append("<p><strong>Business result:</strong> {} · <strong>Application join:</strong> {} · <strong>Artifact join:</strong> {} · <strong>Delivery:</strong> {}</p></details>".format(
            *[_e(_display(run.get(key_name), "unknown", 80)) for key_name in
              ("business_result", "application_join_status", "artifact_join_status", "delivery_status")]))
        out.append("</article>")
    out.append("</div><nav class='pagination' aria-label='Run pages'>")
    if page > 1:
        out.append("<a href='/jobs/runs/?page={}'>Previous page</a>".format(page - 1))
    if page < page_count:
        out.append("<a href='/jobs/runs/?page={}'>Next page</a>".format(page + 1))
    out.append("</nav><details><summary>Run evidence notes</summary><p>Tool timeline details open on each run page. Cost is unavailable and is not estimated.</p></details>")
    return "".join(out)

def _render_run_detail(run):
    if run == "ambiguous":
        return "<p class='empty' role='status'>This run key matches multiple records. Return to Runs and choose a specific run.</p>"
    if run is None:
        return "<p class='empty' role='status'>Run details are unavailable in this snapshot.</p>"
    out = ["<p><a href='/jobs/runs/'>Back to runs</a></p>",
           "<section class='panel run-card'><h3>{} · {}</h3><dl class='key-value'>".format(
               _e(_display(run.get("job_id"), "Unknown job", 100)),
               _e(_display(run.get("run_id"), "Unknown run", 100)))]
    for label, key_name in (("Execution", "execution_result"),
                            ("Completion", "completion_status"),
                            ("Business result", "business_result"),
                            ("Tool trace", "tool_trace_status"),
                            ("Run duration (ms)", "duration_ms"),
                            ("Retry context", "retry_context"),
                            ("Started", "started_at"), ("Finished", "finished_at")):
        value = _run_field(run, key_name)
        if key_name.endswith("_ms") and (type(value) is not int or value < 0):
            value = "unknown"
        elif key_name.endswith("_at") and value:
            value = _visible_datetime(value)
        out.append("<dt>{}</dt><dd>{}</dd>".format(
            _e(label), _e(_display(value, "unknown", 100))))
    out.append("</dl><details><summary>Application and artifact joins</summary><dl class='key-value'>")
    for label, key_name in (("Application join", "application_join_status"),
                            ("Artifact join", "artifact_join_status"),
                            ("Delivery", "delivery_status")):
        out.append("<dt>{}</dt><dd>{}</dd>".format(
            _e(label), _e(_display(run.get(key_name), "unknown", 100))))
    out.append("</dl></details><p>Attention codes: {}</p></section>".format(
        _e(", ".join(_display(code, "unknown", 80)
                      for code in run.get("attention_codes", [])) or "none")))
    tools = run.get("tool_events") or []
    if tools:
        out.append("<section class='panel'><h3>Redacted tool timeline</h3>"
                   "<details><summary>What is included</summary><p>Only sanitized tool names, event times, durations, results, and retry context are shown. Raw arguments and output are omitted.</p></details><ol class='timeline'>")
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            duration = tool.get("duration_ms")
            if type(duration) is not int or duration < 0:
                duration = "unknown"
            out.append("<li><strong>{}</strong><p class='meta'>Tool call: {}</p><dl class='key-value'><dt>Started</dt><dd>{}</dd><dt>Finished</dt><dd>{}</dd><dt>Duration (ms)</dt><dd>{}</dd><dt>Result</dt><dd>{}</dd><dt>Retry context</dt><dd>{}</dd></dl></li>".format(
                _e(_display(tool.get("name"), "Unknown tool", 100)),
                _e(_display(tool.get("tool_call_id"), "unknown", 100)),
                 _e(_visible_datetime(tool.get("started_at") or tool.get("at"))),
                 _e(_visible_datetime(tool.get("finished_at"))),
                _e(_display(duration, "unknown", 40)),
                _e(_display(tool.get("result"), "unknown", 48)),
                _e(_display(tool.get("retry_context"), "unknown", 80))))
        out.append("</ol></section>")
    else:
        out.append("<p class='empty'>No redacted tool details are available for this run.</p>")
    return "".join(out)


def _render_quality(quality):
    unique = quality.get("unique_artifact_heads")
    first = _as_dict(quality.get("first_pass"))
    source_status = _as_dict(quality.get("source_status"))
    source_ages = _as_dict(quality.get("source_age_seconds"))
    unknown_versions = quality.get("unknown_decision_version_count")
    comparable_versions = quality.get("comparable_version_count")
    has_evidence = quality.get("evidence_available") is True
    model_counts = _as_dict(first.get("model"))
    owner_counts = _as_dict(first.get("owner"))
    model_known = sum(value for value in (model_counts.get("accepted"),
                                          model_counts.get("not_accepted"))
                      if type(value) is int and value >= 0)
    owner_known = sum(value for value in (owner_counts.get("accepted"),
                                          owner_counts.get("not_accepted"))
                      if type(value) is int and value >= 0)
    both_unknown = has_evidence and model_known == 0 and owner_known == 0
    if not has_evidence:
        summary = "Review evidence is unavailable in this snapshot."
    elif type(unique) is not int:
        summary = "The CV version count is unavailable."
    elif unique == 0:
        summary = "No CV versions have review records in this snapshot."
        if both_unknown and comparable_versions == 0:
            summary += " Mismatch comparison unavailable; both decisions are needed for the same version."
    elif type(unknown_versions) is int and unknown_versions:
        summary = "Review decisions are unknown for {} of {} CV versions.".format(
            unknown_versions, unique)
        if both_unknown and comparable_versions == 0:
            summary += " Mismatch comparison unavailable; both decisions are needed for the same version."
    elif type(unknown_versions) is int:
        summary = "Model and owner decisions are recorded for all {} CV versions.".format(unique)
    else:
        summary = "Decision completeness is unknown across {} CV versions.".format(unique)

    def freshness(label, key):
        state, state_label = _state(source_status.get(key))
        age = _age_seconds(source_ages.get(key))
        return "<span>{}: <span class='state {}'>{}</span> · {}</span>".format(
            _e(label), state, _e(state_label), _e(age))

    def count_label(values, key):
        value = values.get(key)
        return str(value) if type(value) is int and value >= 0 else "Unavailable"

    decision_groups = (("Model review", "model"), ("Your review", "owner"))
    out = ["<p class='intro'>{}</p>".format(_e(summary)),
           "<p class='quality-freshness'><span>Collection freshness</span>: {} · {}</p>".format(
               freshness("Model reviews", "reviews"),
               freshness("Your reviews", "preflight"))]
    table = ["<div class='data-table-wrap'><table class='review-comparison'><caption>Recorded review decisions</caption>"
             "<thead><tr><th scope='col'>Decision</th><th scope='col' class='numeric'>Model review</th>"
             "<th scope='col' class='numeric'>Your review</th></tr></thead><tbody>"]
    rows = (("Accepted", "accepted"), ("Not accepted", "not_accepted"),
            ("No recorded decision", "unknown"))
    for label, key in rows:
        cells = []
        for _column_label, group_key in decision_groups:
            values = _as_dict(first.get(group_key))
            value = count_label(values, key)
            rate = ""
            accepted = values.get("accepted")
            not_accepted = values.get("not_accepted")
            if (key == "accepted" and type(unique) is int and unique > 0
                    and type(accepted) is int and type(not_accepted) is int
                    and accepted + not_accepted > 0):
                rate = " <small class='decision-rate'>{:.1f}% of all versions</small>".format(
                    accepted / unique * 100)
            cells.append("<td class='numeric'>{}{}</td>".format(_e(value), rate))
        table.append("<tr><th scope='row'>{}</th>{}</tr>".format(_e(label), "".join(cells)))
    table.append("</tbody></table></div>")
    if both_unknown:
        out.append("<details class='report-disclosure review-counts'><summary>Review counts</summary>{}</details>".format(
            "".join(table)))
    else:
        out.extend(["<section class='quality-section'><h2>Review counts</h2>",
                    "".join(table), "</section>"])

    reasons = _as_dict(quality.get("rework_by_code"))
    if reasons:
        out.append("<section class='quality-section'><h2>Recorded rework reasons</h2><ul class='reason-list'>")
        for code, count in sorted(reasons.items()):
            out.append("<li>{} · {}</li>".format(_e(code), _e(count)))
        out.append("</ul></section>")

    if type(comparable_versions) is int and comparable_versions > 0:
        out.append("<section class='quality-section'><h2>Potential tailoring mismatches</h2>")
        out.append("<p>{} of {} comparable CV versions were accepted by the model and not accepted in your review.</p>".format(
            _e(count_label(quality, "potential_mistailor_heuristic")), comparable_versions))
        out.append("<details><summary>How to interpret this check</summary>"
                   "<p>A comparison needs an explicit accepted or not accepted decision from both the model and your review for the same CV version. Unknown decisions and older records without both decisions are excluded. This is a review cue, not a verified tailoring defect or an application match.</p>"
                   "<p>Model accepted, owner decision unknown: {}.</p></details></section>".format(
                       _e(count_label(quality, "mistailor_unknown_owner"))))
    elif not both_unknown:
        out.append("<section class='quality-section'><h2>Potential tailoring mismatches</h2>")
        if type(comparable_versions) is int:
            out.append("<p>Mismatch comparison unavailable. Both a model decision and your decision are needed for the same CV version.</p>")
        else:
            out.append("<p>Mismatch comparison unavailable. This snapshot lacks paired model and owner decisions for CV versions.</p>")
        out.append("<details><summary>How to interpret this check</summary>"
                   "<p>A comparison needs an explicit accepted or not accepted decision from both the model and your review for the same CV version. Unknown decisions and older records without both decisions are excluded. This is a review cue, not a verified tailoring defect or an application match.</p>"
                   "<p>Model accepted, owner decision unknown: {}.</p></details></section>".format(
                       _e(count_label(quality, "mistailor_unknown_owner"))))

    out.append("<details class='report-disclosure'><summary>How this is counted</summary>"
               "<p>The table reports first-pass decisions, counted once per unique artifact head. A head is a CV version in this evidence; it does not establish a distinct CV document or application. An accepted share uses all unique artifact heads as its denominator, including versions with no recorded decision. The share appears only when at least one accepted or not accepted decision is recorded.</p>"
               "<p>The mismatch comparison includes only versions with both decisions explicitly recorded as accepted or not accepted. Its review cue counts model accepted with your review not accepted; unknown decisions remain in the independent tables and are excluded from this comparison.</p>")
    interpretation = quality.get("interpretation")
    if interpretation:
        out.append("<p>{}</p>".format(_e(interpretation)))
    out.append("</details><details class='report-disclosure'><summary>Evidence details</summary>"
               "<p>Review or pre-submission records without a usable artifact head: {}</p>".format(
                   _e(count_label(quality, "unknown_head_records"))))
    provenance = Counter(quality.get("provenance_status_counts", {}))
    if provenance:
        out.append("<ul class='reason-list'>")
        for status, count in sorted(provenance.items()):
            out.append("<li>Provenance {} · {}</li>".format(_e(status), _e(count)))
        out.append("</ul>")
    else:
        out.append("<p class='meta'>Artifact provenance counts are unavailable.</p>")
    out.append("<p class='meta'>Artifact identifiers are omitted from this summary.</p></details>")
    return "".join(out)

def _render_funnel(report):
    out = ["<p class='intro'>Observed outcomes can overlap.</p><div class='cohorts'>"]
    for cohort in report.get("mature_cohorts", []):
        window = cohort.get("window_days", "?")
        coverage = _as_dict(cohort.get("coverage"))
        cutoff = cohort.get("cutoff_date")
        cutoff_label = _visible_date(cutoff) if cutoff else "Unknown"
        out.append("<article class='cohort'><h3>{}-day mature cohort</h3><p>Eligible applications: <strong>{}</strong></p><p>Submission cutoff: {} · event source: {}</p>".format(
            _e(window), _e(_count(cohort.get("eligible_denominator"))),
            _e(cutoff_label),
            _e(cohort.get("event_source_status", "unavailable"))))
        if coverage:
            out.append("<p>Event coverage: <strong>{}</strong></p>".format(
                _e(coverage.get("status", "unknown"))))
        else:
            out.append("<p>Event coverage: <strong>Unavailable</strong></p>")
        out.append("<dl class='key-value'>")
        numerator = _as_dict(cohort.get("observed_numerator"))
        rates = _as_dict(cohort.get("outcome_rates"))
        for name in ("callback", "oa", "interview", "offer", "other"):
            out.append("<dt>{}</dt><dd>{} · {}</dd>".format(
                _e(name.upper() if name == "oa" else name.capitalize()),
                _e(_count(numerator.get(name))), _e(_fmt_rate(rates.get(name)))))
        out.append("</dl><details><summary>Coverage and exclusion counts</summary>")
        exclusions = _as_dict(cohort.get("exclusions"))
        if exclusions:
            out.append("<dl class='key-value'>")
            for key, value in sorted(exclusions.items()):
                out.append("<dt>{}</dt><dd>{}</dd>".format(_e(key.replace("_", " ")),
                                                             _e(_count(value))))
            out.append("</dl>")
        if coverage.get("ledger"):
            ledger = coverage["ledger"]
            out.append("<p>Ledger coverage: complete={} · observed={} · last scan={}</p>".format(
                _e(_count(ledger.get("complete"))),
                _e(_display(ledger.get("observed_at"), "unknown", 48)),
                _e(_display(ledger.get("last_scan_at"), "unknown", 48))))
        out.append("<p class='caveat'>{}</p></details></article>".format(
            _e(cohort.get("coverage_caveat", "Coverage unknown."))))
    out.append("</div>")
    out.append("<details><summary>Data quality notes</summary><p>Identity conflicts: {}</p><p>{}</p><p>{}</p></details>".format(
        _e(_count(_as_dict(report.get("identity_diagnostics")).get("identity_conflict_count"))),
        _e(report.get("human_callback_rule", "Human callback origin is not established.")),
        _e(report.get("grouping_caveat", "Grouped rates are descriptive only."))))
    return "".join(out)


def _render_home(data):
    report = data["analytics"]["report"]
    today = data["today"]
    sources = data["sources"]
    snapshot = {"sources": sources, "facts": {}}
    today_view = build_today_view_model(data)
    home = [_render_edition_status(data.get("generated_at"), sources),
            "<div class='edition-brief'>",
            _render_today(today, data.get("confirmed_today"), snapshot,
                          data.get("queue_check_targets"), today_view),
            "</div>"]
    recent = _render_recent_applications(
        data.get("applications", []), sources, today_view["recent"]["rows"])
    if recent:
        home.append(recent)
    chart = _render_metric_chart(report, snapshot, "confirmed_submissions",
                                 "Weekly confirmed submissions", limit=12, hide_empty=True)
    if chart:
        period = _as_dict(report.get("period"))
        start = _visible_date(period.get("start")) if period.get("start") else "unknown"
        end = _visible_date(period.get("end")) if period.get("end") else "unknown"
        zone = _display(report.get("timezone"), "unknown", 80)
        home.append("<div class='edition-week'>{}<p class='meta'>Exact manifest confirmations · "
                    "{} to {} ({})</p></div>".format(chart, _e(start), _e(end), _e(zone)))
    home.append("<details class='report-disclosure'><summary>Data details</summary>")
    home.append("<p class='meta'>Reporting day: {} ({}). Follow-up due dates aren't tracked.</p>".format(
        _submitted_date(today.get("as_of")), _e(today.get("timezone", "unknown"))))
    blockers = _as_dict(today.get("blockers"))
    blocker_counts = _as_dict(blockers.get("by_code"))
    if blocker_counts or blockers.get("unclassified"):
        home.append("<p>Preparation blockers recorded: {}.</p>".format(
            _e(", ".join("{} {}".format(_stage_label(code), count)
                          for code, count in sorted(blocker_counts.items())) or "none")))
    home.append("<p>Queue attempt evidence is grouped by application where a unique tracker identity is available. "
                "Unmatched attempts remain linked to queue source records. <a href='/jobs/system-health/'>"
                "Inspect source health</a>.</p>")
    for metric, label in (("initial_tailoring", "Initial tailoring"),
                          ("retailoring", "Retailoring")):
        coverage = _as_dict(report.get("metrics")).get(metric)
        observed = _as_dict(report.get("observed_totals")).get(metric, 0)
        app_ids = set()
        for item in report.get("series", []):
            app_ids.update(item.get("application_ids", {}).get(metric, []))
        wording = ("{} recorded application-day observations across {} distinct applications".format(
                   observed, len(app_ids)) if coverage == "complete" else
                   "at least {} observed application-day observations across {} distinct applications".format(
                   observed, len(app_ids)) if observed else
                   "coverage unknown; no observations recorded in the cache")
        home.append("<p class='meta'>{}: {} in the last 12 weeks.</p>".format(
            _e(label), _e(wording)))
    home.append("<pre class='compact'>{}</pre></details>".format(_e(data["compact"])))
    return "".join(home)


def _render_applications_page(data):
    intro = ("<p class='intro'>Application records use their recorded stage. Unmatched queue attempts stay unknown. "
             "Timelines include dated submission claims and recorded events only.</p>")
    return intro + _render_applications(data["applications"], data["sankey"], data["sources"])


def _analytics_population_counts(data, report):
    """Describe the explorer rows and the distinct-ID populations used by analytics."""
    raw_rows = data.get("applications")
    rows = [row for row in raw_rows if isinstance(row, dict)] if isinstance(raw_rows, list) else []
    unmatched = sum(bool(row.get("attempt_summary")) for row in rows)
    population = _as_dict(report.get("applications"))
    return {
        "application_rows": len(rows),
        "tracker_records": len(rows) - unmatched,
        "unmatched_queue_attempts": unmatched,
        "analytics_tracked": population.get("canonical_count"),
        "selected_tracked": population.get("selected_count"),
        "all_time": _as_dict(report.get("period")).get("name") == "alltime",
    }


def _analytics_population_note(counts):
    def count(value):
        return str(value) if type(value) is int and value >= 0 else "unavailable"

    note = ("Applications table: {} rows ({} tracker records and {} unmatched queue attempts). "
            "Current-status groups: {} unique tracked application records across all dates.".format(
                count(counts.get("application_rows")), count(counts.get("tracker_records")),
                count(counts.get("unmatched_queue_attempts")),
                count(counts.get("analytics_tracked"))))
    if counts.get("all_time"):
        return note + " Submission activity uses all dates, including tracked applications without dates."
    return note + " Submission activity in this selected range uses {} tracked applications with dated evidence.".format(
        count(counts.get("selected_tracked")))


def _application_stage_icon(status):
    """Return an icon name alongside the visible stage word."""
    value = str(status or "").strip().casefold().replace(" ", "_")
    if value == "found":
        return "search"
    if value == "tailored":
        return "wand-sparkles"
    if value in ("to_apply", "todo", "not_applied"):
        return "clipboard-list"
    if value == "ready":
        return "clipboard-check"
    if value == "applied":
        return "circle-check"
    if value == "submitted":
        return "send"
    if value == "callback":
        return "phone"
    if value in ("recruiter", "info_requested", "rfi"):
        return "messages-square"
    if value in ("screen", "screening"):
        return "user-search"
    if value in ("oa", "assessment", "online_assessment", "hackerrank",
                 "codility", "test", "challenge"):
        return "file-code"
    if value in ("interview", "interviewing", "interviewed"):
        return "users"
    if value in ("offer", "offered"):
        return "handshake"
    if value in ("accepted", "signed"):
        return "badge-check"
    if value in ("rejected", "rejection", "withdrawn", "declined"):
        return "circle-x"
    if value in ("failed", "stalled", "stalled_attempt"):
        return "triangle-alert"
    if value == "blocked":
        return "octagon-pause"
    if value == "skipped":
        return "skip-forward"
    if value in ("queued", "pending"):
        return "clock"
    if value in ("in_progress", "working", "started", "syncing"):
        return "loader-circle"
    if value in ("outcome_unverified", "outcome_unknown"):
        return "circle-help"
    return "circle-dashed"


def _application_spa_href(state, **updates):
    return explorer.query_href(state, **updates).replace(
        "/jobs/applications/", "/jobs/applications/", 1)


def build_applications_view_model(snapshot, state):
    """Build a query-parity view model for the React Applications page."""
    import dashboard_charts

    data = build_snapshot_data(snapshot)
    selected, selection_note = dashboard_charts.filter_applications(
        snapshot, data["applications"], state)
    rows = explorer.filtered_rows(selected, state)
    total = len(rows)
    pages = max(1, (total + explorer.PAGE_SIZE - 1) // explorer.PAGE_SIZE)
    start = (state["page"] - 1) * explorer.PAGE_SIZE
    page_rows = rows[start:start + explorer.PAGE_SIZE]
    list_href = _application_spa_href(state)

    def view_row(row):
        application_key = row.get("application_key")
        detail_href = None
        if isinstance(application_key, str) and re.fullmatch(r"[0-9a-f]{64}", application_key):
            detail_href = "/jobs/applications/{}?{}".format(
                application_key, urlencode({"from": list_href}))
        return {
            "company": row.get("company", "Company unknown"),
            "role": row.get("role", "Role unknown"),
            "status": row.get("status", "Unknown / unmatched"),
            "status_icon": _application_stage_icon(row.get("status")),
            "source": row.get("source", "Unknown source"),
            "applied_date": row.get("applied_date"),
            "recorded_label": _submitted_date_text(row.get("applied_date")),
            "recorded_aria_label": (
                "Recorded {}".format(_submitted_date_text(row.get("applied_date")))
                if row.get("applied_date") else "Recorded date not recorded"),
            "application_key": application_key,
            "href": detail_href,
        }

    shown_rows = [view_row(row) for row in page_rows]
    search_rows = explorer.filtered_rows(selected, {**state, "stage": "all"})

    def stage_option(value, label):
        return {
            "value": value,
            "label": label,
            "icon": _application_stage_icon(label),
            "count": sum(1 for row in search_rows
                          if explorer.matches_stage(row, value)),
        }

    all_stages = {
        "value": "all",
        "label": "All stages",
        "icon": _application_stage_icon("Unknown stage"),
        "count": len(search_rows),
    }
    stage_groups = [{
        "label": group_label,
        "options": [stage_option(value, label)
                    for value, label in options],
    } for group_label, options in APPLICATION_STAGE_FILTER_GROUPS]

    grouped = _application_board_groups(
        rows, include_unmatched_attempts=(
            state["stage"] == "unmatched_queue_attempts"))
    board_stage = state["stage"]
    if board_stage == "all":
        stage_order = list(APPLICATION_BOARD_STAGE_ORDER)
        if "Unknown stage" in grouped:
            stage_order.append("Unknown stage")
    elif board_stage == "unknown_stage":
        stage_order = ["Unknown stage"]
    elif board_stage == "unmatched_queue_attempts":
        stage_order = ["Unmatched queue attempts"]
    else:
        stage_order = [board_stage]
    lanes = []
    for stage in stage_order:
        lane = _application_lane_key(stage)
        cards = grouped.get(stage, [])
        limit = state["loads"].get(lane, explorer.LANE_SIZE)
        aria_label = (
            "{} unmatched queue attempt{}".format(
                len(cards), "" if len(cards) == 1 else "s")
            if stage == "Unmatched queue attempts" else
            "{}: {} tracked application {}".format(
                stage, len(cards),
                "record" if len(cards) == 1 else "records"))
        lanes.append({
            "stage": stage,
            "icon": _application_stage_icon(stage),
            "aria_label": aria_label,
            "rows": [view_row(row) for row in cards[:limit]],
            "count": len(cards),
            "load_more_href": (
                _application_spa_href(
                    state, loads={**state["loads"],
                                  lane: min(10000, limit + explorer.LANE_SIZE)})
                if len(cards) > limit else None),
            "remaining": max(0, len(cards) - limit),
        })

    board_total = sum(lane["count"] for lane in lanes)
    unmatched_count = sum(1 for row in rows if row.get("attempt_summary"))
    if state["view"] == "board":
        count_label = (
            "{} unmatched queue attempt{}".format(
                board_total, "" if board_total == 1 else "s")
            if state["stage"] == "unmatched_queue_attempts" else
            "{} tracked application {}".format(
                board_total, "record" if board_total == 1 else "records"))
    elif state["stage"] == "unmatched_queue_attempts":
        count_label = "{} unmatched queue attempt{}".format(
            total, "" if total == 1 else "s")
    elif state["stage"] == "all" and unmatched_count:
        tracked_count = total - unmatched_count
        count_label = "{} application{} and {} unmatched queue attempt{}".format(
            tracked_count, "" if tracked_count == 1 else "s",
            unmatched_count, "" if unmatched_count == 1 else "s")
    else:
        count_label = "{} application{}".format(
            total, "" if total == 1 else "s")

    report = _as_dict(_as_dict(data.get("analytics")).get("report"))
    population_counts = _analytics_population_counts(data, report)
    population_note = None
    if (population_counts.get("unmatched_queue_attempts", 0)
            or population_counts.get("tracker_records")
            != population_counts.get("analytics_tracked")):
        def population_count(value):
            return (str(value) if type(value) is int and value >= 0
                    else "unknown")

        population_note = (
            "Rows include {} tracker records and {} unmatched queue attempts. "
            "Analytics status groups count {} unique tracked records.".format(
                population_count(population_counts.get("tracker_records")),
                population_count(population_counts.get("unmatched_queue_attempts")),
                population_count(population_counts.get("analytics_tracked"))))
    if selection_note:
        population_note = (selection_note if population_note is None
                           else population_note + " " + selection_note)

    company_direction = (
        "desc" if state["sort"] == "company" and state["dir"] == "asc" else "asc")
    role_direction = (
        "desc" if state["sort"] == "role" and state["dir"] == "asc" else "asc")
    company_current = state["sort"] == "company"
    role_current = state["sort"] == "role"
    company_sort_aria = (
        "Company, sorted {}. Activate to sort {}.".format(
            "ascending" if state["dir"] == "asc" else "descending",
            "descending" if state["dir"] == "asc" else "ascending")
        if company_current else "Sort by company ascending")
    role_sort_aria = (
        "Role, sorted {}. Activate to sort {}.".format(
            "ascending" if state["dir"] == "asc" else "descending",
            "descending" if state["dir"] == "asc" else "ascending")
        if role_current else "Sort by role ascending")
    current_page = min(state["page"], pages)
    return {
        "title": "Applications",
        "rows": shown_rows,
        "total": total,
        "count_label": count_label,
        "board_total": board_total,
        "population_note": population_note,
        "selection_note": selection_note,
        "view": state["view"],
        "query": state,
        "filters": {
            "action": "/jobs/applications/",
            "search_label": "Search",
            "search_value": state["q"],
            "stage_label": "Stage",
            "stage_value": state["stage"],
            "all_stages": all_stages,
            "stage_groups": stage_groups,
            "view_label": "Application view",
            "table_href": _application_spa_href(state, view="table", page=1),
            "board_href": _application_spa_href(state, view="board", page=1),
            "sort": state["sort"],
            "direction": state["dir"],
            "company_sort_href": _application_spa_href(
                state, sort="company", dir=company_direction, page=1),
            "role_sort_href": _application_spa_href(
                state, sort="role", dir=role_direction, page=1),
            "company_sort_aria_label": company_sort_aria,
            "role_sort_aria_label": role_sort_aria,
            "company_sort_aria": (
                ("ascending" if state["dir"] == "asc" else "descending")
                if company_current else None),
            "role_sort_aria": (
                ("ascending" if state["dir"] == "asc" else "descending")
                if role_current else None),
            "company_sort_indicator": (
                ("asc" if state["dir"] == "asc" else "desc")
                if company_current else None),
            "role_sort_indicator": (
                ("asc" if state["dir"] == "asc" else "desc")
                if role_current else None),
            "hidden": [{"name": name, "value": state[name]}
                       for name in ("sort", "dir", "period", "start", "end",
                                    "metric", "from", "to", "company")
                       if state.get(name)],
        },
        "pagination": {
            "page": current_page,
            "pages": pages,
            "label": "Page {} of {}".format(current_page, pages),
            "previous_href": (_application_spa_href(
                state, page=state["page"] - 1) if state["page"] > 1 else None),
            "next_href": (_application_spa_href(
                state, page=state["page"] + 1) if state["page"] < pages else None),
        },
        "board_lanes": lanes,
        "board_stage_count_label": (
            "1 result group" if state["stage"] == "unmatched_queue_attempts" else
            "{} stage{}".format(len(lanes), "" if len(lanes) == 1 else "s")),
        "board_navigation_label": "Application stage navigation",
        "board_region_label": "Application stages",
        "board_previous_label": "Previous stage",
        "board_next_label": "Next stage",
        "recorded_date_column_label": RECORDED_DATE_COLUMN_LABEL,
        "recorded_date_column_info": RECORDED_DATE_COLUMN_INFO,
        "recorded_date_column_info_aria_label": "Information about recorded application dates",
        "empty_label": "No applications match these filters.",
        "empty_icon": "circle-help",
    }


def _render_status_groups(report, tracker_source=None):
    raw_counts = _as_dict(report.get("current_stage_counts"))
    groups = {
        "Hiring status": [],
        "Preparation and automation": [],
        "Unresolved": [],
    }
    hiring_order = {stage: index for index, stage in enumerate(
        ("Applied", "Callback", "OA", "Interview", "Accepted", "Rejected"))}
    preparation_order = ANALYTICS_PREPARATION_ORDER
    for raw_stage, count in raw_counts.items():
        if type(count) is not int or count < 0:
            continue
        normalized = re.sub(r"[\s_-]+", " ", str(raw_stage)).strip().casefold()
        stage = s.canonical_stage(raw_stage)
        if stage is None:
            stage = _analytics_queue_status_label(normalized)
        if stage in preparation_order:
            group = "Preparation and automation"
            label = stage
            sort_key = (preparation_order[stage], label.casefold())
        elif stage in hiring_order:
            group = "Hiring status"
            label = "Applied" if stage == "Applied" else stage
            sort_key = (hiring_order[stage], label.casefold())
        else:
            group = "Unresolved"
            label = ("Unknown / unmatched" if normalized in ("unknown", "unknown / unmatched")
                     else _detail_status_entry("queue", "outcome_unknown")[0]
                     if normalized == "outcome unknown" else _stage_label(raw_stage))
            sort_key = (label.casefold(),)
        groups[group].append({"stage": stage, "label": label, "count": count,
                              "sort_key": sort_key})
    for rows in groups.values():
        rows.sort(key=lambda row: row["sort_key"])
    overall = _as_dict(report.get("applications")).get("canonical_count")
    stage_total = sum(row["count"] for rows in groups.values() for row in rows)
    max_count = max([row["count"] for rows in groups.values() for row in rows] + [1])
    tracker_source = _as_dict(tracker_source)
    tracker_state = tracker_source.get("status", "unknown")
    freshness = ("stale · " + _age_seconds(tracker_source.get("age_seconds"))
                 if tracker_state == "stale" else tracker_state
                 if tracker_state in ("fresh", "unavailable") else "unknown")
    out = ["<section class='status-summary' aria-labelledby='status-heading'>"
           "<h2 id='status-heading'>Application status</h2>"
           "<p class='meta'>All dates · {} unique tracked application records</p>"
           "<p class='meta status-freshness'>Application tracker freshness: {}</p>".format(
               _e(_count(overall)), _e(freshness))]
    if not stage_total:
        out.append("<p class='empty'>No tracked application statuses are available.</p>")
    else:
        out.append("<p class='meta status-scale-note'>Bars use one scale across all status groups.</p>")
        for group_name, rows in groups.items():
            if not rows:
                continue
            group_total = sum(row["count"] for row in rows)
            group_total_label = "{} tracked application {}".format(
                _count(group_total), "record" if group_total == 1 else "records")
            out.append("<section class='status-group'><h3>{}</h3>"
                       "<p class='meta'>{}</p><ul class='status-bars'>".format(
                           _e(group_name), _e(group_total_label)))
            for row in rows:
                width = row["count"] * 100 / max_count
                stage = row["stage"]
                if row["label"] in explorer.STAGES:
                    href = explorer.query_href(explorer.parse_query(""), stage=row["label"])
                    label_html = "<a href='{}'>{}</a>".format(_e(href), _e(row["label"]))
                else:
                    label_html = _e(row["label"])
                out.append("<li><span class='status-stage'>{}</span>"
                           "<span class='status-track' aria-hidden='true'><span style='width:{:.2f}%'></span></span>"
                           "<span class='numeric'>{}</span></li>".format(
                               label_html, width, _e(row["count"])))
            out.append("</ul></section>")
    out.append("</section>")
    return "".join(out)


def _analytics_difference_note(counts):
    rows = counts.get("application_rows")
    unmatched = counts.get("unmatched_queue_attempts")
    all_tracked = counts.get("analytics_tracked")
    selected = counts.get("selected_tracked")
    populations = []
    if type(rows) is int and type(all_tracked) is int and rows != all_tracked:
        application_total = "{} rows".format(rows)
        if type(unmatched) is int and unmatched:
            application_total += " ({} unmatched queue attempts)".format(unmatched)
        populations.append("Applications: " + application_total)
        populations.append("{} unique tracked applications across all dates".format(
            all_tracked))
    if type(selected) is int and type(all_tracked) is int and selected != all_tracked:
        populations.append("selected activity: {} tracked applications with dated evidence".format(
            selected))
    if not populations:
        return ""
    return "<p class='population-difference'>Population totals: {}. " \
           "<a href='#why-counts-differ'>Why counts differ</a></p>".format(
               _e("; ".join(populations)))


def _spa_page_href(path, **params):
    query = urlencode([(key, value) for key, value in params.items()
                       if value is not None and value != ""])
    return "/jobs/{}{}".format(path, "?" + query if query else "")


def _analytics_metric_view_model(report, snapshot, state, metric, title,
                                 *, trend=False, limit=None):
    import dashboard_charts

    source_report = report
    items = report.get("series", [])
    items = items[-limit:] if limit else items
    coverage = _analytics_coverage(source_report, metric, snapshot)
    selected_population = _as_dict(source_report.get("applications")).get(
        "selected_count")
    observed_total = _as_dict(source_report.get("observed_totals")).get(metric)
    complete_total = _as_dict(source_report.get("totals")).get(metric)
    if coverage == "unavailable":
        notice = "This metric is unavailable; no zero is inferred."
    elif (selected_population == 0 and not (
            _as_dict(source_report.get("period")).get("name") == "alltime"
            and snapshot.get("facts", {}).get("applications"))):
        notice = "No applications with dated evidence are in this range."
    elif coverage in ("partial", "unknown") and not observed_total:
        notice = "{} coverage · no observations (not a confirmed zero).".format(
            coverage.capitalize())
    elif coverage == "stale" and not observed_total:
        notice = "Stale data · no counts to chart from this snapshot."
    elif not items:
        notice = "No dated observations are available for this chart."
    else:
        notice = None

    def observed(item):
        value = _as_dict(item.get("observed_values")).get(metric)
        if type(value) is not int or value < 0:
            return None
        if coverage in ("partial", "unknown") and value == 0:
            return None
        return value

    values = [observed(item) for item in items]
    maximum = max([value for value in values if value is not None] + [1])
    granularity = _as_dict(source_report.get("period")).get(
        "granularity", "unknown")
    bars = []
    points = []
    accessible_values = []
    for index, (item, value) in enumerate(zip(items, values)):
        label = _short_interval_label(item)
        start_date, end_date = item.get("start"), item.get("end")
        count_label = (
            "Unknown" if value is None else
            str(value) if coverage in ("complete", "stale") else
            "≥ {} observed".format(value))
        app_ids = (dashboard_charts.metric_application_ids(
            source_report, metric, start_date, end_date)
            if start_date and end_date else [])
        href = (_application_spa_href(
            state, metric=metric, **{"from": start_date, "to": end_date,
                                     "page": 1, "company": None}) if app_ids else None)
        accessible_values.append("{}: {}".format(label, count_label))
        bars.append({
            "label": label,
            "title": _chart_interval_label(item),
            "count_label": count_label,
            "value": value,
            "bar_width": value * 100 / maximum if value is not None else 0,
            "granularity": granularity,
            "start": start_date,
            "end": end_date,
            "applications": len(app_ids),
            "href": href,
        })
        if trend:
            month = str(item.get("key", ""))[:7]
            try:
                month = dt.date.fromisoformat(month + "-01").strftime("%b %y")
            except ValueError:
                pass
            points.append({
                "x": 42 + int(index * 676 / max(1, len(items) - 1)),
                "y": (142 - int(value / maximum * 100)
                      if value is not None else None),
                "label": month,
                "count_label": count_label,
                "value": value,
                "href": href,
                "applications": len(app_ids),
            })
    segments = []
    if trend:
        segment = []
        for point in points + [{"value": None}]:
            if point.get("value") is not None:
                segment.append({"x": point["x"], "y": point["y"]})
            elif segment:
                if len(segment) > 1:
                    segments.append(segment)
                segment = []
    if notice is not None:
        bars = []
        points = []
        segments = []
    elif coverage in ("partial", "unknown"):
        notice = "Partial coverage · observed counts only; unknown intervals remain blank."
    elif coverage == "stale":
        notice = "Stale data · last observed values."
    elif complete_total == 0:
        notice = "Complete coverage · genuine zero observations."
    else:
        notice = None
    source_targets = {
        "confirmed_submissions": "snapshots",
        "recorded_claims": "queue",
        "initial_tailoring": ("activities" if "activities" in _as_dict(
            snapshot.get("sources")) else "activity"),
        "retailoring": ("activities" if "activities" in _as_dict(
            snapshot.get("sources")) else "activity"),
    }
    source_name = source_targets.get(metric)
    source_href = ("/jobs/system-health/#source-{}".format(source_name)
                   if source_name and source_name in _as_dict(snapshot.get("sources"))
                   else "/jobs/system-health/")
    return {
        "title": title,
        "coverage": coverage,
        "notice": notice,
        "notice_href": source_href,
        "notice_link_label": "Review {} source health".format(
            SOURCE_LABELS.get(source_name, "submission evidence")),
        "trend": trend,
        "bars": bars,
        "points": points,
        "segments": segments,
        "scale_max": maximum,
        "text_alternative": "; ".join(accessible_values) or
        "No dated observations are available for this chart.",
        "data": bars,
    }


def build_analytics_view_model(snapshot, state):
    """Build all Analytics counts, wording, populations, scales and links."""
    import dashboard_charts

    data = build_snapshot_data(snapshot)
    period = state.get("period", "last12weeks")
    view = dashboard_charts.build_view(
        snapshot, period, state.get("start"), state.get("end"))
    report = view["report"]
    alltime_report = dashboard_charts.build_report(snapshot, "alltime")
    population_counts = _analytics_population_counts(data, report)
    raw_statuses = _as_dict(alltime_report.get("current_stage_counts"))
    groups = {"Hiring status": [], "Preparation and automation": [],
              "Unresolved": []}
    hiring = ANALYTICS_HIRING_ORDER
    preparation = ANALYTICS_PREPARATION_ORDER
    all_rows = []
    for raw_stage, count in raw_statuses.items():
        if type(count) is not int or count < 0:
            continue
        normalized = re.sub(r"[\s_-]+", " ", str(raw_stage)).strip().casefold()
        stage = s.canonical_stage(raw_stage)
        if stage is None:
            stage = _analytics_queue_status_label(normalized)
        if stage in preparation:
            group, label, order = "Preparation and automation", stage, preparation[stage]
        elif stage in hiring:
            group, label, order = "Hiring status", stage, hiring[stage]
        else:
            group = "Unresolved"
            label = ("Unknown / unmatched" if normalized in
                     ("unknown", "unknown / unmatched") else
                     _detail_status_entry("queue", "outcome_unknown")[0]
                     if normalized == "outcome unknown" else _stage_label(raw_stage))
            order = label.casefold()
        href = (_spa_page_href("applications/", stage=label)
                if label in explorer.STAGES else None)
        row = {"label": label, "count": count,
               "icon": _application_stage_icon(label), "href": href,
               "sort_order": order}
        groups[group].append(row)
        all_rows.append(row)
    for rows in groups.values():
        rows.sort(key=lambda row: row["sort_order"])
    scale_max = max([row["count"] for row in all_rows] + [1])
    for rows in groups.values():
        for row in rows:
            row["bar_width"] = row["count"] * 100 / scale_max
    group_models = [{
        "label": label,
        "total": sum(row["count"] for row in rows),
        "total_label": "{} tracked application {}".format(
            sum(row["count"] for row in rows),
            "record" if sum(row["count"] for row in rows) == 1 else "records"),
        "rows": rows,
    } for label, rows in groups.items() if rows]
    tracker = _as_dict(snapshot.get("sources", {}).get("tracker"))
    tracker_state, tracker_label = _state(tracker.get("status"))
    tracker_freshness = "{} · {}".format(
        tracker_label, _age_seconds(tracker.get("age_seconds")))
    all_tracked = _as_dict(alltime_report.get("applications")).get("canonical_count")
    activity_count = population_counts.get("selected_tracked")
    if activity_count is None:
        activity_count_label = "unknown"
    else:
        activity_count_label = str(activity_count)
    status_info = (
        "Applications contains {} rows, including {} unmatched queue attempts. "
        "All-date status groups count {} unique tracked records and share a zero-based scale to {}. "
        "Positive bars have a 6 px minimum visible fill. "
        "The tracker is {}; selected activity includes {} tracked applications with dated evidence."
    ).format(population_counts.get("application_rows", 0),
             population_counts.get("unmatched_queue_attempts", 0),
             all_tracked if type(all_tracked) is int else "unknown", scale_max,
             tracker_freshness, activity_count_label)
    period_start = _as_dict(report.get("period")).get("start")
    period_end = _as_dict(report.get("period")).get("end")
    start_label = _visible_date(period_start) if period_start else "Earliest cached date"
    end_label = _visible_date(period_end) if period_end else "Unknown"
    ranges = []
    for value, label in (("last12weeks", "Last 12 weeks"),
                         ("thisweek", "This week"), ("thismonth", "This month"),
                         ("last3months", "Last 3 months"), ("alltime", "All time")):
        params = {"period": value}
        if state.get("company"):
            params["company"] = state["company"]
        ranges.append({"label": label, "href": _spa_page_href(
            "analytics/", **params), "current": period == value})
    charts = [
        _analytics_metric_view_model(report, snapshot, state,
            "confirmed_submissions", "Confirmed submissions"),
        _analytics_metric_view_model(report, snapshot, state,
            "recorded_claims", "Recorded submission claims"),
        _analytics_metric_view_model(report, snapshot, state,
            "initial_tailoring", "Initial tailoring activity days"),
        _analytics_metric_view_model(report, snapshot, state,
            "retailoring", "Retailoring activity days"),
        _analytics_metric_view_model(view["monthly"], snapshot, state,
            "confirmed_submissions", "Monthly confirmed submission trend · last 12 available months",
            trend=True, limit=12),
    ]
    custom_href = _spa_page_href("analytics/", period="custom",
        start=state.get("start"), end=state.get("end"),
        company=state.get("company"))
    difference = _analytics_population_note(population_counts)
    return {
        "title": "Analytics",
        "status": {"heading": "Application status",
                   "all_dates_label": "All dates · {} unique tracked application records".format(
                       all_tracked if type(all_tracked) is int else "unknown"),
                   "info": status_info,
                   "groups": group_models,
                   "overall_total": all_tracked if type(all_tracked) is int else None,
                   "scale_max": scale_max,
                   "tracker_state": tracker_state,
                   "tracker_freshness": tracker_freshness,
                   "empty_label": "No tracked application statuses are available."},
        "activity": {
            "heading": "Submission activity",
            "query": {"period": period, "start": state.get("start"),
                      "end": state.get("end"), "company": state.get("company")},
            "ranges": ranges,
            "custom_href": custom_href,
            "start": state.get("start") or "",
            "end": state.get("end") or "",
            "selected_dates_label": "Selected dates: {} to {} · Singapore".format(
                start_label, end_label),
            "charts": charts,
        },
        "why_counts_differ": {"label": "Why counts differ", "text": difference},
    }


def build_tailoring_view_model(snapshot):
    """Build plain-text review counts, paired comparison and evidence details."""
    data = build_snapshot_data(snapshot)
    quality = _as_dict(data.get("quality"))
    first = _as_dict(quality.get("first_pass"))
    unique = quality.get("unique_artifact_heads")
    unknown = quality.get("unknown_decision_version_count")
    comparable = quality.get("comparable_version_count")
    evidence = quality.get("evidence_available") is True
    model = _as_dict(first.get("model"))
    owner = _as_dict(first.get("owner"))
    model_known = sum(value for value in
        (model.get("accepted"), model.get("not_accepted"))
        if type(value) is int and value >= 0)
    owner_known = sum(value for value in
        (owner.get("accepted"), owner.get("not_accepted"))
        if type(value) is int and value >= 0)
    both_unknown = evidence and model_known == 0 and owner_known == 0
    if not evidence:
        summary = "Review evidence is unavailable in this snapshot."
    elif type(unique) is not int:
        summary = "CV version count is unavailable."
    elif both_unknown:
        summary = "Model and owner decisions are unknown."
    elif type(unknown) is int and unknown:
        summary = "Review decisions are unknown for {} of {} CV versions.".format(
            unknown, unique)
    else:
        summary = "Model and owner decisions are recorded for all {} CV versions.".format(
            unique)
    def count_label(values, key):
        value = values.get(key)
        return str(value) if type(value) is int and value >= 0 else "Unavailable"
    rows = []
    for label, key in (("Accepted", "accepted"),
                       ("Not accepted", "not_accepted"),
                       ("No recorded decision", "unknown")):
        row = {"decision": label}
        for key_name, values in (("model", model), ("owner", owner)):
            row[key_name] = count_label(values, key)
            accepted, rejected = values.get("accepted"), values.get("not_accepted")
            row[key_name + "_rate"] = (
                "{:.1f}% of all versions".format(accepted / unique * 100)
                if key == "accepted" and type(unique) is int and unique > 0
                and type(accepted) is int and type(rejected) is int
                and accepted + rejected > 0 else None)
        rows.append(row)
    source_status = _as_dict(quality.get("source_status"))
    source_ages = _as_dict(quality.get("source_age_seconds"))
    freshness = []
    for key, label in (("reviews", "Model reviews"), ("preflight", "Your reviews")):
        state, state_label = _state(source_status.get(key))
        freshness.append({"label": label, "state": state,
                          "state_label": state_label,
                          "icon": {"fresh": "check", "stale": "clock",
                                   "unavailable": "circle-alert",
                                   "unknown": "circle-help"}[state],
                          "age": _age_seconds(source_ages.get(key))})
    reasons = [{"label": _display(code, "unknown", 80), "count": count}
               for code, count in sorted(_as_dict(quality.get("rework_by_code")).items())]
    provenance = [{"label": "Provenance " + _display(key, "unknown", 80),
                   "count": count}
                  for key, count in sorted(_as_dict(
                      quality.get("provenance_status_counts")).items())]
    comparison = {
        "available": type(comparable) is int and comparable > 0,
        "label": ("{} of {} comparable CV versions".format(
            count_label(quality, "potential_mistailor_heuristic"), comparable)
            if type(comparable) is int and comparable > 0 else "Unavailable"),
        "comparable_versions": comparable,
        "unknown_owner": count_label(quality, "mistailor_unknown_owner"),
        "meaning": ("Review cue only; this does not verify a tailoring defect or application match."
                    if type(comparable) is int and comparable > 0 else
                    "Both explicit model and owner decisions are needed for the same CV version."),
    }
    return {
        "title": "Tailoring",
        "summary": summary,
        "all_decisions_unknown": both_unknown,
        "freshness": freshness,
        "review_counts": rows,
        "comparison": comparison,
        "methodology": ("Counts are first-pass decisions once per unique artifact head. "
                        "An accepted share uses all unique CV versions as its denominator. "
                        "The paired comparison includes only versions with explicit accepted or not accepted "
                        "decisions from both the model and owner."),
        "evidence": {
            "without_artifact_head": count_label(quality, "unknown_head_records"),
            "provenance": provenance,
            "rework_reasons": reasons,
            "identifiers_label": "Artifact identifiers are omitted from this summary.",
        },
    }


def _runs_unverified_label(source, now=None):
    """Say why run history is unverified, using only known source metadata."""
    source = _as_dict(source)
    reason = SOURCE_ERROR_REASONS.get(source.get("error_code"))
    parts = ["Run history is unverified: {}.".format(reason) if reason
             else "Run history is unverified."]
    details = []
    success = _seconds_since(source.get("last_success_at"), now)
    if success is not None:
        details.append("last successful collection " + _age_seconds(success))
    quarantined = source.get("quarantined_count")
    if type(quarantined) is int and quarantined > 0:
        details.append("{:,} record{} quarantined".format(
            quarantined, "" if quarantined == 1 else "s"))
    if details:
        detail_text = "; ".join(details)
        parts.append(detail_text[0].upper() + detail_text[1:] + ".")
    return " ".join(parts)


def build_runs_view_model(snapshot, page=1):
    """Build prioritized run rows and classic-compatible pagination."""
    data = build_snapshot_data(snapshot)
    report = _as_dict(data.get("runs"))
    source = _as_dict(report.get("source"))
    state, state_label = _state(source.get("status"))
    all_runs = _ordered_runs(report.get("runs", []))
    page_count = min(RUNS_MAX_PAGE, max(1,
        (len(all_runs) + RUNS_PAGE_SIZE - 1) // RUNS_PAGE_SIZE))
    current = min(max(1, page), page_count)
    runs = all_runs[(current - 1) * RUNS_PAGE_SIZE:current * RUNS_PAGE_SIZE]
    collection = _as_dict(report.get("collection"))
    incomplete = (state != "fresh" or source.get("coverage_status") in
                  ("partial", "incomplete") or collection.get("status") in
                  ("partial", "incomplete"))
    rows = []
    for run in runs:
        priority = _run_priority(run)
        label = {0: "Failure", 1: "Incomplete / unknown", 2: "Successful"}.get(
            priority, "Needs review")
        icon = {0: "circle-alert", 1: "circle-help", 2: "check"}.get(
            priority, "clock")
        key = run_detail_key(run)
        rows.append({
            "label": label, "icon": icon,
            "job": _display(run.get("job_id"), "Unknown job", 100),
            "run_id": _display(run.get("run_id"), "Unknown run", 100),
            "href": "/jobs/runs/{}".format(key) if key else None,
            "execution": _display(run.get("execution_result"), "unknown", 100),
            "completion": _display(run.get("completion_status"), "unknown", 100),
            "tool_trace": _display(_run_field(run, "tool_trace_status"), "unknown", 100),
            "attention": ", ".join(_display(code, "unknown", 80)
                                    for code in run.get("attention_codes", [])) or "none",
            "business_result": _display(run.get("business_result"), "unknown", 80),
            "application_join": _display(run.get("application_join_status"), "unknown", 80),
            "artifact_join": _display(run.get("artifact_join_status"), "unknown", 80),
            "delivery": _display(run.get("delivery_status"), "unknown", 80),
            "started": _visible_datetime(run.get("started_at")) if run.get("started_at") else "Unknown",
            "finished": _visible_datetime(run.get("finished_at")) if run.get("finished_at") else "Unknown",
            "duration_ms": run.get("duration_ms") if type(run.get("duration_ms")) is int
                          and run.get("duration_ms") >= 0 else None,
        })
    if not all_runs:
        empty = (_runs_unverified_label(source) if incomplete
                 else "No run records were observed in this snapshot.")
    else:
        empty = None
    return {
        "title": "Runs",
        "empty_label": empty,
        "empty_icon": "circle-help" if incomplete or not all_runs else "check",
        "empty_href": "/jobs/system-health/#source-traces",
        "source_state": state,
        "source_state_label": state_label,
        "collection_status": _display(collection.get("status"), "unknown", 80),
        "source_error": _display(source.get("error_code"), "", 80) if source.get("error_code") else None,
        "rows": rows,
        "pagination": {
            "page": current, "pages": page_count,
            "label": "Page {} of {}".format(current, page_count),
            "previous_href": _spa_page_href("runs/", page=current - 1)
                             if current > 1 else None,
            "next_href": _spa_page_href("runs/", page=current + 1)
                         if current < page_count else None,
            "total": len(all_runs),
        },
        "methodology": ("Failures and incomplete runs appear first. Tool details are sanitized; "
                        "application and artifact joins remain unknown when the source cannot establish them."),
    }


def build_run_detail_view_model(snapshot, key):
    """Build a sanitized plain-text view of one existing run-detail URL."""
    run = _run_detail(snapshot, key)
    base = {"title": "Run details", "back_href": "/jobs/runs/"}
    if run == "ambiguous":
        return dict(base, state="ambiguous", message=(
            "This run key matches multiple records. Return to Runs and choose a specific run."))
    if run is None:
        return dict(base, state="unavailable", message=(
            "Run details are unavailable in this snapshot."))

    def display_field(label, key_name):
        value = _run_field(run, key_name)
        if key_name == "duration_ms":
            value = value if type(value) is int and value >= 0 else "unknown"
        elif key_name.endswith("_at") and value:
            value = _visible_datetime(value)
        return {"label": label, "value": _display(value, "unknown", 100)}

    attention = run.get("attention_codes")
    attention = attention if isinstance(attention, list) else []
    tools = run.get("tool_events")
    tools = tools if isinstance(tools, list) else []
    tool_rows = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        duration = tool.get("duration_ms")
        if type(duration) is not int or duration < 0:
            duration = "unknown"
        tool_rows.append({
            "name": _display(tool.get("name"), "Unknown tool", 100),
            "tool_call": _display(tool.get("tool_call_id"), "unknown", 100),
            "started": _visible_datetime(tool.get("started_at") or tool.get("at")),
            "finished": _visible_datetime(tool.get("finished_at")),
            "duration_ms": _display(duration, "unknown", 40),
            "result": _display(tool.get("result"), "unknown", 48),
            "retry_context": _display(tool.get("retry_context"), "unknown", 48),
        })
    return dict(
        base,
        state="available",
        message=None,
        identity="{} · {}".format(
            _display(run.get("job_id"), "Unknown job", 100),
            _display(run.get("run_id"), "Unknown run", 100)),
        fields=[
            display_field(label, key_name)
            for label, key_name in (
                ("Execution", "execution_result"),
                ("Completion", "completion_status"),
                ("Business result", "business_result"),
                ("Tool trace", "tool_trace_status"),
                ("Run duration (ms)", "duration_ms"),
                ("Retry context", "retry_context"),
                ("Started", "started_at"),
                ("Finished", "finished_at"),
            )
        ],
        joins=[
            display_field(label, key_name)
            for label, key_name in (
                ("Application join", "application_join_status"),
                ("Artifact join", "artifact_join_status"),
                ("Delivery", "delivery_status"),
            )
        ],
        attention=", ".join(
            _display(code, "unknown", 80) for code in attention) or "none",
        tools=tool_rows,
    )


def build_system_health_view_model(snapshot):
    """Build severity-sorted source states with expandable plain-text evidence."""
    sources = _as_dict(snapshot.get("sources"))
    priority = {"unavailable": 0, "stale": 1, "unknown": 2, "fresh": 3}
    impact_map = SOURCE_IMPACTS
    rows = []
    for name, raw in sorted(sources.items(), key=lambda pair: (
            priority[_state(_as_dict(pair[1]).get("status"))[0]], pair[0])):
        value = _as_dict(raw)
        state, state_label = _state(value.get("status"))
        age = _source_age_label(value)
        error = value.get("error_code")
        coverage = value.get("coverage_status")
        impact = impact_map.get(name)
        if error and state == "stale":
            impact = ("The latest collection failed; " + impact.lower() if impact else
                      "The latest collection failed; last-good cached facts may be out of date.")
            next_step = "Check the collection result, then refresh the cache when safe."
        elif error or state == "unavailable":
            impact = ("No usable cached facts are available. " + impact if impact else
                      "No usable cached facts are available from this source.")
            next_step = "Check the source configuration and collection result before relying on this data."
        elif coverage in ("partial", "incomplete"):
            impact = ("Only part of this source was collected; " + impact.lower() if impact else
                      "Only part of this source was collected, so some records may be missing.")
            next_step = "Review the coverage reasons and resolve the collection gap."
        elif state == "stale":
            impact = ("The last recorded data is older than its freshness window; " + impact.lower()
                      if impact else "The last observed data is older than its freshness window.")
            next_step = "Review the source and refresh its cached data when appropriate."
        elif state == "fresh":
            impact = "The latest cached information is within its freshness window."
            next_step = "No source action is indicated by this snapshot."
        else:
            impact = ("Source freshness is unknown. " + impact if impact else
                      "Source freshness is unknown.")
            next_step = "Check collection metadata before relying on its coverage."
        provenance = []
        for label, key in (("Source identifier", "identifier"),
                           ("Observed at", "observed_at"),
                           ("Collected", "collected_at"),
                           ("Last successful collection", "last_success_at"),
                           ("Freshness window (seconds)", "freshness_seconds"),
                           ("Source error code", "error_code"),
                           ("Coverage status", "coverage_status"),
                           ("Coverage reasons", "coverage_reasons"),
                           ("Record count", "record_count"),
                           ("Quarantined count", "quarantined_count"),
                           ("Redacted count", "redacted_count")):
            raw_value = name if key == "identifier" else value.get(key)
            if raw_value is None:
                continue
            if isinstance(raw_value, (list, dict)):
                raw_value = json.dumps(raw_value, ensure_ascii=True, sort_keys=True)
            provenance.append({"label": label,
                               "value": _display(raw_value, "unknown", 180)})
        anchor = re.sub(r"[^a-z0-9_-]", "", str(name).lower())
        rows.append({
            "id": "source-" + anchor,
            "name": SOURCE_LABELS.get(name, _display(name, "Unknown source", 80)),
            "state": state, "state_label": state_label,
            "icon": {"fresh": "check", "stale": "clock",
                     "unavailable": "circle-alert", "unknown": "circle-help"}[state],
            "age": age,
            "impact": impact,
            "next_step": next_step,
            "provenance": provenance,
        })
    return {"title": "System health", "columns": ["Source", "State", "Last update"],
            "rows": rows,
            "empty_label": "No source health records in this snapshot."}


def _render_analytics(data, snapshot, state):
    import dashboard_charts
    period = state.get("period", "last12weeks")
    start, end = state.get("start"), state.get("end")
    view = dashboard_charts.build_view(snapshot, period, start, end)
    report = view["report"]
    alltime_report = dashboard_charts.build_report(snapshot, "alltime")
    population_counts = _analytics_population_counts(data, report)
    selected_start = report.get("period", {}).get("start")
    selected_end = report.get("period", {}).get("end")
    start_label = _visible_date(selected_start) if selected_start else "Earliest cached date"
    end_label = _visible_date(selected_end) if selected_end else "Unknown"
    out = [_render_status_groups(alltime_report, _as_dict(snapshot.get("sources")).get("tracker")),
           _analytics_difference_note(population_counts),
           "<section class='submission-activity' aria-labelledby='activity-heading'>"
           "<h2 id='activity-heading'>Submission activity</h2>",
           _render_range_form(state),
           "<p class='meta'>Selected dates: {} to {} · Singapore</p>".format(
               _e(start_label), _e(end_label)),
           _render_metric_chart(report, snapshot, "confirmed_submissions", "Confirmed submissions", state),
           "<details class='report-disclosure'><summary>More activity</summary><div class='chart-grid'>"]
    for metric, label in (("recorded_claims", "Recorded submission claims"),
                          ("initial_tailoring", "Initial tailoring activity days"),
                          ("retailoring", "Retailoring activity days")):
        out.append(_render_metric_chart(report, snapshot, metric, label, state))
    out.append("</div>")
    out.append(_render_metric_chart(view["monthly"], snapshot, "confirmed_submissions",
                                    "Monthly confirmed submission trend · last 12 available months", state,
                                    limit=12, trend=True))
    out.append("</details></section><details class='report-disclosure'><summary>Company breakdown</summary>")
    out.append(_render_company_analytics(view, state))
    out.append("</details><details class='report-disclosure'><summary>Hiring funnel</summary>")
    out.append(_render_funnel(data["funnel"]))
    out.append("</details><details class='report-disclosure' id='why-counts-differ'>"
               "<summary>Why counts differ</summary><p>{}</p></details>".format(
                   _e(_analytics_population_note(population_counts))))
    return "".join(out)


def _render_runs_page(data, page=1):
    return _render_runs(data["runs"], page)


def _render_tailoring(data):
    return _render_quality(data["quality"])


def _render_system_health(data):
    return ("<section><h2>Source health</h2>{}</section>".format(
                _render_sources(data["sources"])))


PAGE_RENDERERS = {
    "home": _render_home,
    "applications": _render_applications_page,
    "analytics": _render_analytics,
    "runs": _render_runs_page,
    "tailoring": _render_tailoring,
    "system-health": _render_system_health,
}


def render_snapshot_html(snapshot, data=None, page="home", query_state=None,
                         application_key=None, run_key=None):
    """Render exactly one dashboard page from a cached snapshot."""
    detail_page = page == "application-detail"
    run_detail_page = page == "run-detail"
    if page not in PAGE_RENDERERS and not detail_page and not run_detail_page:
        raise ValueError("unknown dashboard page")
    heading_override = None
    if detail_page:
        detail = _application_detail(snapshot, application_key)
        content = _render_application_detail(detail)
        if isinstance(detail, dict):
            heading_override = detail["company"]
        shell_page = "applications"
    elif page == "run-detail":
        content = _render_run_detail(_run_detail(snapshot, run_key))
        shell_page = "runs"
    else:
        data = data or build_snapshot_data(snapshot)
        if page == "applications":
            state = query_state or explorer.parse_query("")
            import dashboard_charts
            selected_rows, selection_note = dashboard_charts.filter_applications(
                snapshot, data["applications"], state)
            content = _render_applications(selected_rows, data["sankey"],
                                           data["sources"], state, selection_note)
        elif page == "analytics":
            state = query_state or explorer.parse_query("")
            content = _render_analytics(data, snapshot, state)
        elif page == "runs":
            content = PAGE_RENDERERS[page](data, query_state or 1)
        else:
            content = PAGE_RENDERERS[page](data)
        shell_page = page
    metadata = (("Snapshot ID", _display(snapshot.get("snapshot_id"), "unknown", 128)),
                ("Generated at", _display(snapshot.get("generated_at"), "unknown", 48)),
                ("Schema version", _display(snapshot.get("schema_version"), "unknown", 24)))
    return dashboard_shell.render(
        shell_page, content,
        _display(snapshot.get("as_of"), "unknown", 48), metadata, DASHBOARD_CSS,
        heading_override=heading_override)


def render_unavailable_html():
    """Render an explicit no-cache state without exposing a local path/error."""
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width,initial-scale=1'>"
            "<title>Dashboard unavailable</title><style>"
            "body{margin:0;padding:24px;background:#f8fafc;color:#1e293b;"
            "font:16px/1.55 system-ui,sans-serif}main{max-width:48rem;margin:auto}"
            "</style></head><body><main><h1>Cached dashboard unavailable</h1>"
            "<p>No committed snapshot could be read. The page did not contact or scan any source.</p>"
            "<p>An operator can run the explicit projection collection command after checking private runtime configuration.</p>"
            "</main></body></html>")


# ---------------------------------------------------------------- cli
def build_parser():
    ap = argparse.ArgumentParser(
        description="Render the private dashboard from the shared cached projection.",
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=None,
                    help="cached projection database (read-only; collect separately)")
    ap.add_argument("--repo", default=REPO_DIR,
                    help="legacy source path; used only with --legacy-collect")
    ap.add_argument("--out", default=OUT_PATH,
                    help="output HTML path (env JOBSEARCH_DASHBOARD_OUT)")
    ap.add_argument("--json", action="store_true",
                    help="print the dashboard view model instead of writing HTML")
    ap.add_argument("--queue-cmd", default=None,
                    help="legacy queue command; used only with --legacy-collect")
    ap.add_argument("--legacy-collect", action="store_true",
                    help="explicitly run the old source collector (may call gh)")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    log = lambda *a: print(*a, file=sys.stderr)  # noqa: E731
    if args.legacy_collect:
        queue_cmd = args.queue_cmd.split() if args.queue_cmd else None
        data = build_data(args.repo, queue_cmd, log=log)
        if args.json:
            print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
            return 0
        html_doc = render_html(data, generated=data.get("generated"))
    else:
        import projection
        try:
            snapshot = projection.read_snapshot(args.db)
            data = build_snapshot_data(snapshot)
        except (projection.ProjectionError, OSError, ValueError, KeyError, TypeError):
            print("dashboard: cached snapshot unavailable or invalid; no source collection was run",
                  file=sys.stderr)
            if args.json:
                return 2
            data = {"snapshot_id": "unavailable"}
            html_doc = render_unavailable_html()
        else:
            if args.json:
                print(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False))
                return 0
            html_doc = render_snapshot_html(snapshot, data=data)
    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    tmp = f"{args.out}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(html_doc)
    os.replace(tmp, args.out)
    log("dashboard: wrote {} ({} bytes) snapshot={}".format(
        args.out, len(html_doc.encode("utf-8")), data.get("snapshot_id", "legacy")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
