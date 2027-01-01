"""Versioned GET-only read models for the redesigned jobs dashboard.

Every builder consumes one sanitized projection snapshot plus safe read-only
flat state (gates, skips, deadlines, automerge state). Nothing here writes a
file or exposes secret values.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
from collections import Counter
from datetime import date, datetime, timezone
from urllib.parse import parse_qsl, urlsplit

import application_explorer as explorer
import dashboard
import dashboard_copy as copy
import dashboard_state as state_reader
import pipeline_health

PAGE_SIZE = explorer.PAGE_SIZE
LANE_SIZE = explorer.LANE_SIZE
ACTIVITY_PAGE_SIZE = 25
NEEDS_YOU_PAGE_SIZE = 25
MAX_PAGE = 10000
MAX_QUERY_LENGTH = 2048
STALE_CLAIM_SECONDS = pipeline_health.STALE_CLAIM_SECONDS

FUNNEL_STAGE_KEYS = copy.FUNNEL_STAGE_ORDER
NEEDS_KINDS = ("all", "approve", "confirm", "blocked", "review")
APPLICATION_SORTS = ("company", "role", "stage", "source", "last_update",
                     "applied_date")
COMPANY_VIEWS = ("all", "holds", "skips", "deadlines")
ACTIVITY_TYPES = ("all", "application", "queue", "event", "policy", "action")
ACTION_CAPABILITY_KEYS = (
    "drop", "retry", "reconcile", "hold", "unhold", "run", "approve_merge")
DEFAULT_DOCTOR_GROUPS = (
    ("installation", "Python and installation"),
    ("config", "Config file and state folder"),
    ("resume", "Resume repository and master resume"),
    ("files", "Queue, gates, companies, snapshots"),
    ("market", "Profile and market"),
    ("approval", "Approval mode"),
    ("agent", "Agent runner"),
    ("notify", "Notifications"),
    ("browser", "Browser"),
)


# ---------------------------------------------------------------- parsing

def _bounded_int(value, minimum, maximum, field):
    if (not isinstance(value, str) or not value.isascii()
            or not value.isdigit() or len(value) > 7):
        raise ValueError("invalid %s" % field)
    number = int(value)
    if number < minimum or number > maximum:
        raise ValueError("%s out of range" % field)
    return number


def _query_pairs(query, maximum_fields, allowed):
    if not isinstance(query, str) or len(query) > MAX_QUERY_LENGTH:
        raise ValueError("query too long")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=maximum_fields, encoding="utf-8",
                          errors="strict") if query else []
    except (ValueError, UnicodeError):
        raise ValueError("malformed query") from None
    values = {}
    for name, value in pairs:
        if name not in allowed or name in values:
            raise ValueError("unsupported query parameter")
        if any(ord(char) < 32 or ord(char) == 127 for char in value):
            raise ValueError("invalid query value")
        values[name] = value
    return values


_LEGACY_STAGE_FALLBACKS = {
    "unknown": "all",
    "unknown / unmatched": "all",
    "unknown stage": "all",
    "unmatched queue attempts": "all",
    "callback": "interview",
    "oa": "interview",
    "accepted": "offer",
    "queued": "applying",
    "in progress": "applying",
    "failed": "tailored",
    "blocked": "tailored",
    "skipped": "dropped",
    "retired": "dropped",
    "outcome unverified": "applied",
    "outcome unknown": "applied",
}


def _stage_value(value):
    normalised = re.sub(r"[\s_-]+", " ", str(value or "").strip()).casefold()
    if normalised in ("", "all"):
        return "all"
    for key, label in copy.FUNNEL_STAGES:
        if normalised == key or normalised == label.casefold():
            return key
    if normalised in _LEGACY_STAGE_FALLBACKS:
        return _LEGACY_STAGE_FALLBACKS[normalised]
    raise ValueError("invalid stage")


def parse_needs_you_query(query):
    values = _query_pairs(query, 3, {"kind", "cursor", "limit"})
    kind = values.get("kind", "all") or "all"
    if kind not in NEEDS_KINDS:
        raise ValueError("invalid kind")
    cursor = values.get("cursor", "")
    offset = 0
    if cursor:
        offset = _bounded_int(cursor, 0, 1_000_000, "cursor")
    limit = _bounded_int(values.get("limit", str(NEEDS_YOU_PAGE_SIZE)),
                         1, 100, "limit")
    return {"kind": kind, "offset": offset, "cursor": cursor or None,
            "limit": limit}


def parse_applications_query(query):
    values = _query_pairs(query, 7, {"q", "stage", "company", "sort", "dir",
                                     "page", "view"})
    search = values.get("q", "")
    if len(search) > 120:
        raise ValueError("search query too long")
    stage = _stage_value(values.get("stage", "all"))
    company = values.get("company")
    if company is not None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,79}", company):
            raise ValueError("invalid company")
        company = company.casefold()
    sort = values.get("sort", "applied_date")
    if sort not in APPLICATION_SORTS:
        raise ValueError("invalid sort")
    default_dir = "desc" if sort in ("applied_date", "last_update") else "asc"
    direction = values.get("dir", default_dir)
    if direction not in ("asc", "desc"):
        raise ValueError("invalid direction")
    page = _bounded_int(values.get("page", "1"), 1, MAX_PAGE, "page")
    view = values.get("view", "table")
    if view not in ("table", "board"):
        raise ValueError("invalid view")
    return {"q": search, "stage": stage, "company": company, "sort": sort,
            "dir": direction, "page": page, "view": view}


def parse_companies_query(query):
    values = _query_pairs(query, 1, {"view"})
    view = values.get("view", "all") or "all"
    if view not in COMPANY_VIEWS:
        raise ValueError("invalid view")
    return {"view": view}


def _parse_since(value):
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            parsed = datetime.combine(date.fromisoformat(text), datetime.min.time())
            return parsed.replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError("invalid since date") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_activity_query(query):
    values = _query_pairs(query, 4, {"type", "since", "cursor", "limit"})
    kind = values.get("type", "all") or "all"
    if kind not in ACTIVITY_TYPES:
        raise ValueError("invalid activity type")
    since = values.get("since")
    parsed_since = _parse_since(since) if since is not None else None
    normalized_since = (
        parsed_since.strftime("%Y-%m-%dT%H:%M:%SZ")
        if parsed_since is not None else None)
    cursor = values.get("cursor", "")
    offset = _bounded_int(cursor, 0, 1_000_000, "cursor") if cursor else 0
    limit = _bounded_int(values.get("limit", str(ACTIVITY_PAGE_SIZE)),
                         1, 200, "limit")
    return {"type": kind, "since": normalized_since,
            "offset": offset, "cursor": cursor or None, "limit": limit}


# ---------------------------------------------------------------- helpers

def _as_dict(value):
    return value if isinstance(value, dict) else {}


def _display(value, fallback="Unknown", limit=240):
    return dashboard._display(value, fallback, limit)


def _safe_url(value):
    return dashboard._safe_http_url(value)


def _safe_pr_url(row):
    pr = _safe_url(row.get("pr"))
    if pr:
        return pr
    number = row.get("pr_number")
    if isinstance(number, str) and number.strip().isdigit():
        number = int(number.strip())
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        return "https://github.com/{}/pull/{}".format(
            dashboard.s.GH_REPO_DEFAULT, number)
    match = re.search(r"github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/pull/(\d+)",
                      str(row.get("pr") or ""))
    if match:
        return "https://github.com/{}/pull/{}".format(match.group(1), match.group(2))
    return None


def _pr_number(row):
    number = row.get("pr_number")
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        return number
    if isinstance(number, str) and number.strip().isdigit() and int(number) > 0:
        return int(number.strip())
    match = re.search(r"/pull/(\d+)", str(row.get("pr") or ""))
    if match and int(match.group(1)) > 0:
        return int(match.group(1))
    return None


def _parse_timestamp(value):
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
            parsed = datetime.combine(date.fromisoformat(text), datetime.min.time())
            return parsed.replace(tzinfo=timezone.utc)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso_timestamp(value):
    parsed = _parse_timestamp(value)
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


_LIVE_QUEUE_TEXT_FIELDS = {
    "company": 120, "role": 120, "source": 120, "status": 48,
    "attempt_state": 48, "blocker_code": 80, "attempt_id": 120,
    "retired_reason": 48, "retired_note": 300,
}
_LIVE_QUEUE_TIME_FIELDS = (
    "submitted_at", "claimed_at", "enqueued_at", "failed_at", "blocked_at",
    "updated_at", "outcome_unknown_at", "skipped_at", "retried_at",
    "retired_at", "retry_after", "approved_at", "browser_released_at",
    "tracker_synced_at", "snapshot_prepared_at", "snapshot_finalized_at",
)
_LIVE_QUEUE_IDENTITY_FIELDS = (
    "company", "role", "source", "link", "pr", "pr_number")


def _live_queue_attempt(raw):
    """Allowlist and sanitize one live queue row for read-model overlay."""
    row = {}
    for key, limit in _LIVE_QUEUE_TEXT_FIELDS.items():
        value = raw.get(key)
        if not isinstance(value, str):
            continue
        cleaned = "".join(
            ch if ord(ch) >= 32 and ord(ch) != 127 else " " for ch in value)
        cleaned = " ".join(cleaned.split())[:limit]
        if cleaned:
            row[key] = cleaned
    if "status" not in row:
        row["status"] = "queued"
    for key in ("link", "pr"):
        safe = _safe_url(raw.get(key))
        if safe and len(safe) <= 1000:
            row[key] = safe
    pr_number = _pr_number(raw)
    if pr_number is not None:
        row["pr_number"] = pr_number
    for key in _LIVE_QUEUE_TIME_FIELDS:
        stamp = _iso_timestamp(raw.get(key))
        if stamp:
            row[key] = stamp
    return row


def _overlay_attempt(old, live):
    updated = dict(live)
    for key in _LIVE_QUEUE_IDENTITY_FIELDS:
        if key not in updated and key in old:
            updated[key] = old[key]
    for key in ("application_id", "snapshot_manifest_status"):
        if key in old and key not in updated:
            updated[key] = old[key]
    return updated


def _overlay_app_row(row, live):
    updated = dict(row)
    for key in (
            "company", "role", "link", "pr", "pr_number", "source",
            "status", "submitted_at"):
        if key in live:
            updated[key] = live[key]
    return updated


def apply_live_queue(snapshot, path=None):
    """Overlay live queue.yaml statuses onto a committed read snapshot.

    Read-only and fail-open: a missing, unreadable or malformed queue file
    leaves the snapshot untouched. Queue rows are matched by PR identity.
    """
    if not isinstance(snapshot, dict):
        return snapshot
    try:
        queue_state = state_reader.load_queue_state(path)
    except Exception:
        return snapshot
    if not isinstance(queue_state, dict) or queue_state.get("status") != "ok":
        return snapshot
    raw_rows = queue_state.get("items")
    if not isinstance(raw_rows, list) or not raw_rows:
        return snapshot
    by_pr = {}
    by_attempt = {}
    for raw in raw_rows:
        if not isinstance(raw, dict):
            continue
        live = _live_queue_attempt(raw)
        pr_number = _pr_number(raw)
        if pr_number is not None:
            if pr_number in by_pr:
                by_pr[pr_number] = None
            else:
                by_pr[pr_number] = live
        attempt_id = live.get("attempt_id")
        if attempt_id:
            if attempt_id in by_attempt:
                by_attempt[attempt_id] = None
            else:
                by_attempt[attempt_id] = live

    def live_for(row):
        pr_number = _pr_number(row)
        if pr_number is not None:
            match = by_pr.get(pr_number)
            if isinstance(match, dict):
                return match
        attempt_id = row.get("attempt_id")
        if isinstance(attempt_id, str):
            match = by_attempt.get(attempt_id)
            if isinstance(match, dict):
                return match
        return None

    facts = snapshot.get("facts")
    if not isinstance(facts, dict):
        return snapshot
    changed = False
    new_apps = []
    raw_apps = facts.get("applications")
    for app in raw_apps if isinstance(raw_apps, list) else ():
        if not isinstance(app, dict):
            new_apps.append(app)
            continue
        app_changed = False
        old_qrows = app.get("queue_rows")
        new_qrows = old_qrows
        if isinstance(old_qrows, list):
            overlaid = []
            for qrow in old_qrows:
                if isinstance(qrow, dict):
                    live = live_for(qrow)
                    if live is not None:
                        overlaid.append(_overlay_attempt(qrow, live))
                        app_changed = True
                        continue
                overlaid.append(qrow)
            if app_changed:
                new_qrows = overlaid
        new_row = None
        if not app.get("tracker_rows"):
            row = app.get("row")
            if isinstance(row, dict):
                live = live_for(row)
                if live is not None:
                    new_row = _overlay_app_row(row, live)
                    app_changed = True
        if app_changed:
            app_copy = dict(app)
            if new_qrows is not old_qrows:
                app_copy["queue_rows"] = new_qrows
            if new_row is not None:
                app_copy["row"] = new_row
            new_apps.append(app_copy)
            changed = True
        else:
            new_apps.append(app)

    raw_attempts = facts.get("attempts")
    new_attempts = raw_attempts
    if isinstance(raw_attempts, list):
        overlaid = []
        attempts_changed = False
        for attempt in raw_attempts:
            if isinstance(attempt, dict):
                live = live_for(attempt)
                if live is not None:
                    overlaid.append(_overlay_attempt(attempt, live))
                    attempts_changed = True
                    continue
            overlaid.append(attempt)
        if attempts_changed:
            new_attempts = overlaid
            changed = True

    if not changed:
        return snapshot
    result = dict(snapshot)
    facts_copy = dict(facts)
    if isinstance(raw_apps, list):
        facts_copy["applications"] = new_apps
    if new_attempts is not raw_attempts:
        facts_copy["attempts"] = new_attempts
    result["facts"] = facts_copy
    return result


def _as_utc(value):
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        return datetime.combine(value, datetime.min.time(), tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def _age_label(value, now=None):
    seconds = dashboard._seconds_since(value, _as_utc(now))
    if seconds is None:
        return "Time unknown"
    return dashboard._age_seconds(seconds)


def _stable_item_id(prefix, *parts):
    joined = "\0".join(str(part) for part in parts)
    return prefix + "-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


def _action(action_id, label, href=None):
    action = {"id": action_id, "label": label}
    if isinstance(href, str) and href:
        action["href"] = href
    return action


def _application_href(key):
    return "/jobs/applications/{}".format(key) if key else None


def _company_slug(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value or "").casefold()).strip("-")


def _normalise_company(value):
    return " ".join(str(value or "").split()).casefold()


def _host_matches(link, host):
    if not host:
        return False
    try:
        hostname = (urlsplit(str(link or "")).hostname or "").lower().strip(".")
    except ValueError:
        return False
    cap = host.lower().strip(".")
    return bool(hostname and (hostname == cap or hostname.endswith("." + cap)))


def _hold_matches_row(hold, row):
    aliases = {_normalise_company(alias)
               for alias in hold.get("aliases", []) if alias}
    company = _normalise_company(row.get("company"))
    if company and company in aliases:
        return True
    return _host_matches(row.get("link"), hold.get("host"))


def _policy_for_row(state, row):
    matches = [hold for hold in state["gates"]["holds"]
               if _hold_matches_row(hold, row)]
    active = [hold for hold in matches if hold.get("active")]
    selected = active[0] if active else None
    if selected is None:
        return {"active": False, "hold": False, "banned": False,
                "until": None, "reason": None, "company": None}
    return {
        "active": True,
        "hold": selected.get("action") == "hold",
        "banned": selected.get("action") == "ban",
        "until": selected.get("until"),
        "reason": selected.get("reason") or None,
        "company": selected.get("company"),
    }


def _skip_for_row(state, row):
    link = str(row.get("link") or "").strip().rstrip("/")
    company = _normalise_company(row.get("company"))
    role = _normalise_company(row.get("role"))
    for skip in state["skips"]["items"]:
        skip_link = str(skip.get("link") or "").strip().rstrip("/")
        if link and skip_link and link == skip_link:
            return skip
        if (company and role and company == _normalise_company(skip.get("company"))
                and role == _normalise_company(skip.get("role"))):
            return skip
    return None


def _facts(snapshot):
    return _as_dict(snapshot.get("facts"))


def _list(value):
    return value if isinstance(value, list) else []


def _applications(snapshot):
    return [app for app in _list(_facts(snapshot).get("applications"))
            if isinstance(app, dict)]


def _apps_by_id(snapshot):
    apps = _applications(snapshot)
    counts = Counter(app.get("application_id") for app in apps)
    return {app.get("application_id"): app for app in apps
            if isinstance(app.get("application_id"), str)
            and counts[app.get("application_id")] == 1}


def _aliases(snapshot):
    return _as_dict(_facts(snapshot).get("application_aliases"))


def _conflicts(snapshot):
    raw = _facts(snapshot).get("conflicted_application_aliases", [])
    return set(raw) if isinstance(raw, list) else set()


def _canonical_app_id(raw_id, aliases, conflicts):
    if not isinstance(raw_id, str) or not raw_id or raw_id in conflicts:
        return None
    return aliases.get(raw_id, raw_id)


def _row_for_app(app):
    return _as_dict(app.get("row"))


def _attempt_entries(snapshot):
    """Return (attempt, canonical_application_id, application) tuples."""
    apps_by_id = _apps_by_id(snapshot)
    aliases = _aliases(snapshot)
    conflicts = _conflicts(snapshot)
    raw_attempts = _facts(snapshot).get("attempts")
    entries = []
    linked_ids = set()
    if isinstance(raw_attempts, list):
        for attempt in raw_attempts:
            if not isinstance(attempt, dict):
                continue
            canonical = _canonical_app_id(
                attempt.get("application_id"), aliases, conflicts)
            app = apps_by_id.get(canonical) if canonical else None
            if app is not None:
                linked_ids.add(app.get("application_id"))
            entries.append((attempt, canonical, app))
    for app in _applications(snapshot):
        app_id = app.get("application_id")
        if app_id in linked_ids:
            continue
        rows = app.get("queue_rows")
        if not isinstance(rows, list):
            continue
        for attempt in rows:
            if not isinstance(attempt, dict):
                continue
            copied = dict(attempt)
            if not copied.get("application_id"):
                copied["application_id"] = app_id
            entries.append((copied, app_id, app))
    return entries


def _attempts_by_app(entries):
    grouped = {}
    for attempt, canonical, app in entries:
        app_id = app.get("application_id") if app is not None else canonical
        if app_id:
            grouped.setdefault(app_id, []).append(attempt)
    return grouped


def _rows_with_keys(snapshot):
    return [row for row in dashboard._application_rows(snapshot)
            if isinstance(row, dict) and row.get("application_key")]


def _attempt_note(attempt):
    for key in ("blocked_notes", "skip_note", "retired_note", "reason",
                "retry_later_reason", "notes", "failure_evidence"):
        value = attempt.get(key)
        if isinstance(value, str) and value.strip():
            return _display(value, "", 300)
    return ""


def _attempt_time(attempt, *keys):
    for key in keys:
        parsed = _parse_timestamp(attempt.get(key))
        if parsed is not None:
            return attempt.get(key)
    return None


def _attempt_link(attempt, row):
    return (_safe_url(attempt.get("link")) or _safe_url(row.get("link")))


def _attempt_pr(attempt, row):
    return (_safe_pr_url(attempt) or _safe_pr_url(row))


def _has_any_link(links):
    return any(isinstance(value, str) and value for value in links.values())


# ---------------------------------------------------------------- needs you

def _needs_item(prefix, ref, kind, severity, company, role, application_key,
               description, since, primary, secondary, links, now=None):
    return {
        "id": _stable_item_id(prefix, *ref),
        "kind": kind,
        "severity": severity,
        "application_key": application_key,
        "company": company,
        "role": role,
        "title": description["headline"],
        "plain_reason": description["explanation"],
        "reason_code": description["reason_code"],
        "since": _iso_timestamp(since),
        "age_label": _age_label(since, now=now),
        "primary_action": primary,
        "secondary_actions": secondary,
        "links": links,
    }


# Terminal/non-actionable queue statuses never enter Needs You. ``failed`` and
# ``blocked`` stay actionable until the owner retries, drops or retires them.
_NON_ACTIONABLE_ATTEMPT_STATUSES = frozenset((
    "retired", "skipped", "submitted", "withdrawn", "rejected"))


def _derive_needs_you(snapshot, state, now=None):
    reference = _as_utc(now)
    snapshot_reference = (_parse_timestamp(snapshot.get("generated_at"))
                          or reference)
    entries = _attempt_entries(snapshot)
    items = []
    seen = set()

    def add(item):
        if item["id"] in seen:
            return
        seen.add(item["id"])
        items.append(item)

    for index, (attempt, canonical, app) in enumerate(entries):
        row = _row_for_app(app) if app is not None else {}
        application_key = (explorer.opaque_key(app.get("application_id"))
                           if app is not None else None)
        company = _display(attempt.get("company") or row.get("company"),
                           "Company unknown", 120)
        role = _display(attempt.get("role") or row.get("role"),
                        "Role unknown", 120)
        link = _attempt_link(attempt, row)
        pr = _attempt_pr(attempt, row)
        links = {
            "application": _application_href(application_key),
            "posting": link,
            "pr": pr,
        }
        if not _has_any_link(links):
            continue
        status = str(attempt.get("status") or "").strip().casefold()
        attempt_state = str(attempt.get("attempt_state") or "").strip().casefold()
        blocker_code = attempt.get("blocker_code")
        blocker_code = (str(blocker_code).strip()
                        if isinstance(blocker_code, str) and blocker_code.strip()
                        else None)
        note = _attempt_note(attempt)
        ref = [application_key or company, role, attempt.get("attempt_id"),
               status, attempt.get("claimed_at"), attempt.get("enqueued_at"),
               index]
        if (status in _NON_ACTIONABLE_ATTEMPT_STATUSES
                or attempt_state in _NON_ACTIONABLE_ATTEMPT_STATUSES):
            continue
        if status == "outcome_unknown" or attempt_state == "outcome_unknown":
            description = copy.describe_reason("outcome_unknown", detail=note)
            since = _attempt_time(
                attempt, "outcome_unknown_at", "updated_at", "claimed_at",
                "enqueued_at")
            add(_needs_item(
                "ney", ref, "confirm", "high", company, role, application_key,
                description, since,
                _action("mark_sent", "Check and confirm"),
                [_action("mark_not_sent", "Mark not sent"),
                 _action("open_posting", "Open posting", link)],
                links, now=now))
            continue
        if status == "in_progress":
            claimed = _parse_timestamp(attempt.get("claimed_at"))
            if claimed is None:
                continue
            if (snapshot_reference - claimed).total_seconds() <= STALE_CLAIM_SECONDS:
                continue
            description = copy.describe_reason("stale_in_progress", detail=note)
            add(_needs_item(
                "ney", ref, "confirm", "high", company, role, application_key,
                description, attempt.get("claimed_at"),
                _action("mark_sent", "Check and confirm"),
                [_action("mark_not_sent", "Mark not sent"),
                 _action("open_posting", "Open posting", link)],
                links, now=now))
            continue
        if status in ("blocked", "failed"):
            description = copy.describe_reason(
                blocker_code or status, detail=note)
            since = _attempt_time(
                attempt, "blocked_at", "failed_at", "updated_at", "claimed_at",
                "enqueued_at")
            primary = (_action("open_posting", "Open posting", link)
                       if link else _action("open_application",
                                            "Open application",
                                            _application_href(application_key)))
            add(_needs_item(
                "ney", ref, "blocked",
                "high" if status == "blocked" else "medium",
                company, role, application_key, description, since,
                primary,
                [_action("retry", "Retry"), _action("drop", "Drop")],
                links, now=now))

    # GitHub approval readiness state: approved PRs and blocked reviews.
    automerge = state["automerge"]
    app_rows = _rows_with_keys(snapshot)
    apps_by_pr = {}
    pr_counts = Counter()
    for app in _applications(snapshot):
        row = _row_for_app(app)
        number = _pr_number(row)
        if number is not None:
            pr_counts[number] += 1
            apps_by_pr[number] = (app, row)
    for number, count in list(pr_counts.items()):
        if count != 1:
            apps_by_pr.pop(number, None)
    config = state.get("config")
    github_repo = None
    if config is not None:
        repo = config["github.repo"]
        if isinstance(repo, str) and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) \
                and repo != "your-user/your-resume-repo":
            github_repo = repo

    def pr_link(number, matched_row):
        if number is None:
            return None
        url = _safe_pr_url(matched_row or {})
        if url:
            return url
        if github_repo:
            return "https://github.com/{}/pull/{}".format(github_repo, number)
        return None

    for number in automerge.get("ready", []):
        pair = apps_by_pr.get(number)
        app, row = pair if pair else (None, {})
        key = explorer.opaque_key(app.get("application_id")) if app else None
        company = _display(row.get("company"), "Pull request #{}".format(number), 120)
        role = _display(row.get("role"), "", 120)
        link = pr_link(number, row)
        links = {
            "application": _application_href(key) or "/jobs/applications/",
            "posting": _safe_url(row.get("link")),
            "pr": link,
        }
        description = copy.describe_reason("ready_to_approve")
        since = row.get("stage_since") or row.get("applied_date")
        add(_needs_item(
            "ney", ["automerge-ready", number], "approve", "medium",
            company, role, key, description, since,
            _action("open_pr", "Open review pull request", link),
            [_action("open_application", "Open application",
                     _application_href(key) or "/jobs/applications/")],
            links, now=now))

    for blocked in automerge.get("blocked", []):
        number = blocked.get("number")
        pair = apps_by_pr.get(number)
        app, row = pair if pair else (None, {})
        key = explorer.opaque_key(app.get("application_id")) if app else None
        verdict = blocked.get("verdict")
        reason = blocked.get("reason") or ""
        description = copy.describe_reason(None, detail=reason, verdict=verdict)
        if description["reason_code"] == "posting_too_old":
            kind = "blocked"
        elif description["reason_code"] in ("ready_to_approve",):
            kind = "approve"
        else:
            kind = "review"
        title = blocked.get("title") or ""
        company = _display(row.get("company"),
                           "Pull request #{}".format(number)
                           if number is not None else "Pull request", 120)
        role = _display(row.get("role"), _display(title, "", 120), 120)
        link = pr_link(number, row)
        links = {
            "application": _application_href(key) or "/jobs/applications/",
            "posting": _safe_url(row.get("link")),
            "pr": link,
        }
        since = row.get("stage_since") or row.get("applied_date")
        if description["reason_code"] == "posting_too_old":
            primary = _action("drop", "Drop")
            secondary = [_action("open_posting", "Open posting",
                                 _safe_url(row.get("link"))),
                         _action("open_pr", "Open review pull request", link)]
        else:
            primary = (_action("open_pr", "Open review", link) if link else
                       _action("open_application", "Open application",
                               _application_href(key) or "/jobs/applications/"))
            secondary = [_action("drop", "Drop")]
            if description["reason_code"] == "profile_drift":
                primary = (_action("approve", "Approve again")
                           if app is not None and state.get("config") is not None
                           and state["config"].local else primary)
        severity = ("high"
                    if verdict in ("escalated", "hold")
                    or description["reason_code"] in ("profile_drift",
                                                      "master_provenance_stale")
                    else "medium")
        add(_needs_item(
            "ney", ["automerge", number if number is not None else title],
            kind, severity, company, role, key, description, since,
            primary, secondary, links, now=now))

    # Active company holds only when they cover something in the snapshot.
    for hold in state["gates"]["holds"]:
        if not hold.get("active"):
            continue
        matches = [row for row in app_rows if _hold_matches_row(hold, row)]
        if not matches:
            continue
        first = matches[0]
        key = first.get("application_key")
        company = _display(hold.get("company"), "Company unknown", 120)
        if hold.get("action") == "ban":
            detail = "policy ban: {}".format(hold.get("reason") or "")
        else:
            detail = "policy hold until {}: {}".format(
                hold.get("until"), hold.get("reason") or "")
        description = copy.describe_reason(None, detail=detail)
        links = {
            "application": _application_href(key),
            "posting": _safe_url(first.get("link")),
            "pr": None,
        }
        add(_needs_item(
            "ney", ["hold", hold.get("id")], "blocked", "medium",
            company, "", key, description, None,
            _action("un_hold", "Lift hold"),
            [_action("open_application", "Open application",
                     _application_href(key))],
            links, now=now))

    severity_rank = {"high": 0, "medium": 1, "low": 2}
    def sort_key(item):
        parsed = _parse_timestamp(item.get("since"))
        return (
            severity_rank.get(item.get("severity"), 9),
            parsed is None,
            parsed.timestamp() if parsed else 0,
            item.get("company", "").casefold(),
            item.get("role", "").casefold(),
            item["id"],
        )
    items.sort(key=sort_key)
    return items


def build_needs_you_view(snapshot, query, now=None):
    today = (now.date() if isinstance(now, datetime) else now)
    state = state_reader.load_state(today=today)
    items = _derive_needs_you(snapshot, state, now=now)
    if query["kind"] != "all":
        items = [item for item in items if item["kind"] == query["kind"]]
    total = len(items)
    offset = query.get("offset", 0)
    limit = query.get("limit", NEEDS_YOU_PAGE_SIZE)
    page = items[offset:offset + limit]
    next_cursor = str(offset + limit) if offset + limit < total else None
    return {"items": page, "next_cursor": next_cursor, "total": total}


# ---------------------------------------------------------------- meta/home

def build_meta_view(snapshot, now=None, actions_enabled=False, capabilities=None,
                    csrf_token=None, config=None):
    state = state_reader.load_state(
        config=config,
        today=now.date() if isinstance(now, datetime) else now)
    config = state["config"]
    paths = state["paths"]
    if config is not None:
        mode = "sqlite" if config.local else "flat"
        approval = config["approval"]
        config_path_label = paths["config_path"]
        data_dir_label = paths["data_dir"]
        timezone_name = config["timezone"] or state_reader._default_timezone(config)
    else:
        mode, approval = "flat", "github"
        config_path_label = None
        data_dir_label = paths["data_dir"]
        timezone_name = state_reader._default_timezone(None)
    caps = {key: False for key in ACTION_CAPABILITY_KEYS}
    if isinstance(capabilities, dict):
        for key in ACTION_CAPABILITY_KEYS:
            caps[key] = bool(capabilities.get(key))
    view = {
        "version": 1,
        "jobpipe_version": state_reader.jobpipe_version(),
        "mode": mode,
        "approval": approval,
        "actions_enabled": bool(actions_enabled),
        "capabilities": caps,
        "config_path_label": _display(config_path_label, None, 240)
        if isinstance(config_path_label, str) else None,
        "data_dir_label": _display(data_dir_label, None, 240)
        if isinstance(data_dir_label, str) else None,
        "last_refresh": snapshot.get("generated_at") or snapshot.get("as_of"),
        "timezone": timezone_name,
    }
    if csrf_token:
        view["csrf_token"] = csrf_token
    return view


SETUP_CHECK_STATUSES = ("pass", "warn", "fail")
MAX_STORED_SETUP_CHECKS = 200


def _setup_summary_for_counts(passed, warnings, failed):
    if failed:
        state, label = "needs_fixing", "Needs setup"
    elif warnings:
        state, label = "ready", "Ready with warnings"
    else:
        state, label = "ready", "Ready"
    return {
        "state": state,
        "label": label,
        "passed": passed,
        "warnings": warnings,
        "failed": failed,
    }


def _setup_summary_from_checks(checks):
    passed = sum(1 for check in checks if check.get("status") == "pass")
    warnings = sum(1 for check in checks if check.get("status") == "warn")
    failed = sum(1 for check in checks if check.get("status") == "fail")
    return _setup_summary_for_counts(passed, warnings, failed)


def _missing_setup_summary():
    return {
        "state": "unknown",
        "label": "Setup not checked",
        "passed": 0,
        "warnings": 0,
        "failed": 0,
    }


def _stored_setup(snapshot):
    """Return the collector's sanitized setup summary, or None when absent."""
    if not isinstance(snapshot, dict):
        return None
    facts = snapshot.get("facts")
    if not isinstance(facts, dict):
        return None
    raw = facts.get("setup")
    if not isinstance(raw, dict):
        return None
    raw_checks = raw.get("checks")
    if not isinstance(raw_checks, list):
        return None
    checks = []
    for item in raw_checks[:MAX_STORED_SETUP_CHECKS]:
        if not isinstance(item, dict):
            continue
        status = item.get("status")
        check_id = item.get("id")
        title = item.get("title")
        if (status not in SETUP_CHECK_STATUSES or not isinstance(check_id, str)
                or not check_id or not isinstance(title, str) or not title):
            continue
        checks.append({
            "id": check_id,
            "title": title,
            "status": status,
            "summary": item.get("summary") if isinstance(item.get("summary"), str) else None,
            "hint": item.get("hint") if isinstance(item.get("hint"), str) else None,
            "technical": item.get("technical") if isinstance(item.get("technical"), str) else None,
            "group": item.get("group") if isinstance(item.get("group"), str) else None,
        })
    summary = None
    raw_summary = raw.get("summary")
    if isinstance(raw_summary, dict):
        counts = [raw_summary.get(key) for key in ("passed", "warnings", "failed")]
        if all(type(value) is int and value >= 0 for value in counts):
            summary = _setup_summary_for_counts(*counts)
    if summary is None:
        summary = _setup_summary_from_checks(checks)
    groups = []
    raw_groups = raw.get("groups")
    if isinstance(raw_groups, list):
        for item in raw_groups[:32]:
            if (isinstance(item, dict) and isinstance(item.get("id"), str)
                    and item.get("id") and isinstance(item.get("label"), str)
                    and item.get("label")):
                groups.append((item["id"], item["label"]))
    return {"summary": summary, "checks": checks, "groups": groups}


