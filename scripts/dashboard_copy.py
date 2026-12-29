"""Plain-language copy, funnel stages and reason mapping for the dashboard.

The mapper never changes stored data. It turns internal codes, review verdicts
and queue reasons into a short headline, a one-sentence explanation and a
suggested next action. Unknown input keeps the reporter's wording instead of
inventing a cause.
"""
from __future__ import annotations

import re

# Canonical funnel stages in display order. Offer is its own stage, separate
# from Interview and Applied.
FUNNEL_STAGES = (
    ("found", "Found"),
    ("tailored", "Tailored"),
    ("applying", "Applying"),
    ("applied", "Applied"),
    ("interview", "Interview"),
    ("offer", "Offer"),
    ("rejected", "Rejected"),
    ("dropped", "Dropped"),
)
FUNNEL_STAGE_ORDER = tuple(key for key, _label in FUNNEL_STAGES)
FUNNEL_STAGE_LABELS = dict(FUNNEL_STAGES)
FUNNEL_STAGE_ICONS = {
    "found": "search",
    "tailored": "wand-sparkles",
    "applying": "send",
    "applied": "circle-check",
    "interview": "users",
    "offer": "handshake",
    "rejected": "circle-x",
    "dropped": "skip-forward",
}


def _normalise(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\s_-]+", " ", value.strip()).casefold()


def _code_key(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9]+", "_", value.strip().casefold()).strip("_")


_STAGE_CODES = {}
for _key, _labels in (
    ("found", (
        "found", "to apply", "todo", "not applied", "discovered", "ranked",
        "selected", "new", "posting found", "posting discovered",
    )),
    ("tailored", (
        "tailored", "tailor", "ready", "tailoring", "in review", "approved",
        "review", "resume ready", "packet ready",
    )),
    ("applying", (
        "applying", "queued", "in progress", "claimed", "retry later",
        "retry_later", "submitting", "queue",
    )),
    ("applied", (
        "applied", "submitted", "outcome unknown", "outcome unverified",
        "outcome_unverified", "sent", "outcome_unknown",
    )),
    ("interview", (
        "interview", "interviewing", "interviewed", "callback", "recruiter",
        "info requested", "rfi", "screening", "screen", "oa", "assessment",
        "online assessment", "online_assessment", "hackerrank", "codility",
        "test", "challenge",
    )),
    ("offer", ("offer", "offered", "accepted", "signed", "offer accepted")),
    ("rejected", ("rejected", "rejection", "withdrawn", "declined")),
    ("dropped", ("skipped", "dropped", "skip", "closed", "retired")),
):
    for _label in _labels:
        _STAGE_CODES[_normalise(_label)] = _key

_STOP_STAGES = {
    # A stop keeps the application's last pre-stop stage when one is known.
    "blocked": "tailored",
    "failed": "tailored",
}


def funnel_stage(code, fallback=None):
    """Return the canonical funnel stage key for one status/state code."""
    normalised = _normalise(code)
    if not normalised:
        return "found"
    if normalised in ("blocked", "failed"):
        return fallback if fallback in FUNNEL_STAGE_LABELS else _STOP_STAGES[normalised]
    return _STAGE_CODES.get(normalised, "found")


def funnel_stage_for_application(status, attempts=(), applied_date=None):
    """Return the funnel stage key for one application row and its attempts.

    Blocked and failed attempts stay in the application's last known stage:
    they never invent a new column. Outcome-unknown attempts remain Applied,
    because a submission may have gone through.
    """
    normalised = _normalise(status)
    if normalised in ("blocked", "failed"):
        for attempt in attempts or ():
            if not isinstance(attempt, dict):
                continue
            attempt_status = _normalise(attempt.get("status"))
            attempt_state = _normalise(attempt.get("attempt_state"))
            if attempt_status == "outcome unknown" or attempt_state == "outcome unknown":
                return "applied"
        for attempt in attempts or ():
            if not isinstance(attempt, dict):
                continue
            if _normalise(attempt.get("status")) in (
                    "in progress", "queued", "retry later"):
                return "applying"
        if applied_date:
            return "applied"
        return "tailored"
    if normalised in ("outcome unknown", "outcome unverified"):
        return "applied"
    if normalised in _STAGE_CODES:
        return _STAGE_CODES[normalised]
    return "found"


