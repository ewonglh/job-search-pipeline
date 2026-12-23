#!/usr/bin/env python3
"""Shared drift predicate for review candidates and automerge readiness.

Single source of truth for the question "does this approval still cover the
current profile, job description and master resume provenance?".
``automerge.py`` and any re-tailor candidate selector import this module so
the lanes cannot silently use different readiness predicates.
"""
from __future__ import annotations

PROFILE_DRIFT = "profile_drift"
JD_CHANGED = "jd_changed"
POSTING_EVIDENCE = "posting_evidence_revalidation"
MASTER_PROVENANCE_STALE = "master_provenance_stale"
PROFILE_UNAVAILABLE = "profile_unavailable"
JD_UNAVAILABLE = "jd_unavailable"

MESSAGE_PROFILE_DRIFT = "current profile differs from the reviewed profile"
MESSAGE_WORK_PROFILE_DRIFT = "review is for a different profile"
MESSAGE_JD_CHANGED = "review is for a different job description"
MESSAGE_CURRENT_JD_CHANGED = "current job description differs from the reviewed evidence"
MESSAGE_POSTING_EVIDENCE = "review requisition evidence requires revalidation"
MESSAGE_MASTER_PROVENANCE_STALE = "master resume provenance is stale or mismatched"
MESSAGE_PROFILE_UNAVAILABLE = "current profile is unavailable"
MESSAGE_JD_UNAVAILABLE = "current job description is unavailable"


def _contract():
    # The sibling review_contract supplies canonical_sha256/posting_evidence in
    # both the live checkout and each release snapshot.
    import review_contract
    return review_contract


def canonical_sha256(value):
    return _contract().canonical_sha256(value)


def posting_evidence(posting, jd_text):
    return _contract().posting_evidence(posting, jd_text)


def reviewed_hashes(entry):
    """Extract the reviewed profile/JD hashes from provenance or audit."""
    prov = (entry.get("provenance")
            if isinstance(entry, dict) and isinstance(entry.get("provenance"), dict)
            else {})
    audit = (entry.get("audit")
             if isinstance(entry, dict) and isinstance(entry.get("audit"), dict)
             else {})

    def pick(key):
        value = prov.get(key)
        if not isinstance(value, str) or not value:
            value = audit.get(key)
        return value if isinstance(value, str) and value else None

    return {
        "profile_sha256": pick("profile_sha256"),
        "current_jd_sha256": pick("current_jd_sha256"),
        "posting_evidence_version": prov.get("posting_evidence_version"),
        "posting_identity": prov.get("posting_identity"),
        "has_provenance": bool(prov),
    }


def master_provenance(entry):
    """Extract the reviewed master resume blob and source commit."""
    prov = (entry.get("provenance")
            if isinstance(entry, dict) and isinstance(entry.get("provenance"), dict)
            else {})

    def pick(key):
        value = prov.get(key)
        return value if isinstance(value, str) and value.strip() else None

    return {
        "master_resume_blob": pick("master_resume_blob"),
        "master_commit": pick("master_commit"),
        "has_provenance": bool(prov),
    }


def master_provenance_drift(entry, current_master_blob, source_master_blob=None):
    """Return (reason, message) when master resume provenance is stale.

    Missing provenance metadata is skipped here, matching the other drift
    predicates; review_contract approval validation rejects incomplete
    provenance before automerge consults this check.
    """
    if not isinstance(current_master_blob, str) or not current_master_blob.strip():
        return None
    reviewed = master_provenance(entry)["master_resume_blob"]
    if not reviewed:
        return None
    if reviewed != current_master_blob:
        return MASTER_PROVENANCE_STALE, MESSAGE_MASTER_PROVENANCE_STALE
    if (isinstance(source_master_blob, str) and source_master_blob.strip()
            and source_master_blob != current_master_blob):
        return MASTER_PROVENANCE_STALE, MESSAGE_MASTER_PROVENANCE_STALE
    return None