def _setup_data(snapshot=None, live=False):
    """Use the stored collector setup summary; live doctor only in live mode."""
    if not live:
        stored = _stored_setup(snapshot)
        if stored is not None:
            return stored["summary"], stored["checks"], stored["groups"]
        if snapshot is not None:
            return _missing_setup_summary(), [], []
    checks = state_reader.collect_doctor()
    try:
        groups = [tuple(group) for group in (state_reader.doctor_groups() or ())]
    except Exception:
        groups = []
    return _setup_summary_from_checks(checks), checks, groups


def _today_summary(snapshot):
    data = dashboard.build_snapshot_data(snapshot)
    model = dashboard.build_today_view_model(data)
    submitted = _as_dict(model.get("stats", {}).get("submitted_today"))
    goal = _as_dict(model.get("stats", {}).get("daily_goal"))
    queue = _as_dict(model.get("stats", {}).get("queue"))
    return {
        "recorded_sent": submitted.get("value"),
        "recorded_sent_display": submitted.get("display"),
        "recorded_sent_state": submitted.get("state"),
        "goal": goal.get("value"),
        "goal_display": goal.get("display"),
        "goal_state": goal.get("state"),
        "ready": queue.get("value"),
        "ready_display": queue.get("display"),
        "ready_state": queue.get("state"),
    }


