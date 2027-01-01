#!/usr/bin/env python3
"""Dashboard Phase 1a read-model, flat-state, and GET-only route tests."""
import copy
import http.client
import os
import tempfile
import unittest
from datetime import date, datetime, timezone
from unittest import mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import application_explorer as explorer
import dashboard_copy as copy_module
import dashboard_server as server_module
import dashboard_state as state_reader
import dashboard_v1 as v1
import projection
from test_application_explorer import many_snapshot
from test_dashboard_views import synthetic_snapshot

NOW = datetime(2026, 12, 28, 12, 0, tzinfo=timezone.utc)

GATES_TEXT = (
    "- company_aliases: [Acme & Co, Alpha Labs]\n"
    "  host: jobs.acme.example\n"
    '  gate_until: "2098-01-01"\n'
    "  reason: waiting on referral\n"
    "- company_aliases: [Banned Co]\n"
    '  gate_until: "2099-01-01"\n'
    "  reason: do not apply\n"
    "- company_aliases: [Old Co]\n"
    '  gate_until: "2020-01-01"\n'
    "  reason: expired hold\n"
)
SKIPS_TEXT = (
    "- company: Beta Ltd\n"
    "  role: QA Intern\n"
    "  link: https://example.invalid/jobs/beta\n"
    "  pr_number: 42\n"
    '  skipped_at: "2026-11-01"\n'
    "  skip_kind: duplicate\n"
    "  reason: already applied\n"
    "  revisit_if: next cycle\n"
)
DEADLINES_TEXT = (
    "- due: 2027-01-15\n"
    "  what: Submit transcript\n"
    "  where: demo/deadlines.yaml\n"
    "- due: 2026-12-30\n"
    "  what: Reply to recruiter\n"
    "  where: mail\n"
)
AUTOMERGE_STATE = {
    "generated_at": "2026-12-20T00:00:00Z",
    "source": "test",
    "open_prs": 2,
    "ready": [11],
    "blocked": [
        {"number": 12, "title": "Acme resume", "verdict": "escalated",
         "ready": False, "reason": "review is not an approve verdict"},
        {"number": 13, "title": "Old posting", "verdict": None,
         "ready": False,
         "reason": "posting discovered 2026-11-01 is older than 14 days"},
    ],
    "merged": [],
    "merge_errors": [],
}

DOCTOR_CHECKS = [
    {"id": "python", "title": "Python", "status": "pass",
     "summary": "Python 3.11 is installed.", "hint": None,
     "technical": "Python 3.11", "group": "installation"},
    {"id": "config", "title": "Config file", "status": "warn",
     "summary": "No config file exists yet.", "hint": "Run: jobpipe init",
     "technical": "config.yaml: not found", "group": "config"},
    {"id": "resume_master", "title": "Master resume", "status": "fail",
     "summary": "The master resume is missing.",
     "hint": "Add master/resume.tex.", "technical": "missing",
     "group": "resume"},
]
DOCTOR_GROUPS = [
    ("installation", "Python and installation"),
    ("config", "Config file and state folder"),
    ("resume", "Resume repository and master resume"),
    ("browser", "Browser"),
]


def _write_fixture(root):
    data = os.path.join(root, "state")
    os.makedirs(data)
    paths = {
        "data_dir": data,
        "gates": os.path.join(data, "gates.yaml"),
        "skipped": os.path.join(data, "skipped.yaml"),
        "deadlines": os.path.join(data, "deadlines.yaml"),
        "automerge": os.path.join(data, "automerge-state.json"),
    }
    with open(paths["gates"], "w", encoding="utf-8") as stream:
        stream.write(GATES_TEXT)
    with open(paths["skipped"], "w", encoding="utf-8") as stream:
        stream.write(SKIPS_TEXT)
    with open(paths["deadlines"], "w", encoding="utf-8") as stream:
        stream.write(DEADLINES_TEXT)
    with open(paths["automerge"], "w", encoding="utf-8") as stream:
        import json
        json.dump(AUTOMERGE_STATE, stream)
    config = os.path.join(root, "config.yaml")
    with open(config, "w", encoding="utf-8") as stream:
        stream.write(
            "github:\n  repo: example-user/resume\n"
            "repo_dir: repo\ndata_dir: state\napproval: github\n")
    paths["config"] = config
    env = {
        "HOME": os.path.join(root, "home"),
        "JOBPIPE_CONFIG": config,
        "JOBSEARCH_GATES": paths["gates"],
        "JOBSEARCH_SKIPPED": paths["skipped"],
        "JOBSEARCH_DEADLINES": paths["deadlines"],
        "ORCA_AUTOMERGE_STATE": paths["automerge"],
        "JOBSEARCH_TIMEZONE": "UTC",
        "JOBPIPE_WEBHOOK_URL": "https://hooks.example/SECRET-WEBHOOK-CANARY",
        "JOBPIPE_TELEGRAM_TOKEN": "SECRET-TELEGRAM-CANARY",
    }
    return paths, env


def _patched_doctor():
    return mock.patch.multiple(
        state_reader,
        collect_doctor=mock.Mock(return_value=[dict(item) for item in DOCTOR_CHECKS]),
        doctor_groups=mock.Mock(return_value=list(DOCTOR_GROUPS)),
    )


def _request(url, method="GET", headers=None):
    try:
        with urlopen(Request(url, method=method, headers=headers or {}),
                     timeout=5) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def _http_method(port, method, path, body=None):
    connection = http.client.HTTPConnection(
        server_module.HOST, port, timeout=5)
    try:
        connection.request(method, path, body=body)
        response = connection.getresponse()
        return response.status, response.getheader("Allow", ""), response.read()
    finally:
        connection.close()


def _start_server():
    server = server_module.DashboardHTTPServer(
        (server_module.HOST, 0), server_module.DashboardHandler)
    import threading
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    return server, thread


def _stop_server(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=3)
    assert not thread.is_alive()


