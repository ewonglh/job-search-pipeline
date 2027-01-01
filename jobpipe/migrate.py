"""Import the legacy flat files into SQLite. The files are only ever read.

Rows that describe one posting become one application; every original row is
kept unchanged in ``payload_json``. The import can be repeated: while the files
stay authoritative it refreshes what it imported, and it never overwrites the
state of an application that something else has moved since.
"""
import collections
import json
import os
import subprocess
import sys
from datetime import datetime

from jobpipe import db, paths, states
from jobpipe.states import State as S

ACTOR = states.LEGACY_ACTOR
SOURCES = ("queue", "tracker", "skipped", "work")

QUEUE_STATES = {
    "queued": S.QUEUED,
    "retry_later": S.QUEUED,        # claimable again once retry_after passes
    "in_progress": S.CLAIMED,
    "submitted": S.SUBMITTED,
    "blocked": S.BLOCKED,
    "outcome_unknown": S.BLOCKED,   # may have been sent, so never claimable
    "failed": S.FAILED,
    "skipped": S.SKIPPED,
    "retired": S.RETIRED,
}
TRACKER_STATES = {
    "applied": S.SUBMITTED, "submitted": S.SUBMITTED,
    "to_apply": S.SELECTED, "todo": S.SELECTED, "not_applied": S.SELECTED,
    "found": S.DISCOVERED, "tailored": S.TAILORING, "ready": S.TAILORING,
    "callback": S.INTERVIEW, "screening": S.INTERVIEW, "oa": S.INTERVIEW,
    "assessment": S.INTERVIEW, "interview": S.INTERVIEW, "interviewing": S.INTERVIEW,
    "offer": S.OFFER, "offered": S.OFFER, "accepted": S.OFFER,
    "rejected": S.REJECTED, "withdrawn": S.WITHDRAWN, "declined": S.WITHDRAWN,
}
# Used for a posting that only has a work item, from its newest review.
REVIEW_STATES = {"approve": S.APPROVED, "merged": S.APPROVED, "closed": S.SKIPPED}

# gates.yaml has no permanent hold, so a date this far out means "never".
BAN_FROM = "2099-01-01"

SENT = states.OUTCOMES | {S.SUBMITTED}


def _rank(state):
    """Duplicate precedence: outcome, submitted, active, retired, blocked, skipped, failed."""
    if state in states.OUTCOMES:
        return 7
    return {S.SUBMITTED: 6, S.QUEUED: 5, S.CLAIMED: 5, S.RETIRED: 4,
            S.BLOCKED: 3, S.SKIPPED: 2, S.FAILED: 1}.get(state, 0)


class LegacyError(ValueError):
    """The legacy files cannot be read safely."""


def read_legacy(*, queue_path, skipped_path, review_state_path, work_dir=None,
                applications_path=None, gates_path=None):
    """Parse the flat files with the scripts' own parsers, in a child process."""
    request = {"queue": queue_path, "skipped": skipped_path, "reviews": review_state_path,
               "work": work_dir, "tracker": applications_path,
               "gates": gates_path}
    request = {key: os.path.abspath(os.fspath(value)) if value else None
               for key, value in request.items()}
    proc = subprocess.run(
        [sys.executable, "-B", os.path.join(paths.PACKAGE, "_legacy.py"), paths.scripts_dir()],
        input=json.dumps(request), capture_output=True, text=True)
    if proc.returncode:
        lines = proc.stderr.strip().splitlines()
        raise LegacyError(lines[-1] if lines else "the legacy reader failed")
    return json.loads(proc.stdout)


def _state_of(source, row):
    """Return (state, True when the legacy status is known)."""
    if source == "skipped":
        return S.SKIPPED, True
    if source == "work":
        return S.SELECTED, True
    status = str(row.get("status") or ("queued" if source == "queue" else "applied"))
    if source == "queue":
        # Unknown means a person has to look; it must not become claimable.
        return QUEUE_STATES.get(status, S.BLOCKED), status in QUEUE_STATES
    # A tracker row normally exists because something was sent.
    return TRACKER_STATES.get(status.lower(), S.SUBMITTED), status.lower() in TRACKER_STATES