def needs_you_count(snapshot, now=None):
    """Count open Needs You items without exposing the full inbox."""
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    return len(_derive_needs_you(snapshot, state, now=now))


def build_home_view(snapshot, now=None, live=False):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    entries = _attempt_entries(snapshot)
    attempts_by_app = _attempts_by_app(entries)
    apps_by_key = {}
    applied_by_key = {}
    for app in _applications(snapshot):
        key = explorer.opaque_key(app.get("application_id"))
        if key:
            apps_by_key[key] = app
            applied_by_key[key] = _row_for_app(app).get("applied_date") or ""
    counts = Counter()
    for row in _rows_with_keys(snapshot):
        app = apps_by_key.get(row.get("application_key"))
        attempts = attempts_by_app.get(app.get("application_id"), []) if app else []
        stage = copy.funnel_stage_for_application(
            row.get("status"), attempts, row.get("applied_date"))
        counts[stage] += 1
    funnel = [{
        "stage": label,
        "key": key,
        "icon": copy.stage_icon(key),
        "count": counts.get(key, 0),
        "href": "/jobs/applications/?stage={}".format(key),
    } for key, label in copy.FUNNEL_STAGES]
    needs_items = _derive_needs_you(snapshot, state, now=now)
    setup_summary, _checks, _groups = _setup_data(snapshot, live=live)
    if setup_summary["failed"]:
        pipeline_status = {"state": "needs_setup", "label": "Needs setup"}
    elif setup_summary["state"] == "unknown":
        pipeline_status = {"state": "unknown", "label": setup_summary["label"]}
    else:
        pipeline_status = {"state": "active", "label": "Active"}
    activity = _derive_activity(snapshot, state, now=now)[:8]
    return {
        "pipeline_status": pipeline_status,
        "setup_summary": setup_summary,
        "funnel": funnel,
        "needs_you_count": len(needs_items),
        "recent_activity": activity,
        "today": _today_summary(snapshot),
        "links": {
            "needs_you": "/jobs/needs-you/",
            "setup": "/jobs/setup/",
            "advanced": "/jobs/advanced/",
        },
    }


