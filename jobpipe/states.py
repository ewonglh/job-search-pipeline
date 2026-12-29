"""Application states, legal transitions and the approval guard.

``transition()`` is the only way application code should change a state: it
checks the move, updates the row and appends the audit event in one transaction.
"""
import enum
import json
import re
from datetime import date, datetime, time, timedelta
from urllib.parse import urlsplit

from jobpipe import db


class State(str, enum.Enum):
    DISCOVERED = "discovered"
    RANKED = "ranked"
    SELECTED = "selected"
    SKIPPED = "skipped"
    TAILORING = "tailoring"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    QUEUED = "queued"
    CLAIMED = "claimed"
    SUBMITTED = "submitted"
    INTERVIEW = "interview"
    REJECTED = "rejected"
    OFFER = "offer"
    WITHDRAWN = "withdrawn"
    BLOCKED = "blocked"
    FAILED = "failed"
    RETIRED = "retired"


S = State
PRE_QUEUE = frozenset((S.DISCOVERED, S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.APPROVED))
OUTCOMES = frozenset((S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN))
_STOPS = {S.SKIPPED, S.BLOCKED, S.FAILED, S.RETIRED}

TRANSITIONS = {
    S.DISCOVERED: {S.RANKED} | _STOPS,
    S.RANKED: {S.SELECTED} | _STOPS,
    S.SELECTED: {S.TAILORING} | _STOPS,
    S.TAILORING: {S.IN_REVIEW} | _STOPS,
    S.IN_REVIEW: {S.APPROVED, S.TAILORING} | _STOPS,     # tailoring: changes requested
    S.APPROVED: {S.QUEUED, S.IN_REVIEW} | _STOPS,        # in_review: approval went stale
    S.QUEUED: {S.CLAIMED} | _STOPS,
    S.CLAIMED: {S.SUBMITTED, S.QUEUED} | _STOPS,         # queued: claim released
    S.SUBMITTED: set(OUTCOMES),
    S.INTERVIEW: {S.OFFER, S.REJECTED, S.WITHDRAWN},
    S.OFFER: {S.WITHDRAWN},
    S.REJECTED: set(),
    S.WITHDRAWN: set(),
    S.SKIPPED: {S.RANKED, S.RETIRED},                    # owner reconsidered or retired
    # Never straight to approved: a parked row goes back through review.
    S.BLOCKED: {S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.QUEUED, S.SUBMITTED,
                S.SKIPPED, S.FAILED, S.RETIRED},
    S.FAILED: {S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.QUEUED, S.SKIPPED, S.BLOCKED,
               S.RETIRED},
    S.RETIRED: set(),
}

HASHES = ("head_sha", "master_sha", "jd_sha", "profile_sha", "artifact_sha")
HASH_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# Reason prefix for an attempt that may or may not have been sent.
OUTCOME_UNKNOWN = "outcome_unknown"
# Actor of events that copy the flat files, as opposed to moves made here.
LEGACY_ACTOR = "legacy-import"
# Actor of events mirrored from a flat-file write as it happens (dual_write.py).
SHADOW_ACTOR = "dual-write"
# Neither is a move made here, so an import may still correct the application.
COPY_ACTORS = (LEGACY_ACTOR, SHADOW_ACTOR)


class TransitionError(ValueError):
    """The requested state change is not allowed."""


class PolicyError(TransitionError):
    """The owner's skip list, a ban or a hold covers this application."""


class ApprovalError(TransitionError):
    """The review does not approve exactly what would be sent."""


def _application(conn, app_id):
    row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    if row is None:
        raise TransitionError("application %s does not exist" % app_id)
    return row


def _evidence(value):
    return json.dumps({} if value is None else value, ensure_ascii=False, sort_keys=True)