def tracker_state(row):
    """The state that a tracker row's status stands for."""
    return _state_of("tracker", row)[0]


def member(source, number, item):
    """Return one described row with its source, position and implied state."""
    state, known = _state_of(source, item["row"])
    return dict(item, source=source, index=number, state=state, known=known)


def group(legacy):
    """Join rows that describe one posting; return a list of member lists.

    Rows join on a shared requisition or link. A tracker or skip row may also
    join through its PR, when exactly one group has that PR.
    """
    groups, by_key, by_pr = [], {}, collections.defaultdict(list)
    for source in SOURCES:
        for number, item in enumerate(legacy[source], 1):
            names = set(item["keys"]) | {item["identity"]}
            found = [by_key[name] for name in sorted(names) if name in by_key]
            found = [g for g in found if compatible(g, item)]
            if not found and source != "queue" and item["pr_number"]:
                same_pr = by_pr[item["pr_number"]]
                found = [g for g in same_pr if compatible(g, item)] if len(same_pr) == 1 else []
            if found:
                target = found[0]
            else:
                target = []
                groups.append(target)
            target.append(member(source, number, item))
            for name in names:
                by_key.setdefault(name, target)
            if item["pr_number"] and not any(g is target for g in by_pr[item["pr_number"]]):
                by_pr[item["pr_number"]].append(target)
    return groups


def compatible(members, item):
    """Two different verified requisitions are never one application."""
    known = {m["requisition"] for m in members if m["requisition"]}
    return not item["requisition"] or not known or item["requisition"] in known


def _order(member):
    return (-_rank(member["state"]), SOURCES.index(member["source"]))


def rank_members(members):
    """Best row first. Equal rows: newest enqueue, then highest PR."""
    newest = sorted(members, key=lambda m: (m["enqueued_at"], m["pr_number"] or 0), reverse=True)
    return sorted(newest, key=_order)


def _reason(member):
    row, state = member["row"], member["state"]
    if state is S.RETIRED:
        code = str(row.get("retired_reason") or "").strip()
        note = str(row.get("retired_note") or "").strip()
        if code and note:
            return "%s: %s" % (code, note)
        return code or note or "legacy retired"
    if state not in (S.BLOCKED, S.FAILED, S.SKIPPED):
        return ""
    status = str(row.get("status") or "")
    text = str((row.get("blocked_notes") if status == "blocked" else None)
               or (row.get("skip_note") if status == "skipped" else None)
               or row.get("reason") or row.get("notes") or "").strip()
    if status == "outcome_unknown":
        return ("%s: %s" % (states.OUTCOME_UNKNOWN, text)).rstrip(": ")
    if not member["known"]:
        return ("unknown legacy status '%s': %s" % (status, text)).rstrip(": ")
    return text or "legacy %s" % (status or member["source"])


def _attempts(row):
    try:
        history = json.loads(row.get("attempt_history") or "[]")
    except (TypeError, ValueError):
        history = []
    current = 1 if row.get("attempt_id") or row.get("claimed_at") else 0
    return max(current, len(history) if isinstance(history, list) else 0)