# ---------------------------------------------------------------- setup

def build_setup_view(snapshot=None, now=None, live=False):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    setup_summary, checks, stored_groups = _setup_data(snapshot, live=live)
    group_order = stored_groups or list(DEFAULT_DOCTOR_GROUPS)
    grouped = {group_id: [] for group_id, _label in group_order}
    for check in checks:
        item = {
            "id": check.get("id"),
            "label": check.get("title"),
            "status": check.get("status"),
            "message": check.get("summary"),
            "hint": check.get("hint"),
            "technical": check.get("technical"),
        }
        group_id = check.get("group")
        if group_id not in grouped:
            group_id = "installation" if "installation" in grouped else group_order[0][0]
        grouped.setdefault(group_id, []).append(item)
    groups = [{
        "id": group_id,
        "label": label,
        "checks": grouped.get(group_id, []),
    } for group_id, label in group_order]
    groups = [group for group in groups if group["checks"]]
    summary = {
        "passed": setup_summary["passed"],
        "failed": setup_summary["failed"],
        "warnings": setup_summary["warnings"],
    }
    return {
        "groups": groups,
        "summary": summary,
        "pipeline": {"lanes": []},
    }


# ---------------------------------------------------------------- applications

def _last_update(row, attempts):
    for candidate in (row.get("stage_since"), row.get("applied_date")):
        normalized = _iso_timestamp(candidate)
        if normalized:
            return normalized
    latest = None
    for attempt in attempts or ():
        if not isinstance(attempt, dict):
            continue
        for key in ("updated_at", "submitted_at", "outcome_unknown_at",
                    "retired_at", "blocked_at", "failed_at", "claimed_at",
                    "enqueued_at"):
            parsed = _parse_timestamp(attempt.get(key))
            if parsed is not None and (latest is None or parsed > latest):
                latest = parsed
    return latest.strftime("%Y-%m-%dT%H:%M:%SZ") if latest else None