def create(conn, posting_identity, *, actor, company="", role="", link="", source="",
           slug="", priority=0, reason="", evidence=None, now=None):
    """Insert a newly discovered posting with its first event; return its id."""
    stamp = db.timestamp(now)
    with db.transaction(conn):
        app_id = conn.execute(
            "INSERT INTO applications (posting_identity, company, role, link, source, slug, "
            "state, priority, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (posting_identity, company, role, link, source, slug, S.DISCOVERED.value, priority,
             stamp, stamp)).lastrowid
        add_event(conn, app_id, None, S.DISCOVERED, actor, reason, evidence, stamp)
    return app_id


def add_event(conn, app_id, from_state, to_state, actor, reason, evidence, stamp):
    if not str(actor or "").strip():
        raise TransitionError("an actor is required")
    conn.execute(
        "INSERT INTO events (application_id, from_state, to_state, actor, reason, "
        "evidence_json, ts) VALUES (?,?,?,?,?,?,?)",
        (app_id, State(from_state).value if from_state else None, State(to_state).value,
         actor, reason or "", _evidence(evidence), stamp))


def record_review(conn, app_id, verdict, *, reviewer, summary="", checked_at=None, **hashes):
    """Append a review. An ``approve`` must carry every hash in ``HASHES``."""
    unknown = set(hashes) - set(HASHES)
    if unknown:
        raise TypeError("unknown review hash: %s" % ", ".join(sorted(unknown)))
    if not str(reviewer or "").strip():
        raise ApprovalError("a reviewer is required")
    if verdict == "approve":
        _require_hashes(hashes)
    with db.transaction(conn):
        app = _application(conn, app_id)
        return conn.execute(
            "INSERT INTO reviews (application_id, pr_number, verdict, head_sha, master_sha, "
            "jd_sha, profile_sha, artifact_sha, reviewer, checked_at, summary) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (app_id, app["pr_number"], verdict) + tuple(hashes.get(h) or "" for h in HASHES)
            + (reviewer, db.timestamp(checked_at), summary)).lastrowid


def _require_hashes(values):
    given = dict(values)
    bad = [name for name in HASHES if not HASH_RE.fullmatch(str(given.get(name) or ""))]
    if bad:
        raise ApprovalError("the review has no valid %s" % ", ".join(bad))


def check_approval(conn, app_id, current_hashes=None):
    """Raise ApprovalError unless the newest review approves the current content.

    The review must always be complete. ``current_hashes`` (any of ``HASHES``)
    must match it exactly; a hash that is passed but empty is a mismatch.
    """
    current = dict(current_hashes or {})
    unknown = set(current) - set(HASHES)
    if unknown:
        raise ApprovalError("unknown review hash: %s" % ", ".join(sorted(unknown)))
    review = conn.execute("SELECT * FROM reviews WHERE application_id = ? "
                          "ORDER BY id DESC LIMIT 1", (app_id,)).fetchone()
    if review is None or review["verdict"] != "approve":
        raise ApprovalError("the newest review is not an approval")
    if not review["valid"]:
        raise ApprovalError("the approval does not meet the review contract")
    _require_hashes(review)
    if review["pr_number"] != _application(conn, app_id)["pr_number"]:
        raise ApprovalError("the approval is for a different pull request")
    stale = sorted(name for name, value in current.items() if value != review[name])
    if stale:
        raise ApprovalError("the approval is stale: %s changed" % ", ".join(stale))


def company_pattern(name):
    return "company:" + " ".join(str(name or "").split()).casefold()


def host_pattern(host):
    return "host:" + str(host).strip().strip(".").lower()


def _patterns(row):
    """Every policy pattern that covers this application."""
    try:
        host = (urlsplit(row["link"]).hostname or "").strip(".")
    except ValueError:
        host = ""
    labels = host.split(".") if host else []
    return [company_pattern(row["company"])] + [
        host_pattern(".".join(labels[n:])) for n in range(len(labels))]


def posting_name(row):
    name = tuple(" ".join(str(row[key] or "").split()).casefold() for key in ("company", "role"))
    return name if all(name) else None