class CopyTests(unittest.TestCase):
    KNOWN_CODES = (
        "profile_drift", "source_unavailable", "challenge_page",
        "posting_too_old", "review_not_approve", "review_missing",
        "outcome_unknown", "stale_in_progress", "blocked", "failed",
        "retry_later", "policy_hold", "policy_ban", "skip_list",
        "application_cap", "posting_closed", "tracker_sync", "already_stored",
        "already_submitted", "already_queued", "already_active",
        "source_missing", "source_unreadable", "source_invalid",
        "partial_coverage", "records_quarantined", "legacy_coverage_missing",
        "source_declared_incomplete", "unavailable", "stale",
        "ready_to_approve", "jd_changed", "posting_evidence_revalidation",
        "master_provenance_stale", "profile_unavailable", "jd_unavailable",
        "sign_in", "upload", "owner_answer", "owner_words",
    )

    def test_reason_mapping_covers_known_codes_verdicts_and_patterns(self):
        for code in self.KNOWN_CODES:
            with self.subTest(code=code):
                result = copy_module.describe_reason(code)
                self.assertEqual(
                    set(result),
                    {"reason_code", "headline", "explanation", "next_action",
                     "known"})
                self.assertTrue(result["known"])
                self.assertEqual(result["reason_code"], code)
                self.assertTrue(result["headline"])
                self.assertTrue(result["explanation"])
                self.assertTrue(result["next_action"])

        verdict_headlines = {}
        for verdict in ("escalated", "retailored", "hold", "closed", "approve"):
            result = copy_module.describe_reason(
                "review is not an approve verdict", verdict=verdict)
            self.assertTrue(result["known"])
            self.assertEqual(result["reason_code"], "review_not_approve")
            verdict_headlines[verdict] = result["headline"]
        self.assertIn("flagged", verdict_headlines["escalated"])
        self.assertIn("reworked", verdict_headlines["retailored"])
        self.assertIn("paused", verdict_headlines["hold"])
        self.assertIn("closed", verdict_headlines["closed"])
        self.assertIn("ready", verdict_headlines["approve"])
        self.assertEqual(len(set(verdict_headlines.values())), 5)

        aged = copy_module.describe_reason(
            detail="posting discovered 2026-11-01 is older than 14 days")
        self.assertEqual(aged["reason_code"], "posting_too_old")
        self.assertIn("14-day", aged["headline"])
        self.assertIn("2026-11-01", aged["explanation"])
        self.assertIn("14-day", aged["explanation"])

        held = copy_module.describe_reason(
            detail="policy hold until 2098-01-01: waiting on referral")
        self.assertEqual(held["reason_code"], "policy_hold")
        self.assertIn("2098-01-01", held["headline"])
        self.assertIn("waiting on referral", held["explanation"])
        banned = copy_module.describe_reason(
            detail="policy ban: do not apply here")
        self.assertEqual(banned["reason_code"], "policy_ban")
        self.assertIn("do not apply here", banned["explanation"])

        for detail, expected in (
                ("approval is stale: profile changed", "profile_drift"),
                ("posting is on the owner's skip list", "skip_list"),
                ("an owner application cap is active", "application_cap"),
                ("Outcome unverified", "outcome_unknown"),
                ("captcha required", "challenge_page"),
                ("login required", "sign_in"),
                ("file upload failed", "upload"),
                ("retry_later cited", "retry_later")):
            self.assertEqual(
                copy_module.describe_reason(detail=detail)["reason_code"],
                expected, detail)

    def test_unknown_reason_preserves_stored_wording_without_claiming_cause(self):
        result = copy_module.describe_reason(
            "mystery_code", detail="First sentence. More detail here.")
        self.assertFalse(result["known"])
        self.assertEqual(result["reason_code"], "mystery_code")
        self.assertEqual(result["headline"], "First sentence.")
        self.assertEqual(result["explanation"], "More detail here.")
        self.assertEqual(result["next_action"],
                         "Open the application or check Diagnostics for details.")

        empty = copy_module.describe_reason(detail="")
        self.assertFalse(empty["known"])
        self.assertEqual(empty["reason_code"], "unclassified")
        self.assertEqual(empty["headline"], "Something needs attention")

    def test_real_review_reasons_fall_back_instead_of_loose_substring_matches(self):
        for detail in (
                "review is for a stale PR head",
                "review provenance is for a stale PR head",
                "reviewer version is missing",
                "current PR head is unavailable"):
            with self.subTest(detail=detail):
                result = copy_module.describe_reason(detail=detail)
                self.assertFalse(result["known"])
                self.assertEqual(result["headline"], detail)
                self.assertNotIn("last scheduled run", result["headline"])
                self.assertNotIn("Nobody has reviewed", result["headline"])
                self.assertFalse(
                    copy_module.describe_reason(detail)["known"], detail)
        missing = copy_module.describe_reason(detail="review is missing")
        self.assertTrue(missing["known"])
        self.assertEqual(missing["reason_code"], "review_missing")

    def test_funnel_mapping_keeps_offer_separate_and_stages_stable(self):
        self.assertEqual(
            copy_module.FUNNEL_STAGE_ORDER,
            ("found", "tailored", "applying", "applied", "interview",
             "offer", "rejected", "dropped"))
        self.assertEqual(copy_module.funnel_stage("Offer"), "offer")
        self.assertEqual(copy_module.funnel_stage("Accepted"), "offer")
        self.assertEqual(copy_module.funnel_stage("Interview"), "interview")
        self.assertEqual(copy_module.funnel_stage("Rejected"), "rejected")
        self.assertEqual(copy_module.funnel_stage("skipped"), "dropped")
        self.assertEqual(copy_module.funnel_stage("retired"), "dropped")
        self.assertEqual(copy_module.funnel_stage("new_status"), "found")
        self.assertEqual(
            copy_module.funnel_stage("blocked", fallback="applied"), "applied")
        self.assertEqual(copy_module.funnel_stage("failed"), "tailored")
        self.assertEqual(copy_module.stage_label("offer"), "Offer")

        self.assertEqual(
            copy_module.funnel_stage_for_application("outcome_unknown"),
            "applied")
        self.assertEqual(
            copy_module.funnel_stage_for_application("submitted"), "applied")
        self.assertEqual(
            copy_module.funnel_stage_for_application("offer"), "offer")
        self.assertEqual(
            copy_module.funnel_stage_for_application(
                "blocked", attempts=[{"status": "in_progress"}]), "applying")
        self.assertEqual(
            copy_module.funnel_stage_for_application(
                "blocked", attempts=[], applied_date="2026-11-10"), "applied")
        self.assertEqual(
            copy_module.funnel_stage_for_application(
                "failed",
                attempts=[{"attempt_state": "outcome_unknown"}]), "applied")
        self.assertEqual(
            copy_module.funnel_stage_for_application("failed"), "tailored")

    def test_retired_copy_covers_every_reason_and_unknown_fallback(self):
        expected = {
            "posting_closed": "Closed by employer",
            "stale_age": "Too old to apply",
            "duplicate": "Duplicate posting",
            "policy_hold": "Held by policy",
            "ineligible": "Not eligible",
            "owner_dropped": "You dropped this",
            "bot_gate": "Stopped by a site check",
            "auth_required": "Sign-in needed",
        }
        self.assertEqual(set(expected), set(copy_module.RETIRED_REASON_COPY))
        for reason, headline in expected.items():
            with self.subTest(reason=reason):
                result = copy_module.describe_retired(reason, detail="owner note")
                self.assertEqual(result["reason_code"], "retired_" + reason)
                self.assertEqual(result["headline"], headline)
                self.assertTrue(result["known"])
                self.assertTrue(result["explanation"])
                self.assertTrue(result["next_action"])
        unknown = copy_module.describe_retired("mystery", detail="Stored note here.")
        self.assertFalse(unknown["known"])
        self.assertEqual(unknown["reason_code"], "mystery")
        self.assertEqual(unknown["headline"], "Retired")
        self.assertEqual(unknown["explanation"], "Stored note here.")
        empty = copy_module.describe_retired(None, detail="")
        self.assertFalse(empty["known"])
        self.assertEqual(empty["reason_code"], "retired")
        self.assertEqual(empty["headline"], "Retired")
        self.assertIn("retired", empty["explanation"])
        self.assertEqual(
            copy_module.funnel_stage_for_application("retired"), "dropped")