def stage_label(key):
    return FUNNEL_STAGE_LABELS.get(key, FUNNEL_STAGE_LABELS["found"])


def stage_icon(key):
    """Return the icon name paired with one funnel stage label."""
    return FUNNEL_STAGE_ICONS.get(key, "circle-dashed")


_COMPANY_HOLD_COPY = (
    "Company is on hold",
    "You put this company on hold, so new applications will not be sent.",
    "Lift the hold when you want applications to continue.",
)


_REASON_COPY = {
    "profile_drift": (
        "Your profile changed after this resume was checked",
        "The approval covered an earlier profile, so it no longer matches.",
        "Approve the current version again.",
    ),
    "source_unavailable": (
        "Could not reach the job board",
        "The job board did not respond during the last check.",
        "Run discovery again or check Setup & Health.",
    ),
    "challenge_page": (
        "The job board asked for a person to verify the page",
        "An automated check stopped at a verification page.",
        "Open the job board, finish the check, then run again.",
    ),
    "posting_too_old": (
        "This job is older than the age limit",
        "It was found too long ago, so the pipeline will not apply.",
        "Drop it, or raise the age limit in Settings.",
    ),
    "review_not_approve": (
        "This resume has not been approved yet",
        "The review is not an approve verdict yet.",
        "Open the review.",
    ),
    "review_missing": (
        "Nobody has reviewed this resume yet",
        "There is no recorded review decision for this resume.",
        "Wait for a review or open the pull request.",
    ),
    "outcome_unknown": (
        "A submission may have gone through, but there is no confirmation",
        "An automated attempt started and no clear outcome was recorded.",
        "Check the employer site or email, then mark it sent or not sent.",
    ),
    "stale_in_progress": (
        "A submission attempt stalled",
        "The attempt started more than four hours ago and never finished.",
        "Check whether it went through before trying again.",
    ),
    "blocked": (
        "The application stopped at something only you can answer",
        "A form question or portal check needs the owner.",
        "Open the posting to answer it, retry, or drop it.",
    ),
    "failed": (
        "The application attempt failed",
        "The last submission attempt did not finish.",
        "Read the note, then retry or drop it.",
    ),
    "retired": (
        "Retired",
        "This queue item was retired and needs no further action.",
        "No action is needed.",
    ),
    "retry_later": (
        "This one could not be claimed yet",
        "Eligibility, age, or a closed posting held it back.",
        "It will retry automatically; drop it if it is no longer relevant.",
    ),
    "policy_hold": _COMPANY_HOLD_COPY,
    "policy_ban": (
        "This company is marked do not apply",
        "You put a permanent block on this company.",
        "Remove the block only if you want to apply there again.",
    ),
    "skip_list": (
        "You skipped this posting earlier",
        "It is on your durable skip list, so it will not be proposed again.",
        "No action is needed.",
    ),
    "application_cap": (
        "An application cap is active for this company",
        "The company's application window has a limit in place.",
        "Wait for the cap window to reset or review the company hold.",
    ),
    "posting_closed": (
        "The posting is no longer accepting applications",
        "The job board marked this posting as closed.",
        "Drop it.",
    ),
    "tracker_sync": (
        "The application was sent, but the tracker entry did not update",
        "The submission was recorded, but the tracker sync stopped.",
        "Retry the tracker sync or check Diagnostics.",
    ),
    "already_stored": (
        "This application is already stored",
        "The same posting was already recorded or queued.",
        "Open the existing application.",
    ),
    "already_submitted": (
        "This application was already submitted",
        "The pipeline already has a submitted record for this posting.",
        "Open the existing application.",
    ),
    "already_queued": (
        "This application is already in the queue",
        "The pipeline already queued this posting.",
        "Open the existing application.",
    ),
    "already_active": (
        "This application is already in progress",
        "The pipeline already has an active record for this posting.",
        "Open the existing application.",
    ),
    "source_missing": (
        "Some data could not be read during the last refresh",
        "A source file was missing when the snapshot was collected.",
        "Check Setup & Health or Diagnostics.",
    ),
    "source_unreadable": (
        "Some data could not be read during the last refresh",
        "A source file could not be read when the snapshot was collected.",
        "Check Setup & Health or Diagnostics.",
    ),
    "source_invalid": (
        "Some data could not be read during the last refresh",
        "A source file did not have the expected format.",
        "Check Setup & Health or Diagnostics.",
    ),
    "partial_coverage": (
        "Some data could not be read during the last refresh",
        "Only part of a source was available, so records may be missing.",
        "Check Setup & Health or Diagnostics.",
    ),
    "records_quarantined": (
        "Only part of this data was collected; some records may be missing",
        "Some source records failed validation and were set aside.",
        "Check Diagnostics for the source details.",
    ),
    "legacy_coverage_missing": (
        "Only part of this data was collected; some records may be missing",
        "Older records did not include coverage information.",
        "Check Diagnostics for the source details.",
    ),
    "source_declared_incomplete": (
        "Only part of this data was collected; some records may be missing",
        "The collector reported an incomplete run.",
        "Check Diagnostics for the source details.",
    ),
    "unavailable": (
        "This check has not run successfully yet",
        "No successful collection is on record for this source.",
        "Check Setup & Health.",
    ),
    "stale": (
        "The last scheduled run did not finish; showing the last good data",
        "This source is out of date until the next successful run.",
        "Run it again or check Diagnostics.",
    ),
    "ready_to_approve": (
        "This resume is ready for your approval",
        "The review is cleared and waiting for you to approve or merge.",
        "Open the review pull request to approve it.",
    ),
    "jd_changed": (
        "The job description changed after this resume was checked",
        "The approval no longer covers the current job description.",
        "Review the updated job description and approve again.",
    ),
    "posting_evidence_revalidation": (
        "The posting details need checking again",
        "The recorded posting evidence no longer matches the review.",
        "Open the review to check the current posting.",
    ),
    "master_provenance_stale": (
        "Your master resume changed after this resume was checked",
        "The approval covered an earlier master resume.",
        "Approve the current version again.",
    ),
    "profile_unavailable": (
        "The profile could not be read for this review",
        "The review needs a current profile before it can be checked.",
        "Check Setup & Health for the profile file.",
    ),
    "jd_unavailable": (
        "The job description could not be read for this review",
        "The review needs the job description text before it can be checked.",
        "Open the posting or work item to restore the job description.",
    ),
    "sign_in": (
        "The application stopped at a sign-in step",
        "The portal needs you to sign in or create an account.",
        "Sign in yourself once, then retry or drop the application.",
    ),
    "upload": (
        "The application stopped at a file upload step",
        "The portal did not accept the file automatically.",
        "Upload the file yourself, then retry or drop the application.",
    ),
    "owner_answer": (
        "The application stopped at a question only you can answer",
        "The form needs a factual answer or free-text response from you.",
        "Open the posting to answer it, retry, or drop it.",
    ),
    "owner_words": (
        "The application needs your own words",
        "The form asks for an essay, cover letter or personal statement.",
        "Open the posting to write it, retry, or drop it.",
    ),
}