def columns(members, reviews=()):
    """The application columns that the legacy rows of one posting imply."""
    ranked = rank_members(members)
    best = ranked[0]
    queue_rows = [m for m in ranked if m["source"] == "queue"]
    state, reason = best["state"], _reason(best)
    if best["source"] == "work" and reviews:
        newest = reviews[-1]["entry"]
        state = REVIEW_STATES.get(newest.get("verdict"), S.IN_REVIEW)
        if state is S.SKIPPED:
            reason = str(newest.get("close_reason") or newest.get("top") or "review closed")

    def first(key):
        return next((str(m["row"][key]) for m in ranked if m["row"].get(key)), "")

    pr_number = next((m["pr_number"] for m in ranked if m["pr_number"]), None)
    if pr_number is None and best["source"] == "work" and reviews:
        pr_number = reviews[-1]["pr_number"]
    variant = first("variant")
    parts = variant.strip("/").split("/")
    claimed = state is S.CLAIMED
    payload = {}
    for source in SOURCES:
        rows = [m["row"] for m in members if m["source"] == source]
        if rows:
            payload[source] = rows
    return {
        "company": first("company"), "role": first("role"), "link": first("link"),
        "source": first("source"),
        "slug": first("slug") or (parts[1] if len(parts) > 1 and parts[0] == "variants" else ""),
        "state": state.value, "reason": reason,
        # The queue sorts an unreadable time first; keep that, and keep it set.
        "enqueued_at": (queue_rows[0]["enqueued_at"] or "1970-01-01T00:00:00Z")
                       if queue_rows else None,
        "retry_after": (best["retry_after"] or None)
                       if state in (S.QUEUED, S.BLOCKED) else None,
        "attempts": max([_attempts(m["row"]) for m in queue_rows] or [0]),
        "submitted_at": (first("submitted_at") or first("applied_date") or None)
                        if state in SENT else None,
        "pr_number": pr_number, "variant": variant,
        "claim_owner": (str(best["row"].get("runner_id") or "") or "legacy") if claimed else None,
        "claim_started_at": (best["claimed_at"] or None) if claimed else None,
        "payload_json": dump(payload),
    }


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def link_reviews(legacy, groups):
    """Return {group position: its reviews, oldest PR first} by PR, then by identity."""
    by_pr, by_identity = {}, {}
    for position, members in enumerate(groups):
        for member in members:
            by_identity.setdefault(member["identity"], position)
            if member["pr_number"]:
                by_pr.setdefault(member["pr_number"], position)
    linked = collections.defaultdict(list)
    for review in legacy["reviews"]:
        position = by_pr.get(review["pr_number"], by_identity.get(review["identity"]))
        linked[position].append(review)     # None collects the unlinked ones
    return linked


_IDENTITY = None


def _identity():
    global _IDENTITY
    if _IDENTITY is None:
        _IDENTITY = paths.script_module("application_identity")
    return _IDENTITY


def _row_keys(row):
    identity = _identity()
    keys = set(identity.posting_keys(row))
    try:
        keys.add(identity.application_id(row))
    except ValueError:
        pass
    return keys


def _application_keys(app):
    """Return (aliases, verified requisitions) from an application's stored rows."""
    identity = _identity()
    keys, requisitions = {app["posting_identity"]}, set()
    payload = json.loads(app["payload_json"])
    for source in SOURCES:
        for row in payload.get(source, ()):
            if not isinstance(row, dict):
                continue
            keys.update(_row_keys(row))
            requisition = identity.requisition_key(row)
            if requisition:
                requisitions.add(requisition)
    keys.discard("")
    return keys, requisitions


def find_applications(conn, members):
    """Existing applications with any identity these rows have had, oldest first.

    A work or queue row may gain a verified requisition after the application
    was created under its link identity, so a row's identity can change while
    its posting keys stay the same. Match both, and never merge conflicting
    verified requisitions.
    """
    names = sorted({m["identity"] for m in members})
    found = conn.execute("SELECT * FROM applications WHERE posting_identity IN (%s) ORDER BY id"
                        % ",".join("?" * len(names)), names).fetchall()
    if found:
        return found
    wanted = set()
    for item in members:
        wanted.add(item["identity"])
        wanted.update(item.get("keys") or ())
        if item.get("requisition"):
            wanted.add(item["requisition"])
    wanted.discard("")
    requisitions = {m["requisition"] for m in members if m.get("requisition")}
    matches = []
    for app in conn.execute("SELECT * FROM applications ORDER BY id"):
        keys, known = _application_keys(app)
        if not wanted & keys:
            continue
        if requisitions and known and not requisitions & known:
            continue
        matches.append(app)
    return matches


def _moved_natively(conn, app_id):
    return conn.execute("SELECT 1 FROM events WHERE application_id = ? "
                        "AND actor NOT IN (?, ?)", (app_id,) + states.COPY_ACTORS).fetchone() is not None


def insert_application(conn, members, values, stamp):
    """Insert the application for a new group of rows; return its id."""
    best = rank_members(members)[0]
    identity = next((m["requisition"] for m in members if m["requisition"]), best["identity"])
    values = dict(values, posting_identity=identity, created_at=stamp, updated_at=stamp)
    return conn.execute(
        "INSERT INTO applications (%s) VALUES (%s)"
        % (", ".join(values), ", ".join("?" * len(values))), tuple(values.values())).lastrowid