class FlatStateTests(unittest.TestCase):
    def test_flat_readers_handle_missing_malformed_and_valid_files(self):
        with tempfile.TemporaryDirectory() as root:
            missing = os.path.join(root, "missing.yaml")
            self.assertEqual(state_reader.load_gates(missing)["status"], "missing")
            self.assertEqual(state_reader.load_skips(missing)["status"], "missing")
            self.assertEqual(
                state_reader.load_deadlines(missing)["status"], "missing")
            self.assertEqual(
                state_reader.load_automerge_state(missing)["status"], "missing")

            malformed = os.path.join(root, "bad.yaml")
            with open(malformed, "w", encoding="utf-8") as stream:
                stream.write("not: [a list\n")
            self.assertEqual(
                state_reader.load_gates(malformed)["status"], "malformed")
            self.assertEqual(
                state_reader.load_skips(malformed)["status"], "malformed")
            self.assertEqual(
                state_reader.load_deadlines(malformed)["status"], "malformed")
            bad_json = os.path.join(root, "bad.json")
            with open(bad_json, "w", encoding="utf-8") as stream:
                stream.write("{")
            self.assertEqual(
                state_reader.load_automerge_state(bad_json)["status"],
                "malformed")

            gates = os.path.join(root, "gates.yaml")
            with open(gates, "w", encoding="utf-8") as stream:
                stream.write(GATES_TEXT)
            loaded = state_reader.load_gates(gates, today=date(2026, 12, 28))
            self.assertEqual(loaded["status"], "ok")
            self.assertEqual(len(loaded["holds"]), 3)
            acme, banned, old = loaded["holds"]
            self.assertEqual(acme["company"], "Acme & Co")
            self.assertEqual(acme["aliases"], ["Acme & Co", "Alpha Labs"])
            self.assertEqual(acme["host"], "jobs.acme.example")
            self.assertEqual(acme["action"], "hold")
            self.assertEqual(acme["until"], "2098-01-01")
            self.assertTrue(acme["active"])
            self.assertFalse(acme["permanent"])
            self.assertEqual(acme["reason"], "waiting on referral")
            self.assertEqual(acme["origin"], "gates_yaml")
            self.assertTrue(acme["id"])
            self.assertEqual(banned["action"], "ban")
            self.assertIsNone(banned["until"])
            self.assertTrue(banned["permanent"])
            self.assertTrue(banned["active"])
            self.assertEqual(old["action"], "hold")
            self.assertFalse(old["active"])

            skips = os.path.join(root, "skipped.yaml")
            with open(skips, "w", encoding="utf-8") as stream:
                stream.write(SKIPS_TEXT)
            loaded = state_reader.load_skips(skips)
            self.assertEqual(loaded["status"], "ok")
            self.assertEqual(len(loaded["items"]), 1)
            skip = loaded["items"][0]
            self.assertEqual(skip["company"], "Beta Ltd")
            self.assertEqual(skip["pr_number"], 42)
            self.assertEqual(skip["reason"], "already applied")
            self.assertEqual(skip["skip_kind"], "duplicate")

            deadlines = os.path.join(root, "deadlines.yaml")
            with open(deadlines, "w", encoding="utf-8") as stream:
                stream.write(DEADLINES_TEXT)
            loaded = state_reader.load_deadlines(deadlines)
            self.assertEqual(loaded["status"], "ok")
            self.assertEqual(
                [item["what"] for item in loaded["items"]],
                ["Reply to recruiter", "Submit transcript"])

            import json
            automerge = os.path.join(root, "automerge.json")
            with open(automerge, "w", encoding="utf-8") as stream:
                json.dump(AUTOMERGE_STATE, stream)
            loaded = state_reader.load_automerge_state(automerge)
            self.assertEqual(loaded["status"], "ok")
            self.assertEqual(loaded["ready"], [11])
            self.assertEqual(loaded["open_prs"], 2)
            self.assertEqual(
                [item["number"] for item in loaded["blocked"]], [12, 13])
            self.assertEqual(loaded["blocked"][0]["verdict"], "escalated")

    def test_skip_links_only_accept_http_urls(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, "skipped.yaml")
            with open(path, "w", encoding="utf-8") as stream:
                stream.write(
                    "- company: Bad Link\n"
                    "  link: javascript:alert(1)\n"
                    "- company: Good Link\n"
                    "  link: https://example.invalid/jobs/good\n")
            loaded = state_reader.load_skips(path)
            self.assertEqual(loaded["status"], "ok")
            self.assertEqual(
                [item["link"] for item in loaded["items"]],
                ["", "https://example.invalid/jobs/good"])

    def test_fingerprint_changes_with_flat_state(self):
        with tempfile.TemporaryDirectory() as root:
            paths, env = _write_fixture(root)
            with mock.patch.dict(os.environ, env, clear=False):
                first = state_reader.fingerprint()
                with open(paths["gates"], "a", encoding="utf-8") as stream:
                    stream.write(
                        "- company_aliases: [New Co]\n"
                        '  gate_until: "2099-01-01"\n'
                        "  reason: new ban\n")
                second = state_reader.fingerprint()
                self.assertNotEqual(first, second)
                state = state_reader.load_state(today=date(2026, 12, 28))
                self.assertNotIn("pause", state)

    def test_fingerprint_changes_with_queue_store(self):
        with tempfile.TemporaryDirectory() as root:
            paths, env = _write_fixture(root)
            queue = os.path.join(paths["data_dir"], "queue.yaml")
            with open(queue, "w", encoding="utf-8") as stream:
                stream.write("[]\n")
            with mock.patch.dict(os.environ, env, clear=False):
                first = state_reader.fingerprint()
                with open(queue, "a", encoding="utf-8") as stream:
                    stream.write("- pr_number: 1\n  status: blocked\n")
                second = state_reader.fingerprint()
                self.assertNotEqual(first, second)


class BuilderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.paths, self.env = _write_fixture(self._tmp.name)
        self._env_patch = mock.patch.dict(os.environ, self.env, clear=False)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self._doctor_patch = _patched_doctor()
        self._doctor = self._doctor_patch.start()
        self.addCleanup(self._doctor_patch.stop)

    def test_home_funnel_keeps_offer_separate_and_summarizes_setup(self):
        snapshot = synthetic_snapshot()
        for app in snapshot["facts"]["applications"]:
            if app["application_id"] == "app-beta":
                app["row"]["stage"] = "Offer"
        home = v1.build_home_view(snapshot, now=NOW)
        self.assertEqual(
            [entry["key"] for entry in home["funnel"]],
            list(copy_module.FUNNEL_STAGE_ORDER))
        counts = {entry["key"]: entry["count"] for entry in home["funnel"]}
        self.assertEqual(counts["offer"], 1)
        self.assertEqual(counts["interview"], 1)
        self.assertEqual(counts["tailored"], 0)
        self.assertEqual(sum(counts.values()), 3)
        for entry in home["funnel"]:
            self.assertEqual(entry["href"],
                             "/jobs/applications/?stage=%s" % entry["key"])
            self.assertEqual(entry["stage"], copy_module.stage_label(entry["key"]))
        self.assertEqual(
            home["setup_summary"],
            {"state": "needs_fixing", "label": "Needs setup", "passed": 1,
             "warnings": 1, "failed": 1})
        self.assertEqual(home["pipeline_status"],
                         {"state": "needs_setup", "label": "Needs setup"})
        self.assertEqual(home["links"]["needs_you"], "/jobs/needs-you/")
        self.assertEqual(home["links"]["setup"], "/jobs/setup/")
        self.assertEqual(home["links"]["advanced"], "/jobs/advanced/")
        self.assertEqual(
            set(home["today"]),
            {"recorded_sent", "recorded_sent_display", "recorded_sent_state",
             "goal", "goal_display", "goal_state", "ready", "ready_display",
             "ready_state"})
        self.assertTrue(home["recent_activity"])
        self.assertGreater(home["needs_you_count"], 0)

    def test_home_and_setup_do_not_expose_pause_state(self):
        with open(os.path.join(self.paths["data_dir"], "pipeline.paused"),
                  "w", encoding="utf-8") as stream:
            stream.write('{"reason": "owner asked"}')
        all_pass = [{
            "id": "python", "title": "Python", "status": "pass",
            "summary": "Python is installed.", "hint": None,
            "technical": "Python", "group": "installation"}]
        with mock.patch.object(state_reader, "collect_doctor",
                               return_value=all_pass):
            home = v1.build_home_view(synthetic_snapshot(), now=NOW, live=True)
            setup = v1.build_setup_view(synthetic_snapshot(), now=NOW, live=True)
        self.assertEqual(home["pipeline_status"],
                         {"state": "active", "label": "Active"})
        self.assertEqual(setup["pipeline"], {"lanes": []})
        self.assertNotIn("paused", setup["pipeline"])
        self.assertNotIn("paused_reason", setup["pipeline"])

    def _healthy_snapshot(self):
        snapshot = synthetic_snapshot()
        snapshot["facts"]["setup"] = {
            "summary": {"state": "ready", "label": "Ready",
                        "passed": 3, "warnings": 0, "failed": 0},
            "checks": [
                {"id": "python", "title": "Python", "status": "pass",
                 "summary": "Python 3.11 is installed.", "hint": None,
                 "technical": "Python 3.11", "group": "installation"},
                {"id": "config", "title": "Config file", "status": "pass",
                 "summary": "The config file is loaded.", "hint": None,
                 "technical": "config.yaml", "group": "config"},
                {"id": "data_dir", "title": "State folder", "status": "pass",
                 "summary": "The state folder exists and is writable.", "hint": None,
                 "technical": None, "group": "config"},
            ],
            "groups": [
                {"id": "installation", "label": "Python and installation"},
                {"id": "config", "label": "Config file and state folder"},
            ],
        }
        return snapshot

    def test_cached_home_and_setup_render_stored_collector_summary(self):
        snapshot = self._healthy_snapshot()
        with mock.patch.object(
                state_reader, "collect_doctor",
                side_effect=AssertionError("cached read ran live doctor")):
            home = v1.build_home_view(snapshot, now=NOW)
            setup = v1.build_setup_view(snapshot, now=NOW)
        self.assertEqual(home["pipeline_status"],
                         {"state": "active", "label": "Active"})
        self.assertEqual(
            home["setup_summary"],
            {"state": "ready", "label": "Ready", "passed": 3,
             "warnings": 0, "failed": 0})
        self.assertEqual(setup["summary"],
                         {"passed": 3, "failed": 0, "warnings": 0})
        self.assertEqual([group["id"] for group in setup["groups"]],
                         ["installation", "config"])
        checks = [check for group in setup["groups"] for check in group["checks"]]
        self.assertTrue(all(check["status"] == "pass" for check in checks))
        # A stored failure still drives Needs setup even when live checks pass.
        failing = synthetic_snapshot()
        with mock.patch.object(state_reader, "collect_doctor",
                               return_value=[{
                                   "id": "python", "title": "Python",
                                   "status": "pass", "summary": "Python is installed.",
                                   "hint": None, "technical": "Python",
                                   "group": "installation"}]):
            home = v1.build_home_view(failing, now=NOW)
        self.assertEqual(home["pipeline_status"],
                         {"state": "needs_setup", "label": "Needs setup"})
        self.assertEqual(home["setup_summary"]["failed"], 1)

    def test_cached_setup_ignores_read_only_live_doctor_failure(self):
        snapshot = self._healthy_snapshot()
        read_only = [{
            "id": "data_dir", "title": "State folder", "status": "fail",
            "summary": "The state folder is missing or not writable.",
            "hint": "Run: jobpipe init, or fix the folder permissions.",
            "technical": "/home/example-user/state is not writable: "
                         "Read-only file system",
            "group": "config"}]
        with mock.patch.object(state_reader, "collect_doctor",
                               return_value=read_only):
            home = v1.build_home_view(snapshot, now=NOW)
            setup = v1.build_setup_view(snapshot, now=NOW)
        self.assertEqual(home["pipeline_status"],
                         {"state": "active", "label": "Active"})
        self.assertEqual(home["setup_summary"]["failed"], 0)
        self.assertEqual(setup["summary"], {"passed": 3, "failed": 0, "warnings": 0})
        self.assertNotIn("Read-only file system",
                         __import__("json").dumps(setup))

    def test_missing_collector_setup_is_conservative(self):
        snapshot = synthetic_snapshot()
        snapshot["facts"].pop("setup")
        with mock.patch.object(
                state_reader, "collect_doctor",
                side_effect=AssertionError("cached read ran live doctor")):
            home = v1.build_home_view(snapshot, now=NOW)
            setup = v1.build_setup_view(snapshot, now=NOW)
        self.assertEqual(
            home["pipeline_status"],
            {"state": "unknown", "label": "Setup not checked"})
        self.assertEqual(
            home["setup_summary"],
            {"state": "unknown", "label": "Setup not checked",
             "passed": 0, "warnings": 0, "failed": 0})
        self.assertEqual(setup["groups"], [])
        self.assertEqual(setup["summary"],
                         {"passed": 0, "failed": 0, "warnings": 0})

    def test_live_mode_still_runs_setup_checks(self):
        snapshot = synthetic_snapshot()
        snapshot["facts"].pop("setup")
        all_pass = [{
            "id": "python", "title": "Python", "status": "pass",
            "summary": "Python is installed.", "hint": None,
            "technical": "Python", "group": "installation"}]
        with mock.patch.object(state_reader, "collect_doctor",
                               return_value=all_pass):
            home = v1.build_home_view(snapshot, now=NOW, live=True)
            live_setup = v1.build_setup_view(now=NOW)
        self.assertEqual(home["pipeline_status"],
                         {"state": "active", "label": "Active"})
        self.assertEqual(home["setup_summary"]["passed"], 1)
        self.assertEqual(live_setup["summary"],
                         {"passed": 1, "failed": 0, "warnings": 0})

    def test_applications_queries_filter_sort_and_paginate(self):
        snapshot = many_snapshot()
        query = v1.parse_applications_query("")
        view = v1.build_applications_view(snapshot, query, now=NOW)
        self.assertEqual(view["total"], 270)
        self.assertEqual(len(view["rows"]), v1.PAGE_SIZE)
        self.assertEqual(view["pages"], 11)
        self.assertEqual(view["page"], 1)
        self.assertEqual(view["view"], "table")
        self.assertEqual(
            [lane["key"] for lane in view["board_lanes"]],
            list(copy_module.FUNNEL_STAGE_ORDER))
        self.assertEqual(view["filters"]["stages"][0]["key"], "all")
        self.assertEqual(view["filters"]["stages"][0]["count"], 270)
        first = view["rows"][0]
        for field in ("key", "company", "role", "stage", "stage_label",
                      "needs_you", "next_step", "last_update", "hold",
                      "source", "href"):
            self.assertIn(field, first)
        self.assertEqual(
            set(first["hold"]), {"active", "banned", "until", "reason"})

        second = v1.build_applications_view(
            snapshot, v1.parse_applications_query("page=2"), now=NOW)
        self.assertEqual(second["page"], 2)
        self.assertNotEqual(
            [row["key"] for row in second["rows"]],
            [row["key"] for row in view["rows"]])

        ascending = v1.build_applications_view(
            snapshot,
            v1.parse_applications_query("sort=company&dir=asc"), now=NOW)
        descending = v1.build_applications_view(
            snapshot,
            v1.parse_applications_query("sort=company&dir=desc"), now=NOW)
        self.assertEqual(ascending["rows"][0]["company"].casefold(),
                         min(row["company"].casefold()
                             for row in ascending["rows"]))
        self.assertGreaterEqual(
            descending["rows"][0]["company"].casefold(),
            ascending["rows"][0]["company"].casefold())

        stage_query = v1.parse_applications_query("stage=Offer")
        self.assertEqual(stage_query["stage"], "offer")
        offer_view = v1.build_applications_view(snapshot, stage_query, now=NOW)
        self.assertTrue(all(row["stage"] == "offer"
                            for row in offer_view["rows"]))

        board = v1.build_applications_view(
            snapshot, v1.parse_applications_query("view=board"), now=NOW)
        self.assertEqual(board["view"], "board")
        self.assertTrue(all(len(lane["rows"]) <= v1.LANE_SIZE
                            for lane in board["board_lanes"]))

        small = synthetic_snapshot()
        search = v1.build_applications_view(
            small, v1.parse_applications_query("q=beta&company=beta-ltd"),
            now=NOW)
        self.assertEqual(search["total"], 1)
        self.assertEqual(search["rows"][0]["company"], "Beta Ltd")
        self.assertEqual(search["rows"][0]["stage"], "tailored")
        self.assertTrue(search["rows"][0]["hold"]["active"] is False)

    def test_detail_view_includes_policy_timeline_and_ambiguous_status(self):
        snapshot = synthetic_snapshot()
        alpha_key = explorer.opaque_key("app-alpha")
        detail = v1.build_application_detail_view(snapshot, alpha_key, now=NOW)
        self.assertIsInstance(detail, dict)
        self.assertEqual(detail["identity"]["company"], "Acme & Co")
        self.assertEqual(detail["stage"], "interview")
        self.assertEqual(detail["stage_label"], "Interview")
        self.assertTrue(detail["policy"]["hold"])
        self.assertTrue(detail["policy"]["active"])
        self.assertEqual(detail["policy"]["until"], "2098-01-01")
        self.assertEqual(detail["policy"]["reason"], "waiting on referral")
        self.assertIn("Recruiter message",
                      [entry["label"] for entry in detail["timeline"]])
        self.assertEqual(set(detail["resume"]),
                         {"files", "packet_path_label", "review_note"})
        self.assertEqual(
            set(detail["advanced"]),
            {"raw_stage_code", "queue_rows", "attempt_state", "blocker_code",
             "event_codes", "provenance"})
        self.assertTrue(detail["next_actions"])

        beta_key = explorer.opaque_key("app-beta")
        beta = v1.build_application_detail_view(snapshot, beta_key, now=NOW)
        self.assertTrue(beta["policy"]["skipped"])
        self.assertEqual(beta["policy"]["skip_reason"], "already applied")

        missing = "0" * 64
        ambiguous = copy.deepcopy(snapshot)
        ambiguous["facts"]["applications"].append(
            copy.deepcopy(ambiguous["facts"]["applications"][0]))
        ambiguous_key = explorer.opaque_key("app-alpha")
        self.assertIsNone(
            v1.build_application_detail_view(snapshot, missing, now=NOW))
        self.assertEqual(
            v1.build_application_detail_view(
                ambiguous, ambiguous_key, now=NOW), "ambiguous")

    def test_detail_view_reports_pr_number_and_merge_ready(self):
        snapshot = synthetic_snapshot()
        for app in snapshot["facts"]["applications"]:
            if app["application_id"] == "app-alpha":
                app["row"].update(
                    pr_number=11,
                    pr="https://github.com/example-user/resume/pull/11")
            elif app["application_id"] == "app-beta":
                app["row"].update(
                    pr="https://github.com/example-user/resume/pull/12")
        alpha = v1.build_application_detail_view(
            snapshot, explorer.opaque_key("app-alpha"), now=NOW)
        self.assertEqual(alpha["pr_number"], 11)
        self.assertTrue(alpha["merge_ready"])
        beta = v1.build_application_detail_view(
            snapshot, explorer.opaque_key("app-beta"), now=NOW)
        self.assertEqual(beta["pr_number"], 12)
        self.assertFalse(beta["merge_ready"])
        unknown = v1.build_application_detail_view(
            snapshot, explorer.opaque_key("app-unknown"), now=NOW)
        self.assertIsNone(unknown["pr_number"])
        self.assertFalse(unknown["merge_ready"])

    def test_needs_you_excludes_terminal_rows_and_keeps_actionable_failed(self):
        snapshot = synthetic_snapshot()
        for app in snapshot["facts"]["applications"]:
            if app["application_id"] == "app-beta":
                app["row"].update(stage="Applied", status="applied")
        snapshot["facts"]["attempts"].extend([
            {"application_id": "app-beta", "status": "retired",
             "retired_reason": "posting_closed",
             "retired_note": "employer closed it",
             "retired_at": "2026-12-27T00:00:00Z",
             "link": "https://example.invalid/jobs/beta"},
            {"application_id": "app-beta", "status": "skipped",
             "skip_note": "old skip", "link": "https://example.invalid/jobs/beta"},
            {"application_id": "app-beta", "status": "submitted",
             "link": "https://example.invalid/jobs/beta"},
            {"application_id": "app-beta", "status": "withdrawn",
             "link": "https://example.invalid/jobs/beta"},
            {"application_id": "app-beta", "status": "rejected",
             "link": "https://example.invalid/jobs/beta"},
            {"application_id": "app-gamma", "status": "retired",
             "retired_reason": "posting_closed",
             "retired_note": "employer closed it",
             "retired_at": "2026-12-27T05:06:07Z",
             "link": "https://example.invalid/jobs/gamma"},
        ])
        snapshot["facts"]["applications"].append({
            "application_id": "app-gamma",
            "row": {"company": "Gamma Co", "role": "Data Intern",
                    "status": "retired",
                    "link": "https://example.invalid/jobs/gamma"},
            "submission_date_claims": [], "submission_moments": [],
            "resume_hash": None, "queue_rows": [],
        })
        state = state_reader.load_state(today=date(2026, 12, 28))
        items = v1._derive_needs_you(snapshot, state, now=NOW)
        beta_key = explorer.opaque_key("app-beta")
        gamma_key = explorer.opaque_key("app-gamma")
        keys = {item["application_key"] for item in items}
        self.assertNotIn(beta_key, keys)
        self.assertNotIn(gamma_key, keys)
        self.assertNotIn("Closed by employer", [item["title"] for item in items])
        failed_key = explorer.opaque_key("app-unknown")
        failed = [item for item in items if item["application_key"] == failed_key]
        self.assertEqual([item["kind"] for item in failed], ["blocked"])

        # An Applied app keeps its own next step despite a duplicate retired row.
        applied = v1.build_applications_view(
            snapshot, v1.parse_applications_query("q=beta"), now=NOW)["rows"][0]
        self.assertEqual(applied["stage"], "applied")
        self.assertEqual(applied["next_step"], "Waiting for reply")
        self.assertIsNone(applied["retired_reason"])
        beta_detail = v1.build_application_detail_view(snapshot, beta_key, now=NOW)
        self.assertIn("Closed by employer",
                      " ".join(entry["detail"] for entry in beta_detail["timeline"]))

        # An application that is itself retired uses the reason copy.
        retired_row = v1.build_applications_view(
            snapshot, v1.parse_applications_query("q=gamma"), now=NOW)["rows"][0]
        self.assertEqual(retired_row["stage"], "dropped")
        self.assertEqual(retired_row["next_step"], "Closed by employer")
        self.assertEqual(retired_row["retired_reason"]["headline"],
                         "Closed by employer")
        detail = v1.build_application_detail_view(snapshot, gamma_key, now=NOW)
        retired_timeline = [entry for entry in detail["timeline"]
                            if entry["label"] == "Queue attempt: Retired"]
        self.assertEqual(retired_timeline[0]["at"], "2026-12-27T05:06:07Z")
        self.assertIn("Closed by employer", retired_timeline[0]["detail"])
        retired_rows = [row for row in detail["advanced"]["queue_rows"]
                        if row["status"] == "retired"]
        self.assertEqual([row["retired_reason"] for row in retired_rows],
                         ["posting_closed"])

    def test_live_queue_overlay_fails_open_without_valid_queue(self):
        snapshot = synthetic_snapshot()
        missing = os.path.join(self.paths["data_dir"], "missing-queue.yaml")
        self.assertIs(v1.apply_live_queue(snapshot, path=missing), snapshot)
        queue_path = os.path.join(self.paths["data_dir"], "queue.yaml")
        with open(queue_path, "w", encoding="utf-8") as stream:
            stream.write("- pr_number: 1\n  status: not-a-status\n")
        self.assertIs(v1.apply_live_queue(snapshot, path=queue_path), snapshot)
        with open(queue_path, "w", encoding="utf-8") as stream:
            stream.write("- pr_number: 1\n  status: blocked\n")
        snapshot["facts"]["attempts"].append(
            {"application_id": "app-alpha", "pr_number": 1,
             "status": "blocked", "attempt_state": "outcome_unknown"})
        overlaid = v1.apply_live_queue(snapshot, path=queue_path)
        self.assertIsNot(overlaid, snapshot)
        attempt = overlaid["facts"]["attempts"][-1]
        self.assertEqual(attempt["status"], "blocked")
        self.assertNotIn("attempt_state", attempt)
        self.assertEqual(attempt["application_id"], "app-alpha")

    def test_resume_packet_listing_is_bounded_and_skips_symlinks(self):
        data_dir = self.paths["data_dir"]
        packet = os.path.join(data_dir, "packets", "12-2026-11-20")
        os.makedirs(packet)
        with open(os.path.join(packet, "resume.pdf"), "wb") as stream:
            stream.write(b"pdf")
        with open(os.path.join(packet, "posting.json"), "w",
                  encoding="utf-8") as stream:
            stream.write("{}")
        os.symlink("/etc/hostname", os.path.join(packet, "secret-link"))

        class FakeConfig(dict):
            local = True

            def env(self):
                return {}

        config = FakeConfig(data_dir=data_dir)
        info = v1._resume_info(
            synthetic_snapshot(), "key", {"application_id": "12"},
            {"notes": "Review note"}, {"config": config})
        self.assertEqual(info["files"], ["resume.pdf"])
        self.assertEqual(info["packet_path_label"], "packets/12-2026-11-20")
        self.assertEqual(info["review_note"], "Review note")

    def test_query_parsers_reject_unknown_repeated_and_out_of_range(self):
        needs = v1.parse_needs_you_query("kind=review&cursor=5&limit=10")
        self.assertEqual(needs, {"kind": "review", "offset": 5, "cursor": "5",
                                 "limit": 10})
        for bad in ("kind=nope", "limit=0", "limit=101", "cursor=-1",
                    "kind=all&kind=review", "unknown=1"):
            with self.assertRaises(ValueError, msg=bad):
                v1.parse_needs_you_query(bad)
        self.assertEqual(
            v1.parse_applications_query("stage=Offer&sort=company&dir=desc"),
            {"q": "", "stage": "offer", "company": None, "sort": "company",
             "dir": "desc", "page": 1, "view": "table"})
        for legacy, expected in (
                ("unmatched_queue_attempts", "all"),
                ("Unknown+%2F+unmatched", "all"),
                ("unknown_stage", "all"),
                ("Callback", "interview"),
                ("Skipped", "dropped")):
            self.assertEqual(
                v1.parse_applications_query("stage=" + legacy)["stage"],
                expected, legacy)
        for bad in ("stage=nope", "sort=nope", "dir=sideways", "page=0",
                    "page=10001", "view=grid", "company=Acme%20Co",
                    "q=a&q=b", "unknown=1"):
            with self.assertRaises(ValueError, msg=bad):
                v1.parse_applications_query(bad)
        self.assertEqual(v1.parse_companies_query("view=holds"),
                         {"view": "holds"})
        with self.assertRaises(ValueError):
            v1.parse_companies_query("view=nope")
        activity = v1.parse_activity_query("type=policy&since=2026-11-01")
        self.assertEqual(activity["type"], "policy")
        self.assertEqual(activity["since"], "2026-11-01T00:00:00Z")
        for bad in ("type=nope", "since=not-a-date", "unknown=1"):
            with self.assertRaises(ValueError, msg=bad):
                v1.parse_activity_query(bad)


class ServerRouteTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.paths, self.env = _write_fixture(self._tmp.name)
        self._env_patch = mock.patch.dict(os.environ, self.env, clear=False)
        self._env_patch.start()
        self.addCleanup(self._env_patch.stop)
        self._doctor_patch = _patched_doctor()
        self._doctor = self._doctor_patch.start()
        self.addCleanup(self._doctor_patch.stop)
        self.snapshot = synthetic_snapshot()

    def _server(self, snapshot=None):
        snapshot = snapshot or self.snapshot
        patch = mock.patch.object(projection, "read_snapshot",
                                  return_value=snapshot)
        patch.start()
        server, thread = _start_server()
        def cleanup():
            _stop_server(server, thread)
            patch.stop()
        self.addCleanup(cleanup)
        return server

    def test_v1_get_routes_read_models_headers_and_no_writes(self):
        server = self._server()
        port = server.server_address[1]
        base = "http://{}:{}".format(server_module.HOST, port)
        bodies = []

        status, headers, body = _request(base + "/jobs/api/v1/meta")
        self.assertEqual(status, 200)
        meta = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(meta["version"], 1)
        self.assertEqual(meta["mode"], "flat")
        self.assertEqual(meta["approval"], "github")
        self.assertFalse(meta["actions_enabled"])
        self.assertTrue(all(value is False
                            for value in meta["capabilities"].values()))
        self.assertEqual(
            set(meta["capabilities"]),
            {"drop", "retry", "reconcile", "hold", "unhold", "run",
             "approve_merge"})
        self.assertEqual(meta["timezone"], "UTC")
        self.assertTrue(meta["jobpipe_version"])
        self.assertEqual(headers.get("Cache-Control"), "private, no-cache")
        self.assertTrue(headers.get("ETag"))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertTrue(headers.get("Content-Security-Policy"))

        status, headers, body = _request(
            base + "/jobs/api/v1/meta",
            headers={"If-None-Match": headers.get("ETag")})
        self.assertEqual(status, 304)
        self.assertEqual(body, b"")

        status, _headers, body = _http_method(port, "HEAD", "/jobs/api/v1/meta")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"")

        status, _headers, body = _request(base + "/jobs/api/v1/home")
        self.assertEqual(status, 200)
        home = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(home["links"]["advanced"], "/jobs/advanced/")
        self.assertEqual(
            [entry["key"] for entry in home["funnel"]],
            list(copy_module.FUNNEL_STAGE_ORDER))
        self.assertEqual(home["setup_summary"]["failed"], 1)
        self.assertEqual(home["setup_summary"]["warnings"], 1)

        status, _headers, body = _request(base + "/jobs/api/v1/needs-you")
        self.assertEqual(status, 200)
        needs = __import__("json").loads(body)
        bodies.append(body)
        self.assertGreaterEqual(needs["total"], 2)
        sample = needs["items"][0]
        self.assertEqual(
            set(sample),
            {"id", "kind", "severity", "application_key", "company", "role",
             "title", "plain_reason", "reason_code", "since", "age_label",
             "primary_action", "secondary_actions", "links"})
        self.assertTrue(sample["primary_action"]["label"])
        status, _headers, body = _request(
            base + "/jobs/api/v1/needs-you?kind=approve")
        approve = __import__("json").loads(body)
        bodies.append(body)
        self.assertTrue(approve["items"])
        self.assertTrue(all(item["kind"] == "approve"
                            for item in approve["items"]))
        self.assertTrue(any(item["links"]["pr"] and "/pull/11" in item["links"]["pr"]
                            for item in approve["items"]))
        status, _headers, body = _request(
            base + "/jobs/api/v1/needs-you?limit=1")
        first_page = __import__("json").loads(body)
        self.assertEqual(len(first_page["items"]), 1)
        self.assertEqual(first_page["next_cursor"], "1")
        status, _headers, body = _request(
            base + "/jobs/api/v1/needs-you?limit=1&cursor=1")
        second_page = __import__("json").loads(body)
        self.assertNotEqual(
            first_page["items"][0]["id"], second_page["items"][0]["id"])

        status, _headers, body = _request(
            base + "/jobs/api/v1/applications?view=board")
        self.assertEqual(status, 200)
        applications = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(applications["total"], 3)
        self.assertEqual(applications["view"], "board")
        self.assertEqual(len(applications["board_lanes"]), 8)
        self.assertEqual(
            set(applications["filters"]),
            {"q", "stage", "company", "sort", "dir", "view", "stages"})
        for legacy, expected in (
                ("unmatched_queue_attempts", "all"),
                ("Unknown+%2F+unmatched", "all"),
                ("Callback", "interview")):
            status, _headers, body = _request(
                base + "/jobs/api/v1/applications?stage=" + legacy)
            self.assertEqual(status, 200, legacy)
            payload = __import__("json").loads(body)
            self.assertEqual(payload["filters"]["stage"], expected, legacy)

        alpha_key = explorer.opaque_key("app-alpha")
        beta_key = explorer.opaque_key("app-beta")
        status, _headers, body = _request(
            base + "/jobs/api/v1/applications/" + alpha_key)
        self.assertEqual(status, 200)
        detail = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(detail["identity"]["company"], "Acme & Co")
        self.assertEqual(detail["stage"], "interview")
        self.assertTrue(detail["policy"]["hold"])
        self.assertEqual(detail["policy"]["until"], "2098-01-01")
        self.assertNotIn("<script>", body.decode("utf-8"))
        status, _headers, body = _request(
            base + "/jobs/api/v1/applications/" + beta_key)
        self.assertEqual(status, 200)
        beta = __import__("json").loads(body)
        self.assertTrue(beta["policy"]["skipped"])
        status, _headers, body = _request(
            base + "/jobs/api/v1/applications/" + "0" * 64)
        self.assertEqual(status, 404)
        self.assertEqual(__import__("json").loads(body)["code"],
                         "application_not_found")
        with mock.patch.object(
                v1, "build_application_detail_view", return_value="ambiguous"):
            status, _headers, body = _request(
                base + "/jobs/api/v1/applications/" + "b" * 64)
        self.assertEqual(status, 409)
        self.assertEqual(__import__("json").loads(body)["code"],
                         "application_ambiguous")

        status, _headers, body = _request(
            base + "/jobs/api/v1/companies?view=all")
        self.assertEqual(status, 200)
        companies = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(companies["counts"],
                         {"holds": 3, "skips": 1, "deadlines": 2})
        self.assertEqual(companies["source_status"],
                         {"gates": "ok", "skips": "ok", "deadlines": "ok",
                          "automerge": "ok"})
        status, _headers, body = _request(
            base + "/jobs/api/v1/companies?view=holds")
        holds_only = __import__("json").loads(body)
        self.assertEqual(len(holds_only["holds"]), 3)
        self.assertEqual(holds_only["skips"], [])
        self.assertEqual(holds_only["deadlines"], [])

        status, _headers, body = _request(base + "/jobs/api/v1/setup")
        self.assertEqual(status, 200)
        setup = __import__("json").loads(body)
        bodies.append(body)
        self.assertEqual(setup["summary"],
                         {"passed": 1, "failed": 1, "warnings": 1})
        self.assertEqual([group["id"] for group in setup["groups"]],
                         ["installation", "config", "resume"])
        self.assertEqual(setup["pipeline"], {"lanes": []})
        self.assertNotIn("paused", setup["pipeline"])

        status, _headers, body = _request(
            base + "/jobs/api/v1/activity?type=event")
        self.assertEqual(status, 200)
        activity = __import__("json").loads(body)
        bodies.append(body)
        self.assertTrue(activity["items"])
        self.assertTrue(all(item["type"] == "event"
                            for item in activity["items"]))
        self.assertEqual(activity["filters"]["type"], "event")
        status, _headers, body = _request(
            base + "/jobs/api/v1/activity?since=2099-01-01")
        self.assertEqual(__import__("json").loads(body)["total"], 0)

        status, _headers, body = _request(
            base + "/jobs/api/v1/diagnostics/sources")
        self.assertEqual(status, 200)
        sources = __import__("json").loads(body)
        bodies.append(body)
        self.assertTrue(sources["rows"])
        self.assertTrue(any(row.get("raw_id") for row in sources["rows"]))
        status, _headers, body = _request(
            base + "/jobs/api/v1/diagnostics/tailoring")
        self.assertEqual(status, 200)
        self.assertEqual(__import__("json").loads(body)["title"], "Tailoring")

        for bad in ("/jobs/api/v1/applications?bogus=1",
                    "/jobs/api/v1/applications?page=0",
                    "/jobs/api/v1/applications?q=a&q=b",
                    "/jobs/api/v1/applications?stage=nope",
                    "/jobs/api/v1/needs-you?kind=nope",
                    "/jobs/api/v1/companies?view=nope",
                    "/jobs/api/v1/activity?since=bad"):
            status, _headers, body = _request(base + bad)
            self.assertEqual(status, 400, bad)
            self.assertEqual(body, b"bad request\n")
        for path in ("/jobs/api/v1/diagnostics/runs",
                     "/jobs/api/v1/meta?x=1",
                     "/jobs/api/v1/applications/" + "A" * 64):
            self.assertEqual(_request(base + path)[0], 404, path)

        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            status, allow, body = _http_method(
                port, method, "/jobs/api/v1/applications/" + alpha_key)
            self.assertEqual(status, 405, method)
            self.assertIn("GET", allow)
            self.assertNotIn(b"Acme", body)

        status, _headers, body = _request(base + "/jobs/api/v1/companies")
        before = __import__("json").loads(body)["counts"]["holds"]
        with open(self.paths["gates"], "a", encoding="utf-8") as stream:
            stream.write(
                "- company_aliases: [Added Co]\n"
                '  gate_until: "2099-01-01"\n'
                "  reason: appended\n")
        status, _headers, body = _request(base + "/jobs/api/v1/companies")
        after = __import__("json").loads(body)["counts"]["holds"]
        self.assertEqual(after, before + 1)

        for body in bodies:
            self.assertNotIn(b"SECRET-WEBHOOK-CANARY", body)
            self.assertNotIn(b"SECRET-TELEGRAM-CANARY", body)
            self.assertNotIn(b"SYNTHETIC_POST_CANARY", body)

    def test_v1_detail_cache_key_tracks_flat_state_fingerprint(self):
        server = self._server()
        base = "http://{}:{}".format(
            server_module.HOST, server.server_address[1])
        alpha_key = explorer.opaque_key("app-alpha")
        status, _headers, body = _request(
            base + "/jobs/api/v1/applications/" + alpha_key)
        self.assertEqual(status, 200)
        self.assertTrue(__import__("json").loads(body)["policy"]["hold"])
        with open(self.paths["gates"], "w", encoding="utf-8") as stream:
            stream.write(GATES_TEXT.replace("2098-01-01", "2020-01-01"))
        status, _headers, body = _request(
            base + "/jobs/api/v1/applications/" + alpha_key)
        self.assertEqual(status, 200)
        policy = __import__("json").loads(body)["policy"]
        self.assertFalse(policy["hold"])
        self.assertFalse(policy["active"])

    def test_v1_snapshot_failure_returns_generic_503(self):
        with mock.patch.object(
                projection, "read_snapshot",
                side_effect=projection.ProjectionError(
                    "C:\\private\\secret.sqlite3 SECRET-CANARY")):
            server, thread = _start_server()
            self.addCleanup(_stop_server, server, thread)
            base = "http://{}:{}".format(
                server_module.HOST, server.server_address[1])
            for path in ("/jobs/api/v1/home", "/jobs/api/v1/meta",
                         "/jobs/api/v1/setup"):
                status, headers, body = _request(base + path)
                self.assertEqual(status, 503, path)
                self.assertEqual(
                    __import__("json").loads(body),
                    {"status": "unavailable",
                     "code": "snapshot_unavailable"})
                self.assertNotIn(b"secret.sqlite3", body)
                self.assertNotIn(b"SECRET-CANARY", body)
                self.assertEqual(headers.get("X-Content-Type-Options"),
                                 "nosniff")


if __name__ == "__main__":
    unittest.main()