_ALIASES = {
    "approval_is_stale_profile_changed": "profile_drift",
    "current_profile_differs_from_the_reviewed_profile": "profile_drift",
    "review_is_for_a_different_profile": "profile_drift",
    "profile_hash_mismatch": "profile_drift",
    "review_is_not_an_approve_verdict": "review_not_approve",
    "review_is_missing": "review_missing",
    "no_review": "review_missing",
    "outcome_unverified": "outcome_unknown",
    "submission_ambiguous": "outcome_unknown",
    "stale_claim": "stale_in_progress",
    "posting_is_on_the_owners_skip_list": "skip_list",
    "skip_list_entry": "skip_list",
    "current_posting_is_explicitly_closed": "posting_closed",
    "posting_explicitly_closed": "posting_closed",
    "an_owner_application_cap_is_active_for_this_posting": "application_cap",
    "owner_application_cap": "application_cap",
    "policy_hold_until": "policy_hold",
    "policy_ban": "policy_ban",
    "already_stored_or_queued": "already_stored",
    "already_in_progress": "already_active",
    "tracker_sync_error": "tracker_sync",
    "tracker_sync_pending": "tracker_sync",
    "source_unreadable_or_missing": "source_missing",
    "captcha": "challenge_page",
    "login_required": "sign_in",
    "account_creation": "sign_in",
    "file_upload": "upload",
    "form_question": "owner_answer",
    "free_text": "owner_answer",
    "essay": "owner_words",
    "cover_letter": "owner_words",
}