def _retired_plain(attempts):
    """Plain-English copy for the newest retired attempt, or None."""
    for attempt in reversed(attempts or ()):
        if not isinstance(attempt, dict):
            continue
        if str(attempt.get("status") or "").strip().casefold() != "retired":
            continue
        return copy.describe_retired(
            attempt.get("retired_reason"), _attempt_note(attempt))
    return None


def _next_step(stage, needs_item, policy):
    if needs_item is not None:
        return "Waiting for you"
    if policy.get("active"):
        if policy.get("until"):
            return "On hold until {}".format(policy["until"])
        return "On hold"
    return {
        "found": "Ready to tailor",
        "tailored": "Waiting for review",
        "applying": "Waiting for submission",
        "applied": "Waiting for reply",
        "interview": "No action",
        "offer": "No action",
        "rejected": "No action",
        "dropped": "No action",
    }.get(stage, "No action")


def _application_status(row, app):
    raw = _row_for_app(app) if app is not None else {}
    return raw.get("stage") or raw.get("status") or row.get("status")


def _application_is_retired(row, app):
    status = _application_status(row, app)
    return isinstance(status, str) and status.strip().casefold() == "retired"


def _application_view_row(row, app, attempts, state, needs_item):
    stage = copy.funnel_stage_for_application(
        _application_status(row, app), attempts, row.get("applied_date"))
    policy = _policy_for_row(state, row)
    hold = {
        "active": bool(policy.get("active")),
        "banned": bool(policy.get("banned")),
        "until": policy.get("until"),
        "reason": policy.get("reason"),
    }
    key = row.get("application_key")
    retired = (_retired_plain(attempts)
               if _application_is_retired(row, app) else None)
    next_step = _next_step(stage, needs_item, policy)
    if retired is not None:
        next_step = retired["headline"]
    return {
        "key": key,
        "company": row.get("company", "Company unknown"),
        "role": row.get("role", "Role unknown"),
        "stage": stage,
        "stage_label": copy.stage_label(stage),
        "stage_icon": copy.stage_icon(stage),
        "needs_you": needs_item is not None,
        "next_step": next_step,
        "last_update": _last_update(row, attempts),
        "hold": hold,
        "retired_reason": retired,
        "source": row.get("source", "Unknown source"),
        "href": _application_href(key),
    }


