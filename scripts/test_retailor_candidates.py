import json
from pathlib import Path
import tempfile
import types
import unittest
from contextlib import nullcontext
from unittest import mock

import retailor_candidates as selector


def _atomic_json(path, value):
    Path(path).write_text(json.dumps(value), encoding="utf-8")


class ReviewCandidateSelectionTests(unittest.TestCase):
    def setUp(self):
        self.sha = "a" * 40
        self.master_blob = "b" * 40
        self.stale_blob = "c" * 40
        self.contract = types.SimpleNamespace(
            approval_valid=lambda entry, head: (
                entry.get("verdict") == "approve"
                and entry.get("review_head_sha") == head
                and entry.get("audit_valid") is True
            ),
            _locked=lambda path: nullcontext(),
            _atomic_json=_atomic_json,
        )
        self.patcher = mock.patch.object(selector, "_contract_module", return_value=self.contract)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_prioritizes_retailored_then_unreviewed_then_invalid_approval(self):
        reviewed = {
            "2": {"verdict": "approve", "review_head_sha": "old", "audit_valid": True},
            "3": {"verdict": "approve", "review_head_sha": self.sha, "audit_valid": False},
            "4": {"verdict": "retailored"},
            "5": {"verdict": "escalated"},
            "6": {"verdict": "closed"},
            "7": {"verdict": "revise", "review_head_sha": self.sha},
            "8": {"verdict": "reject", "review_head_sha": "old"},
            "9": {"verdict": "escalated", "review_head_sha": "old"},
        }
        prs = [{"number": n, "headRefOid": head, "headRefName": "app/example"}
               for n, head in [(7, self.sha), (6, "different"), (5, self.sha),
                               (8, "new"), (4, "new"), (3, self.sha),
                               (9, "new"), (2, "new"), (1, "new")]]
        got = selector.select_review_candidates(reviewed, prs)
        self.assertEqual([(r["pr"], r["category"]) for r in got], [
            (4, "retailored"), (1, "unreviewed"), (2, "stale-approved"),
            (3, "stale-approved"), (8, "changed-head"), (9, "changed-head")])

    def test_holds_unchanged_revise_escalated_and_reject_records(self):
        reviewed = {"1": {"verdict": "revise", "review_head_sha": self.sha},
                    "2": {"verdict": "escalated", "review_head_sha": self.sha},
                    "3": {"verdict": "reject"}}
        got = selector.select_review_candidates(reviewed, [
            {"number": 1, "headRefOid": self.sha},
            {"number": 2, "headRefOid": self.sha},
            {"number": 3, "headRefOid": self.sha},
        ])
        self.assertEqual(got, [])

    def test_penultimate_reason_is_not_eligibility_exclusion(self):
        self.assertEqual(selector.classify("Requires penultimate year."), "UNSURE")
        self.assertEqual(selector.classify("Requires final-year student."), "ELIGIBILITY")

    def test_same_head_approval_is_valid_only_through_contract(self):
        valid = {"verdict": "approve", "review_head_sha": self.sha, "audit_valid": True}
        invalid = {"verdict": "approve", "review_head_sha": self.sha, "audit_valid": False}
        got = selector.select_review_candidates({"1": valid, "2": invalid}, [
            {"number": 1, "headRefOid": self.sha},
            {"number": 2, "headRefOid": self.sha},
        ])
        self.assertEqual([(r["pr"], r["category"]) for r in got], [(2, "stale-approved")])

    def test_ghost_update_reloads_latest_state_and_preserves_concurrent_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            state_file = Path(temp) / "review_state.json"
            state_file.write_text(json.dumps({"reviewed": {
                "12": {"verdict": "revise", "top": "latest note"},
                "99": {"verdict": "approve", "audit": {"summary": "concurrent"}},
            }}), encoding="utf-8")
            with mock.patch.object(selector, "STATE", str(state_file)):
                changed = selector.apply_ghosts(
                    {"reviewed": {"12": {"verdict": "old snapshot"}}},
                    [{"pr": 12}],
                )
            got = json.loads(state_file.read_text(encoding="utf-8"))["reviewed"]
            self.assertEqual(changed, 1)
        self.assertEqual(got["12"]["verdict"], "closed")
        self.assertEqual(got["12"]["top"], "latest note")
        self.assertEqual(got["99"]["audit"]["summary"], "concurrent")

    def _approved_entry(self, profile, jd_text, link="https://example.invalid/job",
                        master_blob=None):
        evidence = selector.review_readiness.posting_evidence(
            {"link": link}, jd_text)
        return {
            "verdict": "approve",
            "review_head_sha": self.sha,
            "audit_valid": True,
            "provenance": {
                "profile_sha256": selector.review_readiness.canonical_sha256(profile),
                "master_resume_blob": (self.master_blob
                                       if master_blob is None else master_blob),
                **evidence,
            },
        }

    def test_open_approved_profile_drift_is_surfaced(self):
        link = "https://example.invalid/job"
        old_profile = {"name": "Old Candidate"}
        new_profile = {"name": "New Candidate"}
        jd_text = "Synthetic job description for a software internship."
        item = {"company": "Synthetic Co", "role": "Software Intern",
                "link": link, "jd_text": jd_text, "profile": old_profile}
        entry = self._approved_entry(old_profile, jd_text, link)
        got = selector.select_review_candidates(
            {"1": entry},
            [{"number": 1, "headRefOid": self.sha, "headRefName": "app/synthetic"}],
            work_items={"synthetic": item},
            current_profile=new_profile,
            current_master_blob=self.master_blob,
        )
        self.assertEqual([(r["pr"], r["category"], r["reason"]) for r in got],
                         [(1, "profile-drift", "profile_drift")])

    def test_open_approved_jd_change_is_surfaced(self):
        link = "https://example.invalid/job"
        profile = {"name": "Synthetic Candidate"}
        reviewed_jd = "Synthetic job description for a software internship."
        current_jd = "Revised synthetic job description with new requirements."
        item = {"company": "Synthetic Co", "role": "Software Intern",
                "link": link, "jd_text": current_jd, "profile": profile}
        entry = self._approved_entry(profile, reviewed_jd, link)
        got = selector.select_review_candidates(
            {"1": entry},
            [{"number": 1, "headRefOid": self.sha, "headRefName": "app/synthetic"}],
            work_items={"synthetic": item},
            current_profile=profile,
            current_master_blob=self.master_blob,
        )
        self.assertEqual([(r["pr"], r["category"], r["reason"]) for r in got],
                         [(1, "jd-changed", "jd_changed")])

    def test_open_approved_current_profile_and_jd_is_held(self):
        link = "https://example.invalid/job"
        profile = {"name": "Synthetic Candidate"}
        jd_text = "Synthetic job description for a software internship."
        item = {"company": "Synthetic Co", "role": "Software Intern",
                "link": link, "jd_text": jd_text, "profile": profile}
        entry = self._approved_entry(profile, jd_text, link)
        got = selector.select_review_candidates(
            {"1": entry},
            [{"number": 1, "headRefOid": self.sha, "headRefName": "app/synthetic"}],
            work_items={"synthetic": item},
            current_profile=profile,
            current_master_blob=self.master_blob,
        )
        self.assertEqual(got, [])

    def test_open_approved_stale_master_provenance_is_surfaced(self):
        link = "https://example.invalid/job"
        profile = {"name": "Synthetic Candidate"}
        jd_text = "Synthetic job description for a software internship."
        item = {"company": "Synthetic Co", "role": "Software Intern",
                "link": link, "jd_text": jd_text, "profile": profile}
        entry = self._approved_entry(profile, jd_text, link,
                                     master_blob=self.stale_blob)
        got = selector.select_review_candidates(
            {"1": entry},
            [{"number": 1, "headRefOid": self.sha, "headRefName": "app/synthetic"}],
            work_items={"synthetic": item},
            current_profile=profile,
            current_master_blob=self.master_blob,
        )
        self.assertEqual(got, [{
            "pr": 1,
            "category": "master-provenance-stale",
            "head_sha": self.sha,
            "previous_verdict": "approve",
            "reason": selector.review_readiness.MASTER_PROVENANCE_STALE,
            "detail": selector.review_readiness.MESSAGE_MASTER_PROVENANCE_STALE,
        }])

    def test_open_approved_matching_master_provenance_is_held(self):
        link = "https://example.invalid/job"
        profile = {"name": "Synthetic Candidate"}
        jd_text = "Synthetic job description for a software internship."
        item = {"company": "Synthetic Co", "role": "Software Intern",
                "link": link, "jd_text": jd_text, "profile": profile}
        entry = self._approved_entry(profile, jd_text, link)
        got = selector.select_review_candidates(
            {"1": entry},
            [{"number": 1, "headRefOid": self.sha, "headRefName": "app/synthetic"}],
            work_items={"synthetic": item},
            current_profile=profile,
            current_master_blob=self.master_blob,
        )
        self.assertEqual(got, [])


if __name__ == "__main__":
    unittest.main()