_VERDICT_COPY = {
    "escalated": (
        "A reviewer flagged a question that needs your decision",
        "The review is not an approve verdict because it was escalated for you.",
        "Open the review or drop the application.",
    ),
    "retailored": (
        "The resume was reworked and needs another check",
        "The review is not an approve verdict because the resume was changed.",
        "Open the pull request or application to check the new version.",
    ),
    "hold": (
        "Review was paused for your decision",
        "The review is on hold until you decide what to do.",
        "Open the review or drop the application.",
    ),
    "closed": (
        "This posting is closed",
        "The review is closed because the posting is no longer open.",
        "Drop the application.",
    ),
    "approve": (
        "This resume is ready for your approval",
        "The reviewer approved this resume.",
        "Open the review pull request to merge it.",
    ),
}

_POSTING_AGE_RE = re.compile(
    r"posting discovered\s+(\d{4}-\d{2}-\d{2})\s+is older than\s+(\d+)\s+days?",
    re.IGNORECASE)
_HOLD_RE = re.compile(
    r"policy hold until\s+(\d{4}-\d{2}-\d{2})(?:\s*:\s*(.*))?$", re.IGNORECASE)
_BAN_RE = re.compile(r"policy ban(?:\s*:\s*(.*))?$", re.IGNORECASE)
_SKIP_RE = re.compile(r"on the owner'?s skip list", re.IGNORECASE)
_REVIEW_MISSING_RE = re.compile(r"\breview\s+(?:is\s+)?missing\b", re.IGNORECASE)
_STALE_SOURCE_RE = re.compile(
    r"\b(?:source|snapshot|queue|tracker|evidence|data)\b.{0,24}\bstale\b"
    r"|\bstale\b.{0,24}\b(?:source|snapshot|queue|tracker|evidence|data)\b",
    re.IGNORECASE)
_UNAVAILABLE_SOURCE_RE = re.compile(
    r"^(?:unavailable|source unavailable)$"
    r"|\b(?:source|snapshot|check|queue|data|service)\b.{0,24}\bunavailable\b"
    r"|\bunavailable\b.{0,24}\b(?:source|snapshot|check|queue|data|service)\b",
    re.IGNORECASE)


def _shorten(text, limit):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    return text[:limit - 1].rstrip() + "\u2026"


def _first_sentence(text):
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    match = re.match(r"(.+?[.!?])(?:\s|$)", text)
    return match.group(1) if match else text


def _copy(code, headline, explanation, next_action):
    return {
        "reason_code": code,
        "headline": headline,
        "explanation": explanation,
        "next_action": next_action,
        "known": True,
    }