def build_applications_view(snapshot, query, now=None):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    entries = _attempt_entries(snapshot)
    attempts_by_app = _attempts_by_app(entries)
    apps_by_key = {}
    applied_by_key = {}
    for app in _applications(snapshot):
        key = explorer.opaque_key(app.get("application_id"))
        if key:
            apps_by_key[key] = app
            applied_by_key[key] = _row_for_app(app).get("applied_date") or ""
    needs_by_key = {}
    for item in _derive_needs_you(snapshot, state, now=now):
        key = item.get("application_key")
        if key and key not in needs_by_key:
            needs_by_key[key] = item
    rows = []
    for row in _rows_with_keys(snapshot):
        key = row.get("application_key")
        app = apps_by_key.get(key)
        attempts = attempts_by_app.get(
            app.get("application_id"), []) if app is not None else []
        rows.append(_application_view_row(
            row, app, attempts, state, needs_by_key.get(key)))
    search = query["q"].casefold()
    company_filter = query["company"]

    def matches_base(item):
        if company_filter and _company_slug(item["company"]) != company_filter:
            return False
        if search and search not in (
                "{} {}".format(item["company"], item["role"])).casefold():
            return False
        return True

    base_rows = [item for item in rows if matches_base(item)]
    stage_counts = Counter(item["stage"] for item in base_rows)
    filtered = [item for item in base_rows
                if query["stage"] == "all" or item["stage"] == query["stage"]]
    sort = query["sort"]
    direction = query["dir"]

    def sort_key(item):
        if sort == "company":
            return item["company"].casefold()
        if sort == "role":
            return item["role"].casefold()
        if sort == "stage":
            return copy.FUNNEL_STAGE_ORDER.index(item["stage"])
        if sort == "source":
            return (item["source"] or "").casefold()
        if sort == "last_update":
            return item["last_update"] or ""
        return applied_by_key.get(item["key"], "")

    filtered.sort(key=lambda item: (
        item["company"].casefold(), item["role"].casefold(), item["key"]))
    filtered.sort(key=sort_key, reverse=(direction == "desc"))
    total = len(filtered)
    pages = max(1, int(math.ceil(total / float(PAGE_SIZE)))) if total else 1
    page = min(query["page"], pages)
    start = (page - 1) * PAGE_SIZE
    shown = filtered[start:start + PAGE_SIZE]

    def lane_rows(stage_key):
        lane = [item for item in filtered if item["stage"] == stage_key]
        return {"key": stage_key,
                "stage": copy.stage_label(stage_key),
                "label": copy.stage_label(stage_key),
                "icon": copy.stage_icon(stage_key),
                "count": len(lane),
                "rows": lane[:LANE_SIZE]}

    board_lanes = [lane_rows(key) for key in FUNNEL_STAGE_KEYS]
    stage_options = [{"key": "all", "label": "All stages", "count": len(base_rows)}]
    stage_options += [{
        "key": key,
        "label": label,
        "count": stage_counts.get(key, 0),
    } for key, label in copy.FUNNEL_STAGES]
    return {
        "rows": shown,
        "total": total,
        "page": page,
        "pages": pages,
        "view": query["view"],
        "filters": {
            "q": query["q"],
            "stage": query["stage"],
            "company": query["company"],
            "sort": sort,
            "dir": direction,
            "view": query["view"],
            "stages": stage_options,
        },
        "board_lanes": board_lanes,
    }


def _resume_info(snapshot, key, app, row, state):
    config = state.get("config")
    files = []
    packet_label = None
    if config is not None and config.local and app is not None:
        app_id = app.get("application_id")
        if isinstance(app_id, str) and app_id.isdigit():
            root = os.path.join(config["data_dir"], "packets")
            prefix = app_id + "-"
            try:
                names = [name for name in os.listdir(root)
                         if name.startswith(prefix)
                         and os.path.isdir(os.path.join(root, name))
                         and not os.path.islink(os.path.join(root, name))]
            except OSError:
                names = []
            if len(names) == 1:
                packet_dir = os.path.join(root, names[0])
                try:
                    for folder, _dirs, found in os.walk(packet_dir):
                        for name in found:
                            path = os.path.join(folder, name)
                            if os.path.islink(path):
                                continue
                            relative = os.path.relpath(path, packet_dir)
                            if relative == "posting.json":
                                continue
                            files.append(relative)
                except OSError:
                    files = []
                files.sort()
                files = files[:50]
                packet_label = "packets/{}".format(names[0])
    note = None
    for field in ("review_note", "notes", "next_action"):
        value = row.get(field)
        if isinstance(value, str) and value.strip():
            note = _display(value, "", 300)
            break
    return {"files": files, "packet_path_label": packet_label,
            "review_note": note}


