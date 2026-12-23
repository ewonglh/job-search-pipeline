#!/usr/bin/env python3
"""Offline tests for the shared review drift predicate (review_readiness.py)."""
import review_contract
import review_readiness as rr

PROFILE = {"name": "Synthetic Student", "graduation": "2028-05"}
POSTING = {"company": "Synthetic Co", "role": "Software Intern",
           "link": "https://example.com/jobs/synthetic-intern"}
JD = "Build tools for the synthetic platform team. Python preferred."
MASTER_BLOB = "6" * 40
MASTER_COMMIT = "7" * 40


def review_for(profile=PROFILE, posting=POSTING, jd=JD, master_blob=MASTER_BLOB,
               master_commit=MASTER_COMMIT):
    observed = review_contract.posting_evidence(posting, jd)
    provenance = dict(observed,
                      profile_sha256=review_contract.canonical_sha256(profile),
                      master_resume_blob=master_blob,
                      master_commit=master_commit)
    return {"provenance": provenance,
            "audit": {"profile_sha256": provenance["profile_sha256"],
                      "current_jd_sha256": provenance["current_jd_sha256"]}}


def work_item(profile=PROFILE, jd=JD):
    return dict(POSTING, jd_text=jd, profile=profile)


review = review_for()

# Matching evidence is clear on every predicate.
assert rr.review_drift(review, work_item=work_item(), current_profile=PROFILE,
                       current_jd_text=JD, current_master_blob=MASTER_BLOB) is None
assert rr.preflight_work_item_drift(review, work_item()) == (True, "clear")
assert rr.preflight_master_provenance_drift(review, MASTER_BLOB) == (True, "clear")
assert rr.preflight_profile_drift(review, PROFILE) == (True, "clear")
assert rr.preflight_current_jd_drift(review, POSTING, JD) == (True, "clear")

# A changed master resume blob makes the approval's provenance stale.
STALE_BLOB = "8" * 40
assert rr.master_provenance_drift(review, STALE_BLOB) == (
    rr.MASTER_PROVENANCE_STALE, rr.MESSAGE_MASTER_PROVENANCE_STALE)
assert rr.preflight_master_provenance_drift(review, STALE_BLOB) == (
    False, rr.MESSAGE_MASTER_PROVENANCE_STALE)
assert rr.review_drift(review, work_item=work_item(), current_profile=PROFILE,
                       current_master_blob=STALE_BLOB) == (
    rr.MASTER_PROVENANCE_STALE, rr.MESSAGE_MASTER_PROVENANCE_STALE)

# A source commit whose master blob differs from current main is also stale.
assert rr.master_provenance_drift(review, MASTER_BLOB,
                                  source_master_blob="9" * 40) == (
    rr.MASTER_PROVENANCE_STALE, rr.MESSAGE_MASTER_PROVENANCE_STALE)
assert rr.preflight_master_provenance_drift(review, MASTER_BLOB,
                                            source_master_blob="9" * 40) == (
    False, rr.MESSAGE_MASTER_PROVENANCE_STALE)

# Missing provenance or master blob metadata is skipped, not a false positive.
legacy = {"audit": review["audit"]}
assert rr.master_provenance_drift(legacy, STALE_BLOB) is None
assert rr.preflight_master_provenance_drift(legacy, STALE_BLOB) == (True, "clear")
old_provenance = {
    "provenance": {"profile_sha256": review["provenance"]["profile_sha256"]}}
assert rr.master_provenance_drift(old_provenance, STALE_BLOB) is None
assert rr.preflight_master_provenance_drift(old_provenance, STALE_BLOB) == (True, "clear")
assert rr.master_provenance_drift(review, None) is None

# Profile drift on main is reported as profile drift.
changed_profile = dict(PROFILE, graduation="2029-05")
assert rr.review_drift(review, current_profile=changed_profile) == (
    rr.PROFILE_DRIFT, rr.MESSAGE_PROFILE_DRIFT)
assert rr.preflight_profile_drift(review, changed_profile) == (
    False, rr.MESSAGE_PROFILE_DRIFT)

# Profile drift in the work item.
assert rr.review_drift(review, work_item=work_item(profile=changed_profile)) == (
    rr.PROFILE_DRIFT, rr.MESSAGE_WORK_PROFILE_DRIFT)
assert rr.preflight_work_item_drift(review, work_item(profile=changed_profile)) == (
    False, rr.MESSAGE_WORK_PROFILE_DRIFT)

# Job description drift in the work item and in the live posting.
new_jd = JD + " Now requires Rust."
assert rr.review_drift(review, work_item=work_item(jd=new_jd)) == (
    rr.JD_CHANGED, rr.MESSAGE_JD_CHANGED)
assert rr.preflight_work_item_drift(review, work_item(jd=new_jd)) == (
    False, rr.MESSAGE_JD_CHANGED)
assert rr.review_drift(review, work_item=work_item(), current_jd_text=new_jd) == (
    rr.JD_CHANGED, rr.MESSAGE_CURRENT_JD_CHANGED)
assert rr.preflight_current_jd_drift(review, POSTING, new_jd) == (
    False, rr.MESSAGE_CURRENT_JD_CHANGED)

# A different requisition identity needs revalidation.
moved = dict(POSTING, link="https://example.com/jobs/another-intern")
assert rr.preflight_work_item_drift(review, dict(work_item(), **moved)) == (
    False, rr.MESSAGE_POSTING_EVIDENCE)

# The automerge gate fails closed on missing evidence.
assert rr.preflight_work_item_drift(review, None) == (False, rr.MESSAGE_JD_UNAVAILABLE)
assert rr.preflight_work_item_drift(review, dict(work_item(), jd_text=" ")) == (
    False, rr.MESSAGE_JD_UNAVAILABLE)
no_profile = work_item()
del no_profile["profile"]
assert rr.preflight_work_item_drift(review, no_profile) == (
    False, rr.MESSAGE_PROFILE_UNAVAILABLE)

# Hashes fall back to the audit block for legacy reviews without provenance.
legacy = {"audit": review["audit"]}
assert rr.reviewed_hashes(legacy)["profile_sha256"] == review["audit"]["profile_sha256"]
assert rr.review_drift(legacy, current_profile=changed_profile) == (
    rr.PROFILE_DRIFT, rr.MESSAGE_PROFILE_DRIFT)

print("test_review_readiness: all assertions passed")
