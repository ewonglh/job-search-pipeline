"""Application states, legal transitions and the approval guard.

``transition()`` is the only way application code should change a state: it
checks the move, updates the row and appends the audit event in one transaction.
"""
import enum
import json
import re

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


S = State
PRE_QUEUE = frozenset((S.DISCOVERED, S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.APPROVED))
OUTCOMES = frozenset((S.INTERVIEW, S.REJECTED, S.OFFER, S.WITHDRAWN))
_STOPS = {S.SKIPPED, S.BLOCKED, S.FAILED}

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
    S.SKIPPED: {S.RANKED},                               # owner reconsidered
    # Never straight to approved: a parked row goes back through review.
    S.BLOCKED: {S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.QUEUED, S.SUBMITTED,
                S.SKIPPED, S.FAILED},
    S.FAILED: {S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW, S.QUEUED, S.SKIPPED, S.BLOCKED},
}

HASHES = ("head_sha", "master_sha", "jd_sha", "profile_sha", "artifact_sha")
HASH_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
# Reason prefix for an attempt that may or may not have been sent.
OUTCOME_UNKNOWN = "outcome_unknown"


class TransitionError(ValueError):
    """The requested state change is not allowed."""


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


def select_next_claimable(conn, *, now=None):
    """Return the next claimable row or None. One bad row never hides the rest."""
    return conn.execute(
        "SELECT * FROM applications WHERE state = 'queued' "
        "AND (retry_after IS NULL OR retry_after <= ?) "
        "ORDER BY priority DESC, enqueued_at ASC, pr_number ASC, id ASC LIMIT 1",
        (db.timestamp(now),)).fetchone()


def park_blocked(conn, app_id, *, actor, reason, retry_after=None, evidence=None, now=None):
    """Move a row that cannot be processed out of the queue, so the lane continues."""
    return transition(conn, app_id, S.BLOCKED, actor=actor, reason=reason,
                      retry_after=retry_after, evidence=evidence, now=now)