def build_application_detail_view(snapshot, key, now=None):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    apps = [app for app in _applications(snapshot)
            if explorer.opaque_key(app.get("application_id")) == key]
    if len(apps) != 1:
        return "ambiguous" if len(apps) > 1 else None
    app = apps[0]
    row = _row_for_app(app)
    detail = dashboard._application_detail(snapshot, key)
    if not isinstance(detail, dict):
        return detail
    entries = _attempt_entries(snapshot)
    attempts = [attempt for attempt, canonical, linked in entries
                if (linked is not None
                    and explorer.opaque_key(linked.get("application_id")) == key)
                or canonical == app.get("application_id")]
    stage = copy.funnel_stage_for_application(
        row.get("status") or row.get("stage"), attempts, row.get("applied_date"))
    policy = _policy_for_row(state, row)
    skip = _skip_for_row(state, row)
    needs_items = [item for item in _derive_needs_you(snapshot, state, now=now)
                   if item.get("application_key") == key]
    actions = []
    seen_actions = set()
    for item in needs_items:
        for action in [item.get("primary_action")] + list(item.get("secondary_actions") or []):
            if not isinstance(action, dict):
                continue
            signature = (action.get("id"), action.get("href"))
            if signature in seen_actions:
                continue
            seen_actions.add(signature)
            actions.append(action)
    posting = _safe_url(row.get("link"))
    pr = _safe_pr_url(row)
    pr_number = _pr_number(row)
    automerge_ready = state["automerge"].get("ready") or []
    merge_ready = bool(
        pr_number is not None and pr_number in automerge_ready)
    if posting and ("open_posting", posting) not in seen_actions:
        actions.append(_action("open_posting", "Open posting", posting))
    if pr and ("open_pr", pr) not in seen_actions:
        actions.append(_action("open_pr", "Open review pull request", pr))

    timeline = []
    claims = app.get("submission_date_claims")
    if isinstance(claims, list):
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            value = claim.get("value")
            source_label = dashboard.SOURCE_LABELS.get(
                _display(claim.get("source"), "unknown source", 80),
                _display(claim.get("source"), "unknown source", 80))
            if claim.get("invalid"):
                label = "Recorded submission-date claim is invalid"
            elif claim.get("missing") or not value:
                label = "Recorded submission-date claim is unknown"
            else:
                label = "Recorded submission-date claim"
            timeline.append({
                "at": _iso_timestamp(value) if isinstance(value, str) and not claim.get("invalid") else None,
                "label": label,
                "detail": "{} record".format(source_label),
            })
    timeline.append({
        "at": _iso_timestamp(row.get("stage_since")),
        "label": "Current stage: {}".format(detail.get("status")),
        "detail": detail.get("status_meaning") or "",
    })
    raw_events = []
    aliases = _aliases(snapshot)
    conflicts = _conflicts(snapshot)
    app_id = app.get("application_id")
    for event in _list(_facts(snapshot).get("events")):
        if not isinstance(event, dict):
            continue
        event_id = event.get("application_id")
        if not isinstance(event_id, str) or event_id in conflicts:
            continue
        if aliases.get(event_id, event_id) != app_id:
            continue
        event_code = _display(event.get("event_type"), "", 80)
        if event_code:
            raw_events.append(event_code)
        timeline.append({
            "at": _iso_timestamp(event.get("occurred_at")),
            "label": _event_label(event_code),
            "detail": ("Verified" if event.get("verification") == "verified"
                       else "Needs review"),
        })
    for attempt in attempts:
        queue_status = _display(attempt.get("status"), "", 48)
        label, _meaning = dashboard.APPLICATION_DETAIL_STATUS_LABELS.get(
            ("queue", queue_status), (queue_status or "Queue attempt", ""))
        blocker = attempt.get("blocker_code")
        if queue_status.casefold() == "retired":
            plain = copy.describe_retired(
                attempt.get("retired_reason"), _attempt_note(attempt))
        else:
            plain = copy.describe_reason(
                blocker or queue_status, detail=_attempt_note(attempt))
        detail_bits = [plain["headline"]] if plain["headline"] else []
        if attempt.get("attempt_state"):
            state_label, _ = dashboard.APPLICATION_DETAIL_STATUS_LABELS.get(
                ("attempt_state", _display(attempt.get("attempt_state"), "", 48)),
                (_display(attempt.get("attempt_state"), "", 48), ""))
            if state_label:
                detail_bits.append("Attempt state: {}".format(state_label))
        timeline.append({
            "at": _iso_timestamp(_attempt_time(
                attempt, "updated_at", "submitted_at", "outcome_unknown_at",
                "retired_at", "blocked_at", "failed_at", "claimed_at",
                "enqueued_at")),
            "label": "Queue attempt: {}".format(label),
            "detail": " · ".join(detail_bits),
        })
    timeline.sort(key=lambda item: (
        item.get("at") is None,
        item.get("at") or ""), reverse=False)

    attempt_states = [attempt.get("attempt_state") for attempt in attempts
                      if attempt.get("attempt_state")]
    blockers = [attempt.get("blocker_code") for attempt in attempts
                if attempt.get("blocker_code")]
    queue_rows = [{
        "status": _display(attempt.get("status"), "", 48),
        "attempt_state": _display(attempt.get("attempt_state"), "", 48),
        "blocker_code": _display(attempt.get("blocker_code"), "", 80),
        "retired_reason": _display(attempt.get("retired_reason"), "", 48),
        "retired_at": _iso_timestamp(attempt.get("retired_at")),
        "enqueued_at": _iso_timestamp(attempt.get("enqueued_at")),
        "claimed_at": _iso_timestamp(attempt.get("claimed_at")),
        "submitted_at": _iso_timestamp(attempt.get("submitted_at")),
        "updated_at": _iso_timestamp(attempt.get("updated_at")),
    } for attempt in attempts]
    return {
        "title": detail.get("company"),
        "pr_number": pr_number,
        "merge_ready": merge_ready,
        "identity": {
            "key": key,
            "company": detail.get("company"),
            "role": detail.get("role"),
            "application_key": key,
            "source": detail.get("source"),
        },
        "stage": stage,
        "stage_label": copy.stage_label(stage),
        "stage_icon": copy.stage_icon(stage),
        "stage_meaning": detail.get("status_meaning"),
        "next_actions": actions,
        "timeline": timeline,
        "resume": _resume_info(snapshot, key, app, row, state),
        "links": {
            "application": _application_href(key),
            "posting": posting,
            "pr": pr,
        },
        "policy": {
            "hold": bool(policy.get("hold")),
            "banned": bool(policy.get("banned")),
            "active": bool(policy.get("active")),
            "until": policy.get("until"),
            "reason": policy.get("reason"),
            "skipped": skip is not None,
            "skip_reason": (skip.get("reason") if skip else None),
        },
        "advanced": {
            "raw_stage_code": detail.get("stage_code"),
            "queue_rows": queue_rows,
            "attempt_state": _display(attempt_states[-1], "", 48)
            if attempt_states else None,
            "blocker_code": _display(blockers[-1], "", 80) if blockers else None,
            "event_codes": raw_events,
            "provenance": detail.get("provenance"),
        },
    }


# ---------------------------------------------------------------- companies

def build_companies_view(snapshot, query, now=None):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(today=today)
    rows = _rows_with_keys(snapshot)
    holds = []
    for hold in state["gates"]["holds"]:
        entry = dict(hold)
        entry["affected_count"] = sum(
            1 for row in rows if _hold_matches_row(hold, row))
        holds.append(entry)
    skips = []
    for skip in state["skips"]["items"]:
        entry = dict(skip)
        entry["link"] = _safe_url(entry.get("link")) or ""
        skips.append(entry)
    deadlines = list(state["deadlines"]["items"])
    view = query["view"]
    return {
        "view": view,
        "holds": holds if view in ("all", "holds") else [],
        "skips": skips if view in ("all", "skips") else [],
        "deadlines": deadlines if view in ("all", "deadlines") else [],
        "counts": {
            "holds": len(holds),
            "skips": len(skips),
            "deadlines": len(deadlines),
        },
        "source_status": {
            "gates": state["gates"]["status"],
            "skips": state["skips"]["status"],
            "deadlines": state["deadlines"]["status"],
            "automerge": state["automerge"]["status"],
        },
    }


# ---------------------------------------------------------------- activity

_EVENT_LABELS = {
    "rejection": "Rejection recorded",
    "oa_invitation": "Online assessment invitation",
    "interview_invitation": "Interview invitation",
    "availability_request": "Availability request",
    "recruiter_reply": "Recruiter message",
    "offer": "Offer recorded",
    "account_admin": "Account message noted",
}