def _derive_code(raw_code, raw_detail, verdict):
    key = _code_key(raw_code)
    if key in _REASON_COPY:
        return key
    if key in _ALIASES:
        return _ALIASES[key]
    if verdict:
        verdict_key = _code_key(verdict)
        if verdict_key in ("escalated", "retailored", "hold", "closed"):
            return "review_not_approve"
    detail = raw_detail or ""
    if _POSTING_AGE_RE.search(detail):
        return "posting_too_old"
    if _HOLD_RE.search(detail):
        return "policy_hold"
    if _BAN_RE.search(detail):
        return "policy_ban"
    lowered = detail.casefold()
    if "review is not an approve verdict" in lowered:
        return "review_not_approve"
    if _REVIEW_MISSING_RE.search(detail):
        return "review_missing"
    if "approval is stale" in lowered or "profile differs from the reviewed" in lowered:
        return "profile_drift"
    if "review is for a different profile" in lowered:
        return "profile_drift"
    if "review is for a different job description" in lowered or \
            "current job description differs" in lowered:
        return "jd_changed"
    if "review requisition evidence requires revalidation" in lowered:
        return "posting_evidence_revalidation"
    if "master resume provenance is stale" in lowered:
        return "master_provenance_stale"
    if "current profile is unavailable" in lowered:
        return "profile_unavailable"
    if "current job description is unavailable" in lowered:
        return "jd_unavailable"
    if "already stored" in lowered:
        return "already_stored"
    if "already submitted" in lowered:
        return "already_submitted"
    if "already queued" in lowered:
        return "already_queued"
    if "already active" in lowered or "already in progress" in lowered:
        return "already_active"
    if _SKIP_RE.search(detail):
        return "skip_list"
    if "owner application cap" in lowered:
        return "application_cap"
    if "explicitly closed" in lowered or "no longer accepting" in lowered:
        return "posting_closed"
    if "tracker sync" in lowered or "tracker entry did not update" in lowered:
        return "tracker_sync"
    if "outcome unknown" in lowered or "outcome unverified" in lowered or \
            "submission ambiguous" in lowered:
        return "outcome_unknown"
    if "stalled" in lowered or "stale claim" in lowered or \
            "attempt stalled" in lowered:
        return "stale_in_progress"
    if "challenge" in lowered or "captcha" in lowered or \
            "verify you are human" in lowered or "verification page" in lowered:
        return "challenge_page"
    if "could not reach" in lowered or "job board did not respond" in lowered or \
            "source_unavailable" in lowered:
        return "source_unavailable"
    if "sign in" in lowered or "sign-in" in lowered or "login required" in lowered or \
            "passcode" in lowered or " one-time " in lowered or "otp" in lowered:
        return "sign_in"
    if "upload" in lowered or "dropzone" in lowered or "file never registers" in lowered:
        return "upload"
    if "free-text" in lowered or "factual claim" in lowered or \
            "owner answer" in lowered or "form question" in lowered:
        return "owner_answer"
    if "essay" in lowered or "cover letter" in lowered or \
            "personal statement" in lowered:
        return "owner_words"
    if "partial" in lowered and "coverage" in lowered:
        return "partial_coverage"
    if "quarantin" in lowered:
        return "records_quarantined"
    if "legacy coverage" in lowered:
        return "legacy_coverage_missing"
    if "source declared incomplete" in lowered or "declared incomplete" in lowered:
        return "source_declared_incomplete"
    if "source_missing" in lowered or "missing source" in lowered:
        return "source_missing"
    if "source_unreadable" in lowered:
        return "source_unreadable"
    if "source_invalid" in lowered:
        return "source_invalid"
    if "retry_later" in lowered or "retry later" in lowered:
        return "retry_later"
    if re.match(r"^blocked\b", lowered):
        return "blocked"
    if (re.match(r"^(?:failed|failure)\b", lowered)
            or re.search(r"\b(?:attempt|submission|application)\b.{0,24}"
                         r"\b(?:failed|failure)\b", lowered)):
        return "failed"
    if _UNAVAILABLE_SOURCE_RE.search(detail):
        return "unavailable"
    if _STALE_SOURCE_RE.search(detail):
        return "stale"
    return ""