def owner_exclusions(conn, *, now=None):
    """Return ``check(application)`` -> None or (reason, retry_after or None).

    Covers the imported skip list and the active ``policy`` rows. As in the
    flat-file lanes, a skip covers its posting and any with the same company and
    role, and a hold includes its last day in local time.
    """
    today = datetime.fromisoformat(
        db.timestamp(now).replace("Z", "+00:00")).astimezone().date().isoformat()
    policy = {}
    # Holds first and the longest last, then bans, so the strongest rule wins.
    for rule in conn.execute("SELECT * FROM policy WHERE active = 1 "
                             "ORDER BY action = 'hold' DESC, hold_until"):
        if rule["action"] != "hold" or not rule["hold_until"] or rule["hold_until"] >= today:
            policy[rule["match_pattern"]] = rule
    # Skipped in the file, unless somebody has since taken it off the skip list here.
    skipped_ids, skipped_names = set(), set()
    for app in conn.execute(
            "SELECT id, company, role, payload_json FROM applications "
            "WHERE payload_json LIKE '%\"skipped\"%' AND id NOT IN (SELECT application_id "
            "FROM events WHERE from_state = 'skipped' AND actor NOT IN (?, ?))", COPY_ACTORS):
        rows = json.loads(app["payload_json"]).get("skipped")
        if rows:
            skipped_ids.add(app["id"])
            skipped_names |= {posting_name({"company": row.get("company"),
                                             "role": row.get("role")}) for row in rows}
    skipped_names.discard(None)

    def check(app):
        if app["id"] in skipped_ids or posting_name(app) in skipped_names:
            return "skip_list: the owner skipped this posting", None
        rules = [policy[name] for name in _patterns(app) if name in policy]
        if not rules:
            return None
        rule = max(rules, key=lambda r: (r["action"] != "hold" or not r["hold_until"],
                                         r["hold_until"] or ""))
        if rule["action"] == "hold" and rule["hold_until"]:
            after = date.fromisoformat(rule["hold_until"][:10]) + timedelta(days=1)
            return ("policy hold until %s: %s" % (rule["hold_until"], rule["reason"]),
                    db.timestamp(datetime.combine(after, time()).astimezone()))
        return "policy %s: %s" % (rule["action"], rule["reason"]), None

    return check


def transition(conn, app_id, to_state, *, actor, reason="", evidence=None, retry_after=None,
               current_hashes=None, claim_owner=None, submitted_at=None, pr_number=None,
               variant=None, now=None):
    """Move one application and append its event atomically; return the new row.

    ``claim_owner`` defaults to ``actor`` when claiming. ``retry_after`` applies
    to ``queued`` and ``blocked`` only, ``current_hashes`` to ``queued``, and
    ``pr_number`` and ``variant`` to ``in_review``.
    """
    try:
        target = State(to_state)
    except ValueError:
        raise TransitionError("unknown state: %s" % to_state) from None
    if target in _STOPS and not str(reason or "").strip():
        raise TransitionError("%s needs a reason" % target.value)
    if retry_after is not None and target not in (S.QUEUED, S.BLOCKED):
        raise TransitionError("retry_after does not apply to %s" % target.value)
    if current_hashes is not None and target is not S.QUEUED:
        raise TransitionError("current_hashes does not apply to %s" % target.value)
    if (pr_number is not None or variant is not None) and target is not S.IN_REVIEW:
        raise TransitionError("pr_number and variant are set when entering in_review")
    stamp = db.timestamp(now)
    with db.transaction(conn):
        app = _application(conn, app_id)
        source = State(app["state"])
        if target not in TRANSITIONS[source]:
            raise TransitionError("illegal transition: %s -> %s" % (source.value, target.value))
        if target is S.CLAIMED:
            excluded = owner_exclusions(conn, now=now)(app)
            if excluded:
                raise PolicyError(excluded[0])
        # enqueued_at marks a row that already passed the approval guard. Going
        # back before the queue clears it, so a parked row cannot skip review.
        if target is S.QUEUED and (source is S.APPROVED or current_hashes
                                   or not app["enqueued_at"]):
            check_approval(conn, app_id, current_hashes)
        if source is S.BLOCKED and app["reason"].startswith(OUTCOME_UNKNOWN) \
                and not evidence:
            raise TransitionError("evidence is needed to resolve an unknown outcome")
        if source is S.BLOCKED and target is S.SUBMITTED \
                and not (app["enqueued_at"] and app["attempts"]):
            raise TransitionError("only a claimed application can be submitted")

        claiming = target is S.CLAIMED
        changes = {
            "state": target.value,
            "reason": reason or "",
            "retry_after": db.timestamp(retry_after) if retry_after is not None else None,
            "claim_owner": (claim_owner or actor) if claiming else None,
            "claim_started_at": stamp if claiming else None,
            "updated_at": stamp,
        }
        if claiming:
            changes["attempts"] = app["attempts"] + 1
        if target is S.QUEUED:
            changes["enqueued_at"] = app["enqueued_at"] or stamp
        elif target in PRE_QUEUE:
            changes["enqueued_at"] = None
        if pr_number is not None:
            changes["pr_number"] = pr_number
        if variant is not None:
            changes["variant"] = variant
        if target is S.SUBMITTED:
            changes["submitted_at"] = submitted_at or stamp
        conn.execute("UPDATE applications SET %s WHERE id = ?"
                     % ", ".join(name + " = ?" for name in changes),
                     tuple(changes.values()) + (app_id,))
        add_event(conn, app_id, source, target, actor, reason, evidence, stamp)
        return _application(conn, app_id)