def _event_label(code):
    code = str(code or "").strip()
    if code in _EVENT_LABELS:
        return _EVENT_LABELS[code]
    if not code:
        return "Event"
    return code.replace("_", " ").capitalize()


def _activity_queue_title(status):
    return {
        "submitted": "Application submitted",
        "outcome_unknown": copy.describe_reason("outcome_unknown")["headline"],
        "blocked": copy.describe_reason("blocked")["headline"],
        "failed": copy.describe_reason("failed")["headline"],
        "in_progress": "Submission attempt started",
        "queued": "Added to submission queue",
        "retry_later": copy.describe_reason("retry_later")["headline"],
        "skipped": "Application skipped",
        "retired": copy.describe_reason("retired")["headline"],
    }.get(status, "Queue record updated")


def _derive_activity(snapshot, state, now=None):
    items = []
    entries = _attempt_entries(snapshot)
    for index, (attempt, canonical, app) in enumerate(entries):
        row = _row_for_app(app) if app is not None else {}
        application_key = (explorer.opaque_key(app.get("application_id"))
                           if app is not None else None)
        company = _display(attempt.get("company") or row.get("company"),
                           "Company unknown", 120)
        role = _display(attempt.get("role") or row.get("role"),
                        "Role unknown", 120)
        status = str(attempt.get("status") or "").strip().casefold()
        blocker = attempt.get("blocker_code")
        note = _attempt_note(attempt)
        title = _activity_queue_title(status)
        if status == "blocked" and blocker:
            title = copy.describe_reason(blocker, detail=note)["headline"]
        elif status == "failed" and blocker:
            title = copy.describe_reason(blocker, detail=note)["headline"]
        elif status == "retired":
            title = copy.describe_retired(
                attempt.get("retired_reason"), note)["headline"]
        at_value = _attempt_time(
            attempt, "submitted_at", "outcome_unknown_at", "retired_at",
            "blocked_at", "failed_at", "claimed_at", "enqueued_at", "updated_at")
        items.append({
            "id": _stable_item_id("act", "queue", attempt.get("attempt_id"),
                                  application_key or company, role, status,
                                  at_value, index),
            "type": "queue",
            "at": _iso_timestamp(at_value),
            "title": title,
            "detail": "{} · {}".format(company, role),
            "application_key": application_key,
            "href": _application_href(application_key),
        })
    for app in _applications(snapshot):
        row = _row_for_app(app)
        application_key = explorer.opaque_key(app.get("application_id"))
        if not application_key:
            continue
        company = _display(row.get("company"), "Company unknown", 120)
        role = _display(row.get("role"), "Role unknown", 120)
        status = dashboard._status_for_row(row)
        stage = copy.funnel_stage_for_application(
            status, (), row.get("applied_date"))
        detail_bits = ["{} · {}".format(company, role)]
        if row.get("stage_since"):
            items.append({
                "id": _stable_item_id("act", "application", application_key,
                                      row.get("stage_since"), status),
                "type": "application",
                "at": _iso_timestamp(row.get("stage_since")),
                "title": "Recorded stage: {}".format(copy.stage_label(stage)),
                "detail": " · ".join(detail_bits),
                "application_key": application_key,
                "href": _application_href(application_key),
            })
        if row.get("applied_date"):
            items.append({
                "id": _stable_item_id("act", "date-claim", application_key,
                                      row.get("applied_date")),
                "type": "application",
                "at": _iso_timestamp(row.get("applied_date")),
                "title": "Application date recorded",
                "detail": "Recorded date claim from the tracker · {}".format(
                    "{} · {}".format(company, role)),
                "application_key": application_key,
                "href": _application_href(application_key),
            })
    aliases = _aliases(snapshot)
    conflicts = _conflicts(snapshot)
    apps_by_id = _apps_by_id(snapshot)
    for event in _list(_facts(snapshot).get("events")):
        if not isinstance(event, dict):
            continue
        event_type = _display(event.get("event_type"), "", 80)
        if event_type == "unrelated":
            continue
        raw_id = event.get("application_id")
        canonical = _canonical_app_id(raw_id, aliases, conflicts)
        app = apps_by_id.get(canonical) if canonical else None
        application_key = (explorer.opaque_key(app.get("application_id"))
                           if app is not None else None)
        row = _row_for_app(app) if app is not None else {}
        company = _display(row.get("company"), "", 120)
        role = _display(row.get("role"), "", 120)
        detail = "Verified" if event.get("verification") == "verified" else "Needs review"
        if company:
            detail = "{} · {}".format(detail, company)
            if role:
                detail += " · {}".format(role)
        items.append({
            "id": _stable_item_id("act", "event", event.get("event_id"),
                                  event_type, event.get("occurred_at")),
            "type": "event",
            "at": _iso_timestamp(event.get("occurred_at")),
            "title": _event_label(event_type),
            "detail": detail,
            "application_key": application_key,
            "href": _application_href(application_key),
        })
    for hold in state["gates"]["holds"]:
        if not hold.get("active"):
            continue
        description = copy.describe_reason(
            "policy_ban" if hold.get("action") == "ban" else "policy_hold",
            detail=("policy ban: {}".format(hold.get("reason") or "")
                    if hold.get("action") == "ban" else
                    "policy hold until {}: {}".format(
                        hold.get("until"), hold.get("reason") or "")))
        items.append({
            "id": _stable_item_id("act", "policy", hold.get("id")),
            "type": "policy",
            "at": None,
            "title": description["headline"],
            "detail": description["explanation"],
            "application_key": None,
            "href": "/jobs/companies/",
        })
    def sort_key(item):
        parsed = _parse_timestamp(item.get("at"))
        return (parsed is None, -(parsed.timestamp()) if parsed else 0,
                item["id"])
    items.sort(key=sort_key)
    return items


def build_activity_view(snapshot, query, now=None, extra_items=None, config=None):
    today = now.date() if isinstance(now, datetime) else now
    state = state_reader.load_state(config=config, today=today)
    items = _derive_activity(snapshot, state, now=now)
    if extra_items:
        items.extend(extra_items)
        items.sort(key=lambda item: (
            _parse_timestamp(item.get("at")) is None,
            -(_parse_timestamp(item.get("at")).timestamp()
              if _parse_timestamp(item.get("at")) else 0)))
    if query["type"] != "all":
        items = [item for item in items if item["type"] == query["type"]]
    since_dt = _parse_since(query.get("since")) if query.get("since") else None
    if since_dt is not None:
        filtered = []
        for item in items:
            parsed = _parse_timestamp(item.get("at"))
            if parsed is not None and parsed >= since_dt:
                filtered.append(item)
        items = filtered
    total = len(items)
    offset = query.get("offset", 0)
    page_size = query.get("limit", ACTIVITY_PAGE_SIZE)
    page = items[offset:offset + page_size]
    next_cursor = (str(offset + page_size)
                   if offset + page_size < total else None)
    return {
        "items": page,
        "next_cursor": next_cursor,
        "total": total,
        "filters": {"type": query["type"], "since": query.get("since")},
    }


# ---------------------------------------------------------------- diagnostics

def build_diagnostics_sources_view(snapshot):
    model = dashboard.build_system_health_view_model(snapshot)
    raw_by_anchor = {
        "source-" + re.sub(r"[^a-z0-9_-]", "", str(name).lower()): name
        for name in _as_dict(snapshot.get("sources"))
    }
    rows = []
    for row in model.get("rows", []):
        enriched = dict(row)
        enriched["raw_id"] = raw_by_anchor.get(row.get("id"))
        rows.append(enriched)
    return {
        "title": model.get("title", "System health"),
        "columns": model.get("columns", ["Source", "State", "Last update"]),
        "rows": rows,
        "empty_label": model.get("empty_label"),
    }


def build_diagnostics_tailoring_view(snapshot):
    return dashboard.build_tailoring_view_model(snapshot)