def work_item_drift(entry, work_item):
    """Return (reason, message) when the work item no longer matches the review."""
    if not isinstance(work_item, dict):
        return None
    hashes = reviewed_hashes(entry)
    prov = (entry.get("provenance")
            if isinstance(entry, dict) and isinstance(entry.get("provenance"), dict)
            else {})
    jd_text = work_item.get("jd_text")
    if isinstance(jd_text, str) and jd_text.strip():
        try:
            observed = posting_evidence(work_item, jd_text)
        except ValueError:
            observed = None
        if observed is not None and prov:
            for key in ("posting_evidence_version", "posting_identity"):
                if prov.get(key) != observed[key]:
                    return POSTING_EVIDENCE, MESSAGE_POSTING_EVIDENCE
            if (hashes["current_jd_sha256"]
                    and hashes["current_jd_sha256"] != observed["current_jd_sha256"]):
                return JD_CHANGED, MESSAGE_JD_CHANGED
    profile = work_item.get("profile")
    if isinstance(profile, dict) and hashes["profile_sha256"]:
        if hashes["profile_sha256"] != canonical_sha256(profile):
            return PROFILE_DRIFT, MESSAGE_WORK_PROFILE_DRIFT
    return None


def profile_drift(entry, current_profile):
    if not isinstance(current_profile, dict):
        return None
    hashes = reviewed_hashes(entry)
    if not hashes["profile_sha256"]:
        return None
    if hashes["profile_sha256"] != canonical_sha256(current_profile):
        return PROFILE_DRIFT, MESSAGE_PROFILE_DRIFT
    return None


def current_jd_drift(entry, posting, current_jd_text):
    if not isinstance(current_jd_text, str) or not current_jd_text.strip():
        return None
    hashes = reviewed_hashes(entry)
    if not hashes["current_jd_sha256"]:
        return None
    try:
        observed = posting_evidence(posting, current_jd_text)
    except ValueError:
        return None
    if hashes["current_jd_sha256"] != observed["current_jd_sha256"]:
        return JD_CHANGED, MESSAGE_CURRENT_JD_CHANGED
    return None


def review_drift(entry, *, work_item=None, current_profile=None, current_jd_text=None,
                 current_master_blob=None, source_master_blob=None):
    """Return (reason, message) for the first drift found, or None.

    Order matches automerge.preflight_candidate: work item posting evidence and
    JD, work item profile, master resume provenance, current main profile, then
    the live current JD.
    """
    for result in (work_item_drift(entry, work_item),
                   master_provenance_drift(entry, current_master_blob, source_master_blob),
                   profile_drift(entry, current_profile)):
        if result:
            return result
    if current_jd_text is not None and isinstance(work_item, dict):
        return current_jd_drift(entry, work_item, current_jd_text)
    return None


def preflight_work_item_drift(entry, work_item):
    """Automerge work-item profile/JD gate, fail-closed on missing evidence."""
    if (not isinstance(work_item, dict)
            or not isinstance(work_item.get("jd_text"), str)
            or not work_item["jd_text"].strip()):
        return False, MESSAGE_JD_UNAVAILABLE
    hashes = reviewed_hashes(entry)
    prov = (entry.get("provenance")
            if isinstance(entry, dict) and isinstance(entry.get("provenance"), dict)
            else {})
    observed = posting_evidence(work_item, work_item["jd_text"])
    if prov:
        for key in ("posting_evidence_version", "posting_identity"):
            if prov.get(key) != observed[key]:
                return False, MESSAGE_POSTING_EVIDENCE
    if not isinstance(work_item.get("profile"), dict):
        return False, MESSAGE_PROFILE_UNAVAILABLE
    if (hashes["current_jd_sha256"]
            and hashes["current_jd_sha256"] != observed["current_jd_sha256"]):
        return False, MESSAGE_JD_CHANGED
    if (hashes["profile_sha256"]
            and hashes["profile_sha256"] != canonical_sha256(work_item["profile"])):
        return False, MESSAGE_WORK_PROFILE_DRIFT
    return True, "clear"


def preflight_master_provenance_drift(entry, current_master_blob, source_master_blob=None):
    result = master_provenance_drift(entry, current_master_blob, source_master_blob)
    if result:
        return False, result[1]
    return True, "clear"


def preflight_profile_drift(entry, current_profile):
    result = profile_drift(entry, current_profile)
    if result:
        return False, result[1]
    return True, "clear"


def preflight_current_jd_drift(entry, posting, current_jd_text):
    result = current_jd_drift(entry, posting, current_jd_text)
    if result:
        return False, result[1]
    return True, "clear"