def describe_reason(code=None, detail=None, verdict=None):
    """Map one internal code or stored reason to plain-English copy.

    Returns ``reason_code``, ``headline``, ``explanation``, ``next_action`` and
    ``known``. Unknown input keeps the stored wording in the headline/explanation
    and never claims a cause.
    """
    raw_detail = " ".join(str(detail or "").split())
    verdict_key = _code_key(verdict) if verdict else ""
    canonical = _derive_code(code, raw_detail, verdict)
    if canonical == "review_not_approve" and verdict_key in _VERDICT_COPY:
        headline, explanation, next_action = _VERDICT_COPY[verdict_key]
    elif canonical == "policy_hold":
        next_action = _COMPANY_HOLD_COPY[2]
        hold_match = _HOLD_RE.search(raw_detail)
        if hold_match:
            until, why = hold_match.group(1), (hold_match.group(2) or "").strip()
            headline = "Company is on hold until {}".format(until)
            explanation = _COMPANY_HOLD_COPY[1] if not why else (
                "You put this company on hold until {}: {}.".format(until, why))
        else:
            headline, explanation, _unused = _REASON_COPY["policy_hold"]
    elif canonical == "policy_ban":
        ban_match = _BAN_RE.search(raw_detail)
        why = (ban_match.group(1) or "").strip() if ban_match else ""
        headline = _REASON_COPY["policy_ban"][0]
        explanation = (_REASON_COPY["policy_ban"][1] if not why else
                       "You marked this company as do not apply: {}.".format(why))
        next_action = _REASON_COPY["policy_ban"][2]
    elif canonical == "posting_too_old":
        age_match = _POSTING_AGE_RE.search(raw_detail)
        if age_match:
            found, days = age_match.group(1), age_match.group(2)
            headline = "This job is older than the {}-day limit".format(days)
            explanation = (
                "It was found on {}, which is older than the {}-day limit, so the "
                "pipeline will not apply.".format(found, days))
            next_action = "Drop it, or raise the age limit in Settings."
        else:
            headline, explanation, next_action = _REASON_COPY["posting_too_old"]
    elif canonical == "blocked":
        headline, explanation, next_action = _REASON_COPY["blocked"]
        if raw_detail:
            explanation = _shorten(raw_detail, 320)
    elif canonical in _REASON_COPY:
        headline, explanation, next_action = _REASON_COPY[canonical]
    else:
        first = _first_sentence(raw_detail)
        if first:
            headline = _shorten(first, 160)
            rest = raw_detail[len(first):].strip()
            explanation = _shorten(rest, 320) if rest else _shorten(raw_detail, 320)
        else:
            headline = "Something needs attention"
            explanation = "The pipeline recorded a reason that has no specific explanation yet."
        return {
            "reason_code": _shorten(code, 80) if isinstance(code, str) and code.strip()
            else ("unclassified" if not raw_detail else "note"),
            "headline": headline,
            "explanation": explanation,
            "next_action": "Open the application or check Diagnostics for details.",
            "known": False,
        }
    return _copy(canonical, headline, explanation, next_action)


# Retired is terminal: plain-language copy keyed by the stored retired_reason.
RETIRED_REASON_COPY = {
    "posting_closed": (
        "Closed by employer",
        "The employer closed this posting, so there is nothing left to apply to.",
        "No action is needed.",
    ),
    "stale_age": (
        "Too old to apply",
        "The posting is older than the age limit, so the pipeline will not apply.",
        "No action is needed.",
    ),
    "duplicate": (
        "Duplicate posting",
        "Another queue row already covers this same posting.",
        "Open the other application for this posting.",
    ),
    "policy_hold": (
        "Held by policy",
        "An employer hold or block covers this posting, so it will not be submitted.",
        "Lift the hold if you want to apply there again.",
    ),
    "ineligible": (
        "Not eligible",
        "This posting does not match the eligibility rules, so it was set aside.",
        "No action is needed unless your profile changes.",
    ),
    "owner_dropped": (
        "You dropped this",
        "You decided not to apply to this posting.",
        "No action is needed.",
    ),
    "bot_gate": (
        "Stopped by a site check",
        "The application site stopped the automated attempt at a check it cannot pass.",
        "Apply by hand if the posting is still open.",
    ),
    "auth_required": (
        "Sign-in needed",
        "The application site needs you to sign in or create an account first.",
        "Apply by hand after signing in.",
    ),
}


def describe_retired(reason=None, detail=None):
    """Map a retired_reason code (and optional note) to plain-English copy.

    Returns the same shape as ``describe_reason``. An unknown or missing reason
    keeps the stored note without claiming a cause.
    """
    key = _code_key(reason)
    note = " ".join(str(detail or "").split())
    if key in RETIRED_REASON_COPY:
        headline, explanation, next_action = RETIRED_REASON_COPY[key]
        return _copy("retired_" + key, headline, explanation, next_action)
    explanation = _shorten(note, 320) if note else (
        "This queue item was retired and needs no further action.")
    return {
        "reason_code": key or "retired",
        "headline": "Retired",
        "explanation": explanation,
        "next_action": "No action is needed.",
        "known": False,
    }