def _write_application(conn, members, reviews, stamp):
    """Return (application id, 'created', 'updated', 'unchanged' or 'kept')."""
    values = columns(members, reviews)
    existing = find_applications(conn, members)
    if not existing:
        app_id = insert_application(conn, members, values, stamp)
        outcome, before = "created", None
    else:
        app = existing[0]
        app_id, before, outcome = app["id"], app["state"], "updated"
        if _moved_natively(conn, app_id):
            if before != values["state"]:
                return app_id, "kept"
            values = {"payload_json": values["payload_json"]}
        if all(app[name] == value for name, value in values.items()):
            return app_id, "unchanged"
        values["updated_at"] = stamp
        conn.execute("UPDATE applications SET %s WHERE id = ?"
                     % ", ".join(name + " = ?" for name in values),
                     tuple(values.values()) + (app_id,))
    after = values.get("state", before)
    if after != before:
        # A copy of what the files say, not a move, so TRANSITIONS does not apply.
        states.add_event(conn, app_id, before, after, ACTOR, values["reason"],
                         {"rows": ["%s:%d" % (m["source"], m["index"]) for m in members]}, stamp)
    return app_id, outcome


def review_columns(review):
    entry = review["entry"]
    audit = entry.get("audit") if isinstance(entry.get("audit"), dict) else {}
    return {
        "pr_number": review["pr_number"], "verdict": str(entry.get("verdict") or ""),
        "head_sha": str(entry.get("review_head_sha") or ""),
        "master_sha": review["master_sha"], "jd_sha": review["jd_sha"],
        "profile_sha": review["profile_sha"], "artifact_sha": review["artifact_sha"],
        "reviewer": str(entry.get("reviewer_version") or ""),
        "checked_at": str(audit.get("checked_at") or entry.get("date") or ""),
        "summary": str(audit.get("summary") or entry.get("top") or ""),
        "valid": int(review["valid"]), "origin": "legacy", "payload_json": dump(entry),
    }


def latest_legacy_review(conn, pr_number):
    return conn.execute("SELECT * FROM reviews WHERE origin = 'legacy' AND pr_number = ? "
                        "ORDER BY id DESC LIMIT 1", (pr_number,)).fetchone()


def write_review(conn, app_id, review):
    """Append a changed review; an unchanged one only gains a missing link."""
    values = review_columns(review)
    latest = latest_legacy_review(conn, review["pr_number"])
    if latest is not None and all(latest[name] == value for name, value in values.items()):
        if latest["application_id"] == app_id:
            return "unchanged"
        conn.execute("UPDATE reviews SET application_id = ? WHERE id = ?", (app_id, latest["id"]))
        return "relinked"
    values["application_id"] = app_id
    conn.execute("INSERT INTO reviews (%s) VALUES (%s)"
                 % (", ".join(values), ", ".join("?" * len(values))), tuple(values.values()))
    return "created"


def policy_rows(gates):
    """Return {pattern: columns}, one row for each company alias and host in ``gates``."""
    wanted = {}
    for entry in gates:
        until = str(entry.get("gate_until") or "")
        until = datetime.strptime(until, "%Y-%m-%d").date().isoformat() if until else None
        if until and until >= BAN_FROM:
            until = None
        values = {"action": "hold" if until else "ban", "hold_until": until,
                  "reason": str(entry.get("reason") or ""), "active": 1}
        aliases = entry.get("company_aliases") or []
        patterns = [states.company_pattern(alias) for alias in aliases]
        if entry.get("host"):
            patterns.append(states.host_pattern(entry["host"]))
        for pattern in patterns:
            current = wanted.get(pattern)
            # A pattern listed twice keeps the longer block.
            if current is None or current["hold_until"] and (
                    not until or until > current["hold_until"]):
                wanted[pattern] = values
    return wanted