def claimable(conn, now=None):
    return conn.execute(
        "SELECT * FROM applications WHERE state = 'queued' "
        "AND (retry_after IS NULL OR retry_after <= ?) "
        "ORDER BY priority DESC, enqueued_at ASC, pr_number ASC, id ASC",
        (db.timestamp(now),)).fetchall()


def select_next_claimable(conn, *, now=None):
    """Return the next claimable row or None. One bad row never hides the rest.

    Rows on the skip list or under a ban or hold are passed over, not changed.
    """
    check = owner_exclusions(conn, now=now)
    return next((row for row in claimable(conn, now) if not check(row)), None)


def claim_next(conn, *, actor, claim_owner=None, now=None):
    """Claim the next row and return it, or None when nothing is claimable.

    Excluded rows ahead of it are parked as blocked. A held row gets the end of
    its hold as ``retry_after``, so ``requeue_due_blocked`` brings it back.
    """
    with db.transaction(conn):
        check = owner_exclusions(conn, now=now)
        for row in claimable(conn, now):
            excluded = check(row)
            if not excluded:
                return transition(conn, row["id"], S.CLAIMED, actor=actor,
                                  claim_owner=claim_owner, now=now)
            park_blocked(conn, row["id"], actor=actor, reason=excluded[0],
                         retry_after=excluded[1], now=now)
    return None


def requeue_due_blocked(conn, *, now=None, actor="scheduler"):
    """Queue every blocked row whose ``retry_after`` has passed.

    Returns ``requeued`` rows and ``refused`` ones, each with why. A refused row,
    such as an unknown outcome, stays blocked and does not stop the others.
    """
    result = {"requeued": [], "refused": []}
    with db.transaction(conn):
        due = conn.execute(
            "SELECT * FROM applications WHERE state = 'blocked' AND retry_after IS NOT NULL "
            "AND retry_after <= ? ORDER BY retry_after, id", (db.timestamp(now),)).fetchall()
        for row in due:
            item = {"id": row["id"], "pr_number": row["pr_number"],
                    "retry_after": row["retry_after"], "reason": row["reason"]}
            try:
                transition(conn, row["id"], S.QUEUED, actor=actor, now=now,
                           reason="retry_after %s passed" % row["retry_after"])
                result["requeued"].append(item)
            except TransitionError as exc:
                result["refused"].append(dict(item, error=str(exc)))
    return result


def park_blocked(conn, app_id, *, actor, reason, retry_after=None, evidence=None, now=None):
    """Move a row that cannot be processed out of the queue, so the lane continues."""
    return transition(conn, app_id, S.BLOCKED, actor=actor, reason=reason,
                      retry_after=retry_after, evidence=evidence, now=now)