def import_policy(conn, gates):
    """Make the imported policy rows match the parsed gates.yaml; return counts.

    A rule that left the file is switched off, not deleted. Rules that did not
    come from the file are never touched.
    """
    counts = dict.fromkeys(("created", "updated", "unchanged", "deactivated"), 0)
    wanted = policy_rows(gates)
    with db.transaction(conn):
        existing = {row["match_pattern"]: row for row in
                    conn.execute("SELECT * FROM policy WHERE origin = 'legacy'")}
        for pattern, values in wanted.items():
            row = existing.get(pattern)
            if row is None:
                conn.execute("INSERT INTO policy (match_pattern, action, hold_until, reason, "
                             "active, origin) VALUES (?,?,?,?,?,'legacy')",
                             (pattern,) + tuple(values.values()))
                counts["created"] += 1
            elif all(row[name] == value for name, value in values.items()):
                counts["unchanged"] += 1
            else:
                conn.execute("UPDATE policy SET action = ?, hold_until = ?, reason = ?, "
                             "active = ? WHERE id = ?", tuple(values.values()) + (row["id"],))
                counts["updated"] += 1
        for pattern, row in existing.items():
            if pattern not in wanted and row["active"]:
                conn.execute("UPDATE policy SET active = 0 WHERE id = ?", (row["id"],))
                counts["deactivated"] += 1
    return counts


def _brief(member):
    return {"source": member["source"], "row": member["index"],
            "pr_number": member["pr_number"], "state": member["state"].value}


class _DryRun(Exception):
    pass


def import_legacy(conn, *, queue_path, skipped_path, review_state_path, work_dir,
                  applications_path=None, gates_path=None, dry_run=False):
    """Import everything in one transaction and return a JSON-serialisable summary.

    ``duplicates`` lists postings with more than one row in the same file and
    ``disagreements`` those whose files imply different states; each names the
    row that was kept. ``skip_list_conflicts`` are claimable or blocked although
    the owner skipped the posting. ``kept`` counts rows moved natively since.
    ``policy`` is None, and the stored policy unchanged, without a gates file.
    """
    legacy = read_legacy(queue_path=queue_path, skipped_path=skipped_path,
                         review_state_path=review_state_path, work_dir=work_dir,
                         applications_path=applications_path, gates_path=gates_path)
    groups = group(legacy)
    linked = link_reviews(legacy, groups)
    summary = {
        "dry_run": bool(dry_run),
        "sources": {name: len(legacy[name]) for name in SOURCES + ("reviews",)},
        "missing_sources": legacy["missing"],
        "ignored_work_files": legacy["ignored_work_files"],
        "applications": dict.fromkeys(("created", "updated", "unchanged", "kept"), 0),
        "reviews": dict.fromkeys(("created", "relinked", "unchanged"), 0),
        "unlinked_reviews": len(linked[None]),
        "duplicates": [], "disagreements": [], "skip_list_conflicts": [], "unknown_statuses": [],
        "policy": None,
    }
    stamp = db.timestamp()
    try:
        with db.transaction(conn):
            for position, members in enumerate(groups):
                app_id, outcome = _write_application(conn, members, linked[position], stamp)
                summary["applications"][outcome] += 1
                for review in linked[position]:
                    summary["reviews"][write_review(conn, app_id, review)] += 1
                _describe_group(summary, members)
            for review in linked[None]:
                summary["reviews"][write_review(conn, None, review)] += 1
            if legacy["gates"] is not None:
                summary["policy"] = import_policy(conn, legacy["gates"])
            db.set_meta(conn, "legacy_imported_at", stamp)
            summary["states"] = dict(conn.execute(
                "SELECT state, COUNT(*) FROM applications GROUP BY state ORDER BY state"
            ).fetchall())
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return summary


def _describe_group(summary, members):
    ranked = rank_members(members)
    note = {"kept": _brief(ranked[0]), "dropped": [_brief(m) for m in ranked[1:]]}
    flat = [m for m in ranked if m["source"] != "work"]
    if max(collections.Counter(m["source"] for m in members).values()) > 1:
        summary["duplicates"].append(note)
    elif len({m["state"] for m in flat}) > 1 and not (
            {m["state"] for m in flat} <= SENT):   # applied, then an outcome: no conflict
        summary["disagreements"].append(note)
    if ranked[0]["state"] in (S.QUEUED, S.CLAIMED, S.BLOCKED) \
            and any(m["source"] == "skipped" for m in members):
        summary["skip_list_conflicts"].append(note)
    summary["unknown_statuses"] += [_brief(m) for m in members if not m["known"]]
