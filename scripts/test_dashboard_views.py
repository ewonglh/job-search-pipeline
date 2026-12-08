#!/usr/bin/env python3
"""Synthetic cached-view, parity, age, and escaping checks for dashboard.py."""
import contextlib
import copy
import datetime as dt
import io
import importlib.util
import json
import os
import tempfile
from unittest import mock

import dashboard as d
import funnel_report
import pipeline_health
import projection

_ARROW_GLYPHS = tuple(map(chr, (
    0x2190, 0x2192, 0x2191, 0x2193, 0x2197, 0x203a, 0x2039,
    0x00bb, 0x00ab, 0x25b8, 0x25b6, 0x25be, 0x25bc,
)))


AS_OF = "2026-11-16"


def synthetic_snapshot():
    return {
        "schema_version": 1,
        "snapshot_id": "a" * 64,
        "generated_at": "2026-11-16T00:00:00Z",
        "as_of": AS_OF,
        "sources": {
            "tracker": {"status": "fresh", "observed_at": "2026-11-16T00:00:00Z",
                        "collected_at": "2026-11-16T00:00:00Z", "age_seconds": 0,
                        "freshness_seconds": 86400, "error_code": None},
            "queue": {"status": "stale", "observed_at": "2026-11-10T00:00:00Z",
                      "collected_at": "2026-11-16T00:00:00Z", "age_seconds": 518400,
                      "freshness_seconds": 86400, "error_code": "source_read_failed",
                      "last_success_at": "2026-11-10T00:00:00Z"},
            "events": {"status": "stale", "observed_at": "2026-10-28T00:00:00Z",
                       "collected_at": "2026-11-16T00:00:00Z", "age_seconds": 1641600,
                       "freshness_seconds": 604800, "error_code": "source_timeout"},
            "ingestion": {"status": "unavailable", "observed_at": None,
                          "collected_at": "2026-11-16T00:00:00Z", "age_seconds": None,
                          "error_code": "source_missing"},
            "snapshots": {"status": "fresh", "observed_at": "2026-11-16T00:00:00Z",
                          "age_seconds": 0, "error_code": None},
            "reviews": {"status": "fresh", "observed_at": "2026-11-16T00:00:00Z",
                        "age_seconds": 0, "error_code": None},
            "preflight": {"status": "fresh", "observed_at": "2026-11-16T00:00:00Z",
                          "age_seconds": 0, "error_code": None},
            "traces": {"status": "fresh", "observed_at": "2026-11-16T00:00:00Z",
                       "age_seconds": 0, "error_code": None},
        },
        "facts": {
            "applications": [
                {
                    "application_id": "app-alpha",
                    "row": {"company": "Acme & Co", "role": "Backend <script>role</script>",
                            "source": "Board <One>", "stage": "Interview",
                            "stage_since": "2026-11-10", "applied_date": "2026-10-20",
                            "link": "https://example.invalid/jobs/alpha"},
                    "submission_date_claims": [{"source": "tracker", "value": "2026-10-20",
                                                "invalid": False, "missing": False}],
                    "submission_moments": [], "resume_hash": "b" * 64,
                    "queue_rows": [],
                },
                {
                    "application_id": "app-beta",
                    "row": {"company": "Beta Ltd", "role": "QA Intern", "source": "Agency & Co",
                            "stage": "Tailored", "applied_date": AS_OF,
                            "link": "https://example.invalid/jobs/beta"},
                    "submission_date_claims": [{"source": "tracker", "value": AS_OF,
                                                "invalid": False, "missing": False}],
                    "submission_moments": [], "resume_hash": None,
                    "queue_rows": [],
                },
                {
                    "application_id": "app-unknown",
                    "row": {"company": "<img src=x onerror=alert(1)>",
                            "role": "Unknown role", "status": "new_status",
                            "link": "javascript:alert(1)"},
                    "submission_date_claims": [], "submission_moments": [],
                    "resume_hash": None, "queue_rows": [],
                },
            ],
            "attempts": [
                {"application_id": "app-alpha", "status": "in_progress",
                 "claimed_at": "2026-11-15T12:00:00Z"},
                {"application_id": "app-beta", "status": "queued"},
                {"application_id": None, "status": "outcome_unknown",
                 "company": "Loose attempt", "role": "No matched application",
                 "blocker_code": "submission_ambiguous"},
                {"application_id": "app-unknown", "status": "failed",
                 "blocker_code": "manual_review"},
            ],
            "application_aliases": {"app-alpha": "app-alpha", "alpha-alias": "app-alpha",
                                     "app-beta": "app-beta", "app-unknown": "app-unknown"},
            "conflicted_application_aliases": [],
            "identity_conflicts": [{"reason": "ambiguous_identity", "row_refs": []}],
            "identity_diagnostics": {"unmatched": 1},
            "events": [{"event_id": "event-alpha", "event_type": "recruiter_reply",
                        "application_id": "alpha-alias", "occurred_at": "2026-10-28T09:00:00Z",
                        "verification": "verified", "origin": "human", "raw_body": "MAIL_BODY_CANARY"}],
            "event_coverage": {"complete": False, "observed_at": "2026-10-28T00:00:00Z"},
            "event_diagnostics": {}, "quarantined_event_count": 0,
            "ingestion": {},
            "review_quality": {
                "schema_version": 1, "unique_artifact_heads": 2,
                "first_pass": {
                    "model": {"accepted": 1, "not_accepted": 0, "unknown": 1},
                    "owner": {"accepted": 1, "not_accepted": 1, "unknown": 0},
                },
                "rework_by_code": {"layout_issue": 1},
                "unknown_head_records": 1,
                "records": [
                    {"artifact_head": "c" * 64, "provenance_status": "unknown"},
                    {"artifact_head": "d" * 64, "provenance_status": "verified"},
                ],
                "interpretation": "Model and owner acceptance remain separate.",
            },
            "traces": {
                "collection": {"status": "complete"},
                "runs": [{
                    "job_id": "job-alpha", "run_id": "run-alpha",
                    "execution_result": "succeeded", "completion_status": "succeeded",
                    "business_result": "unknown", "application_join_status": "matched",
                    "artifact_join_status": "unknown", "delivery_status": "unknown",
                    "tool_trace_status": "complete", "attention_codes": ["business_result_unknown"],
                    "tool_events": [{"name": "browser.open", "started_at": "2026-11-15T09:00:00Z",
                                     "finished_at": "2026-11-15T09:00:02Z", "duration_ms": 2000,
                                     "result": "succeeded", "retry_context": "none",
                                     "raw_arguments": "OTP-123-CANARY",
                                     "raw_output": "PRIVATE_TOOL_OUTPUT_CANARY"}],
                }],
                "cost_status": "unavailable",
            },
        },
    }


def test_viewmodel_uses_shared_reports_and_snapshot_identity():
    snapshot = synthetic_snapshot()
    data = d.build_snapshot_data(snapshot, timezone_name="Asia/Singapore")
    expected_today = pipeline_health.build_report(
        snapshot, timezone_name="Asia/Singapore", weekday_goal=1,
        weekend_goal=0, ready_buffer=1, as_of=AS_OF)
    expected_funnel = funnel_report.build_report(
        snapshot, as_of=AS_OF, timezone_name="Asia/Singapore")
    assert data["snapshot_id"] == snapshot["snapshot_id"]
    assert data["compact"] == projection.format_compact(snapshot)
    assert data["today"] == expected_today
    for cohort, expected in zip(data["funnel"]["mature_cohorts"],
                                expected_funnel["mature_cohorts"]):
        for key in ("eligible_denominator", "observed_numerator", "outcome_rates",
                    "exclusions", "coverage", "event_source_status"):
            assert cohort.get(key) == expected.get(key)
    assert "grouped_observed_rates" not in data["funnel"]["mature_cohorts"][0]
    serialized = json.dumps(data)
    assert ("b" * 64) not in serialized and ("c" * 64) not in serialized


def test_age_basis_unknown_status_and_current_status_sankey():
    snapshot = synthetic_snapshot()
    data = d.build_snapshot_data(snapshot)
    cards = {card["company"]: card for card in data["applications"]}
    alpha = cards["Acme & Co"]
    beta = cards["Beta Ltd"]
    unknown = cards["<img src=x onerror=alert(1)>"]
    assert (alpha["days"], alpha["age_from"]) == (6, "stage_since")
    assert alpha["age_label"] == "6 days in interview · stage since 2026-11-10"
    assert beta["age_from"] == "applied_date"
    assert "since applied date" in beta["age_label"]
    assert unknown["status"] == "Unknown / unmatched"
    assert unknown["age_label"] == "No date recorded"
    assert unknown["link"] is None

    sankey = data["sankey"]
    by_flow = {(flow["from"], flow["to"]): flow["count"] for flow in sankey["flows"]}
    assert by_flow[("Board <One>", "Interview")] == 1
    assert by_flow[("Agency & Co", "Tailored")] == 1
    assert by_flow[("Unknown source", "Unknown / unmatched")] == 1
    assert sankey["total"] == 3

    legacy = d.build_sankey(
        [{"source": "Synthetic", "link": "https://example.invalid/orphan"}],
        {}, status_of={})
    assert legacy["flows"] == [{"from": "Other", "to": "Unknown/unmatched", "count": 1}]
    assert "Applied" not in legacy["right"]


def test_status_fallback_agrees_with_shared_reports():
    for stage, status, expected in (
        ("unknown", "applied", "Applied"),
        ("Interview", "applied", "Interview"),
        ("unknown", "unrecognized", "Unknown / unmatched"),
    ):
        snapshot = synthetic_snapshot()
        app = snapshot["facts"]["applications"][0]
        app["row"].update(stage=stage, status=status)
        data = d.build_snapshot_data(snapshot)
        card = next(row for row in data["applications"]
                    if row["company"] == "Acme & Co")
        assert card["status"] == expected
        assert any(flow["from"] == "Board <One>" and flow["to"] == expected
                   for flow in data["sankey"]["flows"])


def test_stale_blocked_and_unknown_states_remain_visible():
    data = d.build_snapshot_data(synthetic_snapshot())
    today = data["today"]
    assert today["submission_goal"]["confirmed"] == 1
    assert today["submission_goal"]["submissions"]["coverage"] == "stale"
    assert today["ready_buffer"]["queued"] == 1
    assert today["attempts"]["outcome_unknown"] == 1
    assert today["blockers"]["by_code"] == {
        "manual_review": 1, "submission_ambiguous": 1}
    sources = data["sources"]
    assert sources["queue"]["status"] == "stale"
    assert sources["queue"]["error_code"] == "source_read_failed"
    assert sources["ingestion"]["status"] == "unavailable"
    assert data["funnel"]["mature_cohorts"][0]["eligible_denominator"] == 1
    assert data["funnel"]["mature_cohorts"][0]["coverage"]["status"] == "partial"


def test_operations_run_order_detail_privacy_and_paging():
    snapshot = synthetic_snapshot()
    traces = snapshot["facts"]["traces"]
    success = traces["runs"][0]
    success["application_join_status"] = "unknown"
    success["artifact_join_status"] = "unknown"
    success["tool_events"][0]["name"] = "<script>tool</script>"
    failed = dict(success, run_id="run-failed", execution_result="failed",
                  completion_status="failed", attention_codes=["scheduler_failed"])
    incomplete = dict(success, run_id="run-incomplete", execution_result="unknown",
                      completion_status="unknown", tool_trace_status="incomplete",
                      attention_codes=["completion_unknown"])
    traces["runs"] = [success, failed, incomplete]
    data = d.build_snapshot_data(snapshot)
    listing = d.render_snapshot_html(snapshot, data=data, page="runs")
    assert listing.index("Failure") < listing.index("Incomplete / unknown") < listing.index("Successful")
    assert "run-failed" in listing and "Redacted tool details" not in listing
    assert "PRIVATE_TOOL_OUTPUT_CANARY" not in listing and "OTP-123-CANARY" not in listing

    key = d.run_detail_key(success)
    assert key == d.run_detail_key(dict(success, execution_result="failed"))
    partial = dict(success, run_id="partial", tool_trace_status="partial")
    assert d._ordered_runs([success, partial])[0] is partial
    untraced = dict(success, run_id="untraced", tool_trace_status="missing")
    assert d._run_priority(untraced) == d._run_priority(success) == 2
    untraced_snapshot = copy.deepcopy(snapshot)
    untraced_snapshot["facts"]["traces"]["runs"] = [untraced]
    untraced_rows = d.build_runs_view_model(untraced_snapshot)["rows"]
    assert untraced_rows[0]["label"] == "Successful"
    assert untraced_rows[0]["tool_trace"] == "not collected"
    session_run = dict(success, run_id=None, session_id="synthetic-session")
    session_key = d.run_detail_key(session_run)
    assert session_key and session_key != key
    assert session_key != d.run_detail_key(dict(session_run, session_id="another-session"))
    session_snapshot = copy.deepcopy(snapshot)
    session_snapshot["facts"]["traces"]["runs"] = [session_run]
    assert "Redacted tool timeline" in d.render_snapshot_html(
        session_snapshot, page="run-detail", run_key=session_key)
    session_snapshot["facts"]["traces"]["runs"].append(dict(session_run))
    assert d._run_detail(session_snapshot, session_key) == "ambiguous"
    detail = d.render_snapshot_html(snapshot, page="run-detail", run_key=key)
    assert "Redacted tool timeline" in detail
    assert "&lt;script&gt;tool&lt;/script&gt;" in detail
    assert "Duration (ms)</dt><dd>2000</dd>" in detail
    assert "Retry context</dt><dd>none</dd>" in detail
    assert "Application join</dt><dd>unknown</dd>" in detail
    for canary in ("PRIVATE_TOOL_OUTPUT_CANARY", "OTP-123-CANARY", "MAIL_BODY_CANARY"):
        assert canary not in detail

    many = [dict(success, run_id="paged-{}".format(index)) for index in range(22)]
    report = {"source": {"status": "fresh"}, "runs": many}
    first = d._render_runs(report, 1)
    second = d._render_runs(report, 2)
    assert first.count("<article class='run-card'>") == 20
    assert second.count("<article class='run-card'>") == 2
    assert "page 2 of 2" in second and "Previous page" in second
    report["runs"] = [dict(success, run_id="cap-{}".format(index)) for index in range(1001)]
    final_page = d._render_runs(report, 50)
    assert "page 50 of 50" in final_page and "?page=51" not in final_page
    assert "limited to the first 1000 prioritized runs" in final_page
    assert d.parse_runs_query("") == 1 and d.parse_runs_query("page=2") == 2
    for query in ("page=0", "page=51", "page=1&page=2", "q=private", "page=%3Cscript%3E"):
        try:
            d.parse_runs_query(query)
        except ValueError:
            pass
        else:
            raise AssertionError("Runs query was accepted: {!r}".format(query))
    assert "Run history is unverified" in d._render_runs(
        {"source": {"status": "unavailable"}, "runs": []})
    assert "No run records were observed" in d._render_runs(
        {"source": {"status": "fresh"}, "runs": []})
    assert "cannot establish whether runs occurred" in d._render_runs(
        {"source": {"status": "stale"}, "runs": []})


def test_today_prioritizes_queue_checks_and_sorts_recent_canonical_records():
    snapshot = synthetic_snapshot()
    data = d.build_snapshot_data(snapshot)
    home = d.render_snapshot_html(snapshot, data=data, page="home")
    recent = home[home.index("<section class='recent-applications'"):]
    assert "1 application needs checking" in home
    assert "Daily submission goal: 1" in home
    assert "Last recorded queue count" in home and "6d ago" in home
    checks = home.split("<section class='application-tasks'", 1)[1].split("</section>", 1)[0]
    alpha = next(row for row in data["applications"] if row["company"] == "Acme & Co")
    assert "href='/jobs/applications/{}'".format(alpha["application_key"]) in checks
    assert "View application" in checks
    assert "Stalled attempt · 1 attempt" in checks
    assert "1 queue attempt has no identified application" in home
    assert "Inspect queue records" in home and "#source-queue" in home
    assert recent.index("Beta Ltd") < recent.index("Acme &amp; Co")
    assert recent.index("Acme &amp; Co") < recent.index("&lt;img src=x")
    beta = next(row for row in data["applications"] if row["company"] == "Beta Ltd")
    assert "href='/jobs/applications/{}'".format(beta["application_key"]) in recent
    assert "Loose attempt" not in recent
    assert d._render_recent_applications([{"application_key": None}], data["sources"]) == ""
    assert d._visible_date("2026-11-23") == "23 Nov 2026"
    assert d._visible_timestamp("2026-11-22T00:14:00Z") == "22 Nov · 08:14 SGT"

    # Repeated checks for the same application remain one visible task, with
    # every attempt and both check kinds represented in its reason.
    repeated = synthetic_snapshot()
    repeated["facts"]["attempts"].extend([
        {"application_id": "app-alpha", "status": "in_progress",
         "claimed_at": "2026-11-15T13:00:00Z"},
        {"application_id": "app-alpha", "status": "outcome_unknown"},
        {"application_id": "app-beta", "status": "in_progress",
         "claimed_at": "2026-11-15T13:00:00Z"},
        {"application_id": "app-unknown", "status": "in_progress",
         "claimed_at": "2026-11-15T13:00:00Z"},
    ])
    gamma = copy.deepcopy(repeated["facts"]["applications"][2])
    gamma["application_id"] = "app-gamma"
    gamma["row"].update(company="Gamma Ltd", role="Research Intern")
    repeated["facts"]["applications"].append(gamma)
    repeated["facts"]["attempts"].append(
        {"application_id": "app-gamma", "status": "in_progress",
         "claimed_at": "2026-11-15T13:00:00Z"})
    repeated_html = d.render_snapshot_html(repeated, page="home")
    task_list = repeated_html.split("<ol class='application-task-list'", 1)[1].split("</ol>", 1)[0]
    assert task_list.count("View application") == 3
    assert task_list.count("Acme &amp; Co") == 1
    assert "Outcome unverified · 1 attempt; Stalled attempt · 2 attempts" in task_list
    assert "See 1 more application" in repeated_html

    snapshot["facts"]["attempts"][0]["claimed_at"] = snapshot["generated_at"]
    assert d.build_snapshot_data(snapshot)["queue_check_targets"]["stale_in_progress"] == []
    snapshot["facts"]["attempts"][2]["application_id"] = "app-beta"
    matched = d.render_snapshot_html(snapshot, page="home")
    assert "href='/jobs/applications/{}'".format(beta["application_key"]) in matched
    assert "1 queue attempt has no identified application" not in matched


def test_today_and_shell_json_view_models_keep_source_states_explicit():
    snapshot = synthetic_snapshot()
    data = d.build_snapshot_data(snapshot)
    today = d.build_today_view_model(data)
    shell = d.build_shell_view_model(data["sources"])

    assert today["title"] == "Today"
    assert today["tasks"]["heading"] == "Check 1 application"
    assert today["tasks"]["initial"][0]["company"] == "Acme & Co"
    assert today["tasks"]["initial"][0]["href"].startswith(
        "/jobs/applications/")
    assert today["task_data"]["rows"][0]["href"].startswith(
        "/jobs/applications/")
    assert today["tasks"]["unmatched"]["href"].startswith(
        "/jobs/system-health/#source-queue")
    assert today["stats"]["queue"]["state"] == "stale"
    assert today["stats"]["queue"]["display"].startswith("Last recorded")
    assert today["stats"]["submitted_today"]["state"] in (
        "complete", "zero", "stale", "partial", "unknown", "unavailable")
    assert today["recent"]["rows"][0]["recorded_date"].startswith("Recorded ")
    assert today["recent"]["rows"][0]["react_href"].startswith(
        "/jobs/applications/")
    assert today["recent"]["info"] == (
        "Dates are recorded application dates, not confirmed submissions.")
    assert today["classic"]["headline"]
    assert shell["sync"]["counts"]["stale"] == 2
    assert shell["sync"]["counts"]["unavailable"] == 1
    assert shell["sync"]["summary"] == "2 stale · 1 unavailable"
    assert shell["sync"]["short_summary"] == "2 stale · 1 down"
    assert shell["sync"]["sources"][0]["href"].startswith(
        "/jobs/system-health/#source-")
    assert shell["navigation"]["items"][0] == {
        "label": "Today", "href": "/jobs/", "phone_label": "Today",
        "current": True}
    assert shell["navigation"]["items"][1]["phone_label"] == "Apps"
    assert shell["navigation"]["items"][-1]["phone_label"] == "Health"
    assert shell["navigation"]["items"][1]["href"] == "/jobs/applications/"
    application_shell = d.build_shell_view_model(
        data["sources"], current_path="/jobs/applications/" + "a" * 64)
    assert application_shell["navigation"]["items"][1]["current"]


def test_unknown_only_review_history_has_no_acceptance_rate():
    snapshot = synthetic_snapshot()
    quality = snapshot["facts"]["review_quality"]
    quality["unique_artifact_heads"] = 2
    quality["first_pass"] = {
        "model": {"accepted": 0, "not_accepted": 0, "unknown": 2},
        "owner": {"accepted": 0, "not_accepted": 0, "unknown": 2},
    }
    quality["records"] = [
        {"artifact_head": "c" * 64, "model_acceptance": "unknown",
         "owner_acceptance": "unknown", "provenance_status": "unknown"},
        {"artifact_head": "d" * 64, "model_acceptance": "unknown",
         "owner_acceptance": "unknown", "provenance_status": "unknown"},
    ]
    tailoring = d.render_snapshot_html(snapshot, page="tailoring")
    quality_view = d.build_snapshot_data(snapshot)["quality"]
    assert "Review decisions are unknown for 2 of 2 CV versions." in tailoring
    assert "Mismatch comparison unavailable" in tailoring
    assert "<summary>Review counts</summary>" in tailoring
    assert "No recorded decision" in tailoring
    assert "Potential tailoring mismatches" not in tailoring
    assert "class='decision-rate'" not in tailoring
    assert "0.0%" not in tailoring
    assert quality_view["comparable_version_count"] == 0
    assert quality_view["potential_mistailor_heuristic"] == 0


def test_tailoring_mismatch_counts_only_pairs_with_two_known_decisions():
    snapshot = synthetic_snapshot()
    quality = snapshot["facts"]["review_quality"]
    quality["unique_artifact_heads"] = 4
    quality["first_pass"] = {
        "model": {"accepted": 3, "not_accepted": 0, "unknown": 1},
        "owner": {"accepted": 1, "not_accepted": 2, "unknown": 1},
    }
    quality["records"] = [
        {"artifact_head": "c" * 64, "model_acceptance": "accepted",
         "owner_acceptance": "not_accepted", "provenance_status": "verified"},
        {"artifact_head": "d" * 64, "model_acceptance": "accepted",
         "owner_acceptance": "unknown", "provenance_status": "unknown"},
        {"artifact_head": "e" * 64, "model_acceptance": "unknown",
         "owner_acceptance": "not_accepted", "provenance_status": "verified"},
        {"artifact_head": "f" * 64, "model_acceptance": "accepted",
         "owner_acceptance": "accepted", "provenance_status": "verified"},
    ]

    result = d.build_snapshot_data(snapshot)["quality"]

    assert result["comparable_version_count"] == 2
    assert result["potential_mistailor_heuristic"] == 1
    assert result["mistailor_unknown_owner"] == 1
    assert result["unknown_decision_version_count"] == 2
    assert result["first_pass"] == quality["first_pass"]


def test_legacy_review_rows_without_paired_decisions_remain_unavailable():
    snapshot = synthetic_snapshot()
    snapshot["facts"]["review_quality"]["records"] = [
        {"artifact_head": "c" * 64, "provenance_status": "verified"},
        {"artifact_head": "d" * 64, "provenance_status": "unknown"},
        {"model_acceptance": "accepted", "owner_acceptance": "not_accepted"},
    ]

    quality = d.build_snapshot_data(snapshot)["quality"]
    assert quality["comparable_version_count"] == 0
    assert quality["potential_mistailor_heuristic"] == 0

    snapshot["facts"]["review_quality"].pop("records")
    quality = d.build_snapshot_data(snapshot)["quality"]
    assert quality["evidence_available"] is False
    assert quality["comparable_version_count"] is None
    assert quality["potential_mistailor_heuristic"] is None


def test_analytics_population_counts_tracker_rows_unique_ids_unmatched_and_date_evidence():
    snapshot = synthetic_snapshot()
    snapshot["facts"]["applications"].append(
        copy.deepcopy(snapshot["facts"]["applications"][0]))
    data = d.build_snapshot_data(snapshot)

    counts = d._analytics_population_counts(data, data["analytics"]["report"])

    assert counts == {
        "application_rows": 5,
        "tracker_records": 4,
        "unmatched_queue_attempts": 1,
        "analytics_tracked": 3,
        "selected_tracked": 2,
        "all_time": False,
    }


def test_application_detail_status_map_covers_projection_and_queue_contracts():
    spec = importlib.util.spec_from_file_location(
        "test_dashboard_queue_contract", os.path.join(os.path.dirname(d.__file__), "queue.py"))
    queue_contract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(queue_contract)
    labels = d.APPLICATION_DETAIL_STATUS_LABELS
    assert {("tracker", code.casefold()) for code in projection.TRACKER_STATUS_VALUES} <= set(labels)
    assert {("queue", code) for code in queue_contract.STATUSES} <= set(labels)
    assert {("attempt_state", code) for code in projection.QUEUE_ENUMS["attempt_state"]} <= set(labels)
    label, meaning = labels[("queue", "outcome_unknown")]
    assert label == "Outcome unverified"
    assert meaning == (
        "An automated attempt started, but no confirmation was recorded, "
        "so it may or may not have been sent.")


def test_application_stage_icon_mapping_is_distinct_and_explicit():
    expected = {
        "Applied": "circle-check",
        "Interview": "users",
        "OA": "file-code",
        "Callback": "phone",
        "Accepted": "badge-check",
        "Rejected": "circle-x",
        "Failed": "triangle-alert",
        "Blocked": "octagon-pause",
        "Skipped": "skip-forward",
        "Queued": "clock",
        "In progress": "loader-circle",
        "Outcome unverified": "circle-help",
        "Unknown": "circle-dashed",
        "Found": "search",
        "Tailored": "wand-sparkles",
        "To apply": "clipboard-list",
        "Ready": "clipboard-check",
    }
    actual = {status: d._application_stage_icon(status) for status in expected}
    assert actual == expected
    assert len(set(actual.values())) == len(expected)
    assert d._application_stage_icon("unknown / unmatched") == "circle-dashed"
    assert d._application_stage_icon("Outcome unknown") == "circle-help"
    assert d._application_stage_icon("outcome_unknown") == "circle-help"


def test_application_detail_next_check_branches_and_friendly_status():
    snapshot = synthetic_snapshot()
    app = snapshot["facts"]["applications"][1]
    key = d.explorer.opaque_key(app["application_id"])
    ordinary = d._application_detail(snapshot, key)
    assert ordinary["next_check"] is None
    assert ordinary["status"] == "Tailored"
    assert "tailored; no submission is implied." in ordinary["status_meaning"]
    ordinary_html = d._render_application_detail(ordinary)
    assert "No next step recorded." in ordinary_html
    assert "Recorded date claim" in ordinary_html
    assert "Submission date " not in ordinary_html

    snapshot["facts"]["attempts"].append({
        "application_id": app["application_id"], "status": "outcome_unknown",
        "attempt_state": "outcome_unknown", "blocker_code": "submission_ambiguous"})
    unverified = d._application_detail(snapshot, key)
    assert unverified["status"] == "Outcome unverified"
    assert unverified["next_check"] == (
        "Look for a confirmation email or check the employer's portal. "
        "Record what you find outside this dashboard.")
    assert "queue's reconcile step" in unverified["next_check_info"]
    unverified_html = d._render_application_detail(unverified)
    visible = unverified_html.split("<details class='record-details'>", 1)[0]
    assert "outcome_unknown" not in visible and "submission_ambiguous" not in visible
    assert "outcome_unknown" in unverified_html.split("<details class='record-details'>", 1)[1]
    assert "System health · queue evidence" in unverified_html

    app["row"]["next_action"] = "Check the application portal"
    own_action = d._application_detail(snapshot, key)
    assert own_action["next_check"] == "Check the application portal"

    stalled_snapshot = synthetic_snapshot()
    stalled = d._application_detail(
        stalled_snapshot, d.explorer.opaque_key("app-alpha"))
    assert "recorded in-progress attempt" in stalled["next_check"]
    assert stalled["needs_queue_evidence_link"] is True


def test_application_detail_company_is_page_heading_and_missing_fields_are_safe():
    snapshot = synthetic_snapshot()
    key = d.explorer.opaque_key("app-alpha")
    rendered = d.render_snapshot_html(snapshot, page="application-detail", application_key=key)
    assert "<h1 id='page-heading'>Acme &amp; Co</h1>" in rendered
    assert rendered.count("<h1") == 1
    assert "<p class='role detail-role'>Backend &lt;script&gt;role&lt;/script&gt;</p>" in rendered
    assert "All applications</a>" in rendered
    assert "<svg aria-hidden='true' focusable='false'" in rendered
    assert rendered.index("detail-role") < rendered.index("All applications")
    assert not any(glyph in rendered for glyph in _ARROW_GLYPHS)

    missing = synthetic_snapshot()
    missing["facts"]["applications"] = [{"application_id": "missing-fields", "row": {}}]
    missing_key = d.explorer.opaque_key("missing-fields")
    missing_html = d.render_snapshot_html(
        missing, page="application-detail", application_key=missing_key)
    assert "Company unknown" in missing_html and "Role unknown" in missing_html
    assert "No next step recorded." in missing_html


def test_today_scopes_goal_confirmations_and_recent_application_dates():
    rendered = d.render_snapshot_html(synthetic_snapshot(), page="home")
    assert "reporting day: 16 Nov 2026 (Asia/Singapore)" in rendered
    assert "exact manifest confirmation for this reporting date" in rendered
    assert "Recorded application date" in rendered


def test_daily_goal_zero_is_configured_and_recent_dates_use_reporting_year():
    snapshot = synthetic_snapshot()
    snapshot["as_of"] = "2026-11-15"
    snapshot["generated_at"] = "2026-11-15T00:00:00Z"
    data = d.build_snapshot_data(snapshot)
    today = d.build_today_view_model(data)
    goal = today["stats"]["daily_goal"]
    assert data["today"]["submission_goal"]["target"] == 0
    assert goal["display"] == "0" and goal["state"] == "configured"
    assert goal["value_state"] == "known"
    assert goal["state_label"] is None
    assert "Daily submission goal: 0" in goal["info"]

    dates = d._recent_application_view_rows([
        {"application_key": "a", "company": "Current year", "role": "Role",
         "applied_date": "2026-11-23"},
        {"application_key": "b", "company": "Prior year", "role": "Role",
         "applied_date": "2025-11-23"},
    ], reporting_year=2026)
    by_company = {row["company"]: row for row in dates}
    assert by_company["Current year"]["display_date"] == "23 Nov"
    assert by_company["Prior year"]["display_date"] == "23 Nov 2025"
    assert by_company["Prior year"]["recorded_date"].startswith("Recorded ")

    data["today"]["submission_goal"]["target"] = None
    unset = d.build_today_view_model(data)["stats"]["daily_goal"]
    assert unset["display"] == "Not set" and unset["state_label"] is None
    assert unset["value_state"] == "unknown"
    assert "No daily submission goal is set" in unset["info"]


def test_today_value_states_keep_zero_stale_unknown_unavailable_and_partial_distinct():
    data = d.build_snapshot_data(synthetic_snapshot())
    data["today"]["ready_buffer"]["queued"] = 0
    data["sources"]["queue"]["status"] = "fresh"
    queue = d.build_today_view_model(data)["stats"]["queue"]
    assert (queue["display"], queue["state"], queue["value_state"]) == (
        "0", "zero", "known")

    data["sources"]["queue"]["status"] = "stale"
    queue = d.build_today_view_model(data)["stats"]["queue"]
    assert (queue["display"], queue["state"], queue["value_state"]) == (
        "Last recorded 0", "stale", "stale")

    data["confirmed_today"]["observed_totals"]["confirmed_submissions"] = 0
    with mock.patch.object(d, "_analytics_coverage", return_value="stale"):
        submitted = d.build_today_view_model(data)["stats"]["submitted_today"]
    assert submitted["display"] == "Not verified today"
    assert submitted["value_state"] == "stale"

    data["sources"]["queue"]["status"] = "unrecognised"
    queue = d.build_today_view_model(data)["stats"]["queue"]
    assert (queue["display"], queue["state"], queue["value_state"]) == (
        "Unknown", "unknown", "unknown")

    data["sources"]["queue"]["status"] = "unavailable"
    queue = d.build_today_view_model(data)["stats"]["queue"]
    assert (queue["display"], queue["state"], queue["value_state"]) == (
        "Unavailable", "unavailable", "unavailable")

    with mock.patch.object(d, "_analytics_coverage", return_value="partial"):
        data["confirmed_today"]["observed_totals"]["confirmed_submissions"] = 2
        submitted = d.build_today_view_model(data)["stats"]["submitted_today"]
    assert submitted["display"] == "At least 2"
    assert submitted["value_state"] == "partial"


def test_analytics_status_freshness_is_local_and_bars_share_one_scale():
    snapshot = synthetic_snapshot()
    snapshot["sources"]["tracker"]["status"] = "stale"
    rendered = d.render_snapshot_html(snapshot, page="analytics")
    status = rendered.split("<section class='status-summary'", 1)[1].split(
        "<section class='submission-activity'", 1)[0]
    assert "Application tracker freshness: stale" in status
    assert "Bars use one scale across all status groups." in status


def test_population_difference_note_only_appears_when_totals_differ():
    equal = {"application_rows": 3, "tracker_records": 3, "unmatched_queue_attempts": 0,
             "analytics_tracked": 3, "selected_tracked": 3}
    assert d._analytics_difference_note(equal) == ""
    differing = {"application_rows": 5, "tracker_records": 4, "unmatched_queue_attempts": 1,
                 "analytics_tracked": 3, "selected_tracked": 2}
    note = d._analytics_difference_note(differing)
    assert "5 rows" in note and "1 unmatched queue attempts" in note
    assert "3 unique tracked applications across all dates" in note
    assert "2 tracked applications with dated evidence" in note
    assert note.count(".") == 1
    assert "href='#why-counts-differ'" in note
    rendered = d.render_snapshot_html(synthetic_snapshot(), page="analytics")
    assert "id='why-counts-differ'" in rendered
    assert "openHashDisclosure" in rendered and "target.open = true" in rendered


def test_phone_tab_cue_defaults_right_and_updates_overflow_edges():
    rendered = d.render_snapshot_html(synthetic_snapshot(), page="home")
    assert "data-overflow-left='false' data-overflow-right='true'" in rendered
    assert "nav.dataset.overflowLeft = String(nav.scrollLeft > 1)" in rendered
    assert "nav.dataset.overflowRight = String(nav.scrollLeft < maxScroll - 1)" in rendered
    assert "nav.addEventListener('scroll', scheduleCue, {passive: true})" in rendered
    assert "mask-image: linear-gradient(90deg, transparent 0, #000 var(--fade-left)" in rendered
    assert ".nav[data-overflow-left='true'] { --fade-left: 28px; }" in rendered
    assert ".nav[data-overflow-right='false'] { --fade-right: 0px; }" in rendered


def test_analytics_groups_all_date_statuses_before_selected_activity():
    snapshot = synthetic_snapshot()
    snapshot["facts"]["applications"][0]["row"]["stage"] = "applied"
    snapshot["facts"]["applications"][1]["row"]["stage"] = "found"
    snapshot["facts"]["applications"][2]["row"]["stage"] = "unmapped_state"
    state = d.explorer.parse_query(
        "period=custom&start=2026-11-16&end=2026-11-16")
    rendered = d.render_snapshot_html(snapshot, page="analytics", query_state=state)

    assert rendered.index("status-summary") < rendered.index("submission-activity")
    assert "All dates · 3 unique tracked application records" in rendered
    assert "Preparation and automation" in rendered and "1 tracked application record" in rendered
    assert "Hiring status" in rendered and ">Applied</a>" in rendered
    assert "Unresolved" in rendered and "Unmapped state" in rendered
    assert "stage=Applied" in rendered and "stage=Found" in rendered
    assert "Selected dates:" in rendered and "Why counts differ" in rendered
    assert "Share</th>" not in rendered


def test_operational_application_statuses_have_their_own_group():
    rendered = d._render_status_groups({
        "applications": {"canonical_count": 10},
        "current_stage_counts": {"failed": 2, "skipped": 3, "applied": 4, "outcome_unknown": 1},
    })
    preparation = rendered.split("<h3>Preparation and automation</h3>", 1)[1].split("</section>", 1)[0]
    unresolved = rendered.split("<h3>Unresolved</h3>", 1)[1].split("</section>", 1)[0]
    assert "Failed" in preparation and "Skipped" in preparation
    assert "5 tracked application records" in preparation
    assert "Failed" not in unresolved and "Skipped" not in unresolved
    assert "Outcome unverified" in unresolved and "1 tracked application record" in unresolved
    assert "Outcome unknown" not in unresolved


def test_application_table_sorts_each_company_role_field_and_keeps_get_filters():
    snapshot = synthetic_snapshot()
    state = d.explorer.parse_query(
        "q=backend&stage=Interview&sort=role&dir=desc&view=table")
    rendered = d.render_snapshot_html(snapshot, page="applications", query_state=state)

    table_head = rendered.split(
        "<div class='data-table-wrap explorer-table'><table>", 1)[1].split(
            "</thead>", 1)[0]
    assert table_head.count("<tr>") == 1
    assert table_head.count("<th scope='col'") == 5
    assert all(label in table_head for label in ("Company", "Role", "Stage", "Source", "Recorded"))
    assert "Submitted" not in table_head
    assert "sort=applied_date" in table_head
    assert "Role, sorted descending. Activate to sort ascending." in rendered
    assert "aria-sort='descending'" in rendered and "class='sort-indicator'" in rendered
    assert not any(glyph in rendered for glyph in _ARROW_GLYPHS)
    assert "q=backend&amp;stage=Interview&amp;sort=company&amp;dir=asc&amp;page=1&amp;view=table" in rendered
    assert "q=backend&amp;stage=Interview&amp;sort=role&amp;dir=asc&amp;page=1&amp;view=table" in rendered
    assert "q=backend&amp;stage=Interview" in rendered
    assert "class='phone-cards'" in rendered
    assert "class='application-detail-cue'" in rendered

    company_state = d.explorer.parse_query(
        "q=backend&stage=Interview&sort=company&dir=asc&view=table")
    company_rendered = d.render_snapshot_html(
        snapshot, page="applications", query_state=company_state)
    assert "Company, sorted ascending. Activate to sort descending." in company_rendered
    assert "aria-sort='ascending'" in company_rendered
    assert "class='sort-indicator'" in company_rendered
    assert not any(glyph in company_rendered for glyph in _ARROW_GLYPHS)


def test_react_applications_board_reconciles_lanes_and_keeps_unknown_stages():
    from unittest.mock import patch

    snapshot = synthetic_snapshot()
    original_build = d.build_snapshot_data

    def with_unknown_stage(value):
        data = original_build(value)
        data["applications"][0]["status"] = "Legacy stage code"
        return data

    with patch.object(d, "build_snapshot_data", side_effect=with_unknown_stage):
        model = d.build_applications_view_model(
            snapshot, d.explorer.parse_query("view=board"))

    unknown = [lane for lane in model["board_lanes"]
               if lane["stage"] == "Unknown stage"]
    assert len(unknown) == 1
    assert any(row["status"] == "Legacy stage code" for row in unknown[0]["rows"])
    assert sum(lane["count"] for lane in model["board_lanes"]) == model["board_total"]
    assert model["board_stage_count_label"] == "{} stages".format(len(model["board_lanes"]))
    assert model["count_label"] == "{} tracked application records".format(
        model["board_total"])
    assert [lane["stage"] for lane in model["board_lanes"][:14]] == [
        "Applied", "Callback", "OA", "Interview", "Accepted", "Rejected",
        "Found", "Tailored", "Queued", "In progress", "Failed", "Blocked",
        "Skipped", "Outcome unverified",
    ]
    assert all(lane["icon"] == d._application_stage_icon(lane["stage"])
               for lane in model["board_lanes"])
    assert sum(lane["count"] for lane in model["board_lanes"]
               if lane["stage"] == "Unknown stage") >= 1
    assert model["recorded_date_column_label"] == "Recorded"
    assert model["recorded_date_column_info"] == (
        "Dates are recorded application dates, not confirmed submissions.")
    assert model["rows"][0]["recorded_aria_label"].startswith("Recorded ")

    grouped = d._application_board_groups([
        {"status": "Applied"},
        {"status": "Failed"},
        {"status": "Skipped"},
        {"status": "Outcome unverified"},
        {"status": "Unknown / unmatched"},
        {"status": "Legacy stage code"},
        {"status": "Unknown / unmatched",
         "attempt_summary": "Unmatched queue attempt"},
    ])
    assert "Unknown / unmatched" not in grouped
    assert [len(grouped[stage]) for stage in (
        "Applied", "Failed", "Skipped", "Outcome unverified")] == [1, 1, 1, 1]
    assert len(grouped["Unknown stage"]) == 2
    assert sum(map(len, grouped.values())) == 6
    assert d._detail_status_entry("queue", "failed")[0] == "Failed"
    assert d._detail_status_entry("queue", "in_progress")[0] == "In progress"


def test_tailoring_evidence_and_health_impact_states():
    snapshot = synthetic_snapshot()
    records = snapshot["facts"]["review_quality"]["records"]
    records[:] = [
        {"artifact_head": "c" * 64, "model_acceptance": "accepted",
         "owner_acceptance": "not_accepted", "provenance_status": "verified",
         "rework_codes": ["layout_issue"]},
        {"artifact_head": "d" * 64, "model_acceptance": "accepted",
         "owner_acceptance": "unknown", "provenance_status": "unknown",
         "rework_codes": []},
    ]
    snapshot["sources"]["preflight"]["status"] = "unavailable"
    data = d.build_snapshot_data(snapshot)
    quality = data["quality"]
    assert quality["comparable_version_count"] == 1
    assert quality["potential_mistailor_heuristic"] == 1
    assert quality["mistailor_unknown_owner"] == 1
    tailoring = d.render_snapshot_html(snapshot, data=data, page="tailoring")
    assert "Model review" in tailoring and "Your review" in tailoring
    assert "No recorded decision" in tailoring
    assert "Potential tailoring mismatches" in tailoring
    assert "not a verified tailoring defect" in tailoring
    assert "layout_issue" in tailoring
    assert ("c" * 64) not in tailoring and ("d" * 64) not in tailoring

    sources = dict(data["sources"])
    sources["events"] = dict(sources["events"], status="stale", error_code=None,
                             coverage_status="partial", coverage_reasons=["cursor_gap"])
    sources["queue"] = dict(sources["queue"], status="stale",
                            error_code="<source_failed>",
                            last_success_at="2026-11-10T00:00:00Z")
    health = d._render_sources(sources)
    assert "The latest collection failed; submission attempts and outcomes may be out of date." in health
    assert "Only part of this source was collected; recorded recruiter and interview outcomes may be incomplete." in health
    assert "Application tracker" in health and "Source identifier" in health
    assert "Next step:" in health and "<source_failed>" not in health
    assert "&lt;source_failed&gt;" in health
    assert "<details><summary>Source provenance</summary>" in health
    assert "Observed at" in health and "Age unknown" in health
    assert "Source</span><span>Freshness</span><span>Last update</span>" in health
    assert "2026-11-10T00:00:00Z" not in health.split("<details", 1)[0]


def test_react_reporting_models_keep_populations_unknowns_pairs_and_health_anchors():
    snapshot = synthetic_snapshot()
    state = d.explorer.parse_query(
        "period=custom&start=2026-11-16&end=2026-11-16")
    analytics = d.build_analytics_view_model(snapshot, state)
    assert analytics["title"] == "Analytics"
    assert analytics["activity"]["query"]["period"] == "custom"
    assert analytics["activity"]["start"] == "2026-11-16"
    assert analytics["status"]["scale_max"] == max(
        row["count"] for group in analytics["status"]["groups"]
        for row in group["rows"])
    assert "zero-based scale" in analytics["status"]["info"]
    assert analytics["why_counts_differ"]["label"] == "Why counts differ"

    quality = snapshot["facts"]["review_quality"]
    quality["first_pass"] = {
        "model": {"accepted": 0, "not_accepted": 0, "unknown": 2},
        "owner": {"accepted": 0, "not_accepted": 0, "unknown": 2},
    }
    for row in quality["records"]:
        row["model_acceptance"] = "unknown"
        row["owner_acceptance"] = "unknown"
    tailoring = d.build_tailoring_view_model(snapshot)
    assert tailoring["all_decisions_unknown"] is True
    assert tailoring["summary"] == "Model and owner decisions are unknown."
    assert tailoring["comparison"]["label"] == "Unavailable"
    assert "<" not in tailoring["summary"]

    snapshot["sources"]["traces"]["status"] = "unavailable"
    snapshot["facts"]["traces"]["runs"] = []
    runs = d.build_runs_view_model(snapshot, 1)
    assert runs["empty_label"] == "Run history is unverified."
    assert "0 runs" not in runs["empty_label"]
    assert runs["empty_href"] == "/jobs/system-health/#source-traces"
    now = d.dt.datetime(2026, 12, 2, 13, 0, tzinfo=d.dt.timezone.utc)
    traces_source = {"status": "stale", "error_code": "unsupported_version",
                     "last_success_at": "2026-11-24T07:14:36Z",
                     "quarantined_count": 3760, "age_seconds": None}
    assert d._runs_unverified_label(traces_source, now) == (
        "Run history is unverified: the installed OpenClaw version is not on the "
        "collector's supported list. Last successful collection 8d ago; "
        "3,760 records quarantined.")
    assert d._runs_unverified_label({"error_code": "<new_code>"}, now) == (
        "Run history is unverified.")
    assert d._source_age_label(traces_source, now) == "Last success 8d ago"
    assert d._source_age_label({"age_seconds": 780}, now) == "13m ago"
    assert d._source_age_label({"age_seconds": None}, now) == "Age unknown"

    health = d.build_system_health_view_model(snapshot)
    assert health["rows"][0]["state"] == "unavailable"
    queue = next(row for row in health["rows"] if row["id"] == "source-queue")
    assert queue["name"] == "Submission records"
    assert queue["state_label"] == "Stale"
    shell = d.build_shell_view_model(snapshot["sources"], "/jobs/system-health/")
    assert shell["navigation"]["items"][-1]["current"] is True
    assert shell["sync"]["sources"][0]["href"].startswith(
        "/jobs/system-health/#source-")


def test_render_escapes_html_svg_attributes_and_embedded_json():
    snapshot = synthetic_snapshot()
    snapshot["snapshot_id"] = "</script><script>alert('json-breakout')</script>"
    rendered = d.render_snapshot_html(snapshot, page="applications")
    assert "Acme &amp; Co" in rendered
    assert "Backend &lt;script&gt;role&lt;/script&gt;" in rendered
    assert "&lt;img src=x onerror=alert(1)&gt;" in rendered
    assert "Board &lt;One&gt;" in rendered
    assert "href='javascript:" not in rendered
    assert "</script><script>alert('json-breakout')" not in rendered
    assert "&lt;/script&gt;&lt;script&gt;alert(&#x27;json-breakout&#x27;)&lt;/script&gt;" in rendered
    assert "Snapshot provenance" in rendered and "Snapshot ID" in rendered
    for canary in ("MAIL_BODY_CANARY", "OTP-123-CANARY", "PRIVATE_TOOL_OUTPUT_CANARY"):
        assert canary not in rendered
    runs_page = d.render_snapshot_html(snapshot, page="runs")
    assert "OTP-123-CANARY" not in runs_page
    assert "PRIVATE_TOOL_OUTPUT_CANARY" not in runs_page
    assert "browser.open" not in runs_page
    trace_run_key = d.run_detail_key(snapshot["facts"]["traces"]["runs"][0])
    run_detail = d.render_snapshot_html(snapshot, page="run-detail",
                                        run_key=trace_run_key)
    assert "browser.open" in run_detail
    assert "OTP-123-CANARY" not in run_detail
    assert "PRIVATE_TOOL_OUTPUT_CANARY" not in run_detail
    assert "Tailoring quality" not in rendered and "Hiring funnel" not in rendered
    assert "Applications" in rendered and "Current status" not in rendered
    detail_key = d._application_rows(snapshot)[0]["application_key"]
    detail = d.render_snapshot_html(snapshot, page="application-detail",
                                    application_key=detail_key)
    assert "Current hiring stage:" in detail and "Submission evidence" in detail
    assert "not a history of stage transitions" in rendered

    safe_json = d._safe_json_response({"value": "</script><img src=x>"})
    assert "</script>" not in safe_json and "<img" not in safe_json
    assert json.loads(safe_json) == {"value": "</script><img src=x>"}


def test_stage_since_projection_allowlist_is_typed():
    row = {"company": "Synthetic", "role": "Engineer", "status": "interview",
           "stage_since": "2026-11-10"}
    cleaned, quarantined, redacted = projection._compatible_rows(
        [row], projection.TRACKER_FIELDS)
    assert cleaned[0]["stage_since"] == "2026-11-10"
    assert quarantined == redacted == 0
    cleaned, quarantined, redacted = projection._compatible_rows(
        [dict(row, stage_since="not-a-date")], projection.TRACKER_FIELDS)
    assert len(cleaned) == 1 and cleaned[0]["company"] == "Synthetic"
    assert "stage_since" not in cleaned[0]
    assert quarantined == 0 and redacted == 1
    assert d.card_age({"stage_since": "2026-11-10", "applied_date": "2026-10-01"},
                      dt.date(2026, 11, 16)) == (6, "stage_since")


def test_cli_json_and_html_use_cached_snapshot_only():
    snapshot = synthetic_snapshot()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "index.html")
        with mock.patch.object(projection, "read_snapshot", return_value=snapshot), \
                mock.patch.object(d, "build_data", side_effect=AssertionError("legacy collector ran")):
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                assert d.main(["--json", "--db", "ignored.sqlite3"]) == 0
            result = json.loads(captured.getvalue())
            assert result["snapshot_id"] == snapshot["snapshot_id"]
            assert result["today"]["submission_goal"]["confirmed"] == 1
            with contextlib.redirect_stdout(io.StringIO()):
                assert d.main(["--out", out, "--db", "ignored.sqlite3"]) == 0
        with open(out, encoding="utf-8") as stream:
            page = stream.read()
        assert "Daily submission goal" in page and "Recent applications" in page
        assert "Acme &amp; Co" in page and "Snapshot ID" in page


def test_page_routes_render_only_their_view_and_keep_non_board_pages_bounded():
    snapshot = synthetic_snapshot()
    data = d.build_snapshot_data(snapshot)
    expectations = {
        "home": ("Daily submission goal", "job-alpha"),
        "applications": ("Acme &amp; Co", "Daily submission goal"),
        "analytics": ("Eligible applications", "Acme &amp; Co"),
        "runs": ("job-alpha", "Acme &amp; Co"),
        "tailoring": ("Your review", "Acme &amp; Co"),
        "system-health": ("Source health", "Acme &amp; Co"),
    }
    for page, (present, absent) in expectations.items():
        rendered = d.render_snapshot_html(snapshot, data=data, page=page)
        assert present in rendered, page
        assert absent not in rendered, page
        assert "aria-current='page'" in rendered, page
        assert "href='#today'" not in rendered, page
    for unknown in ("", "../scripts/dashboard.py", "api/snapshot.json"):
        try:
            d.render_snapshot_html(snapshot, data=data, page=unknown)
        except ValueError:
            pass
        else:
            raise AssertionError("unknown page was rendered: {!r}".format(unknown))

    expanded = dict(data)
    expanded["applications"] = list(data["applications"]) + [
        {"company": "Application volume canary", "role": "Synthetic", "status": "Found"}
        for _index in range(500)]
    for page in ("home", "runs", "tailoring", "system-health"):
        assert d.render_snapshot_html(snapshot, data=expanded, page=page) == \
            d.render_snapshot_html(snapshot, data=data, page=page)


def test_missing_cache_renders_explicit_unavailable_state_without_paths():
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "unavailable.html")
        with mock.patch.object(projection, "read_snapshot",
                               side_effect=projection.ProjectionError("SYNTHETIC_PRIVATE_PATH")), \
                mock.patch.object(d, "build_data", side_effect=AssertionError("legacy collector ran")):
            errors = io.StringIO()
            with contextlib.redirect_stderr(errors):
                assert d.main(["--out", out]) == 0
            assert "SYNTHETIC_PRIVATE_PATH" not in errors.getvalue()
            captured = io.StringIO()
            with contextlib.redirect_stderr(io.StringIO()), \
                    contextlib.redirect_stdout(captured):
                assert d.main(["--json"]) == 2
            assert captured.getvalue() == ""
        with open(out, encoding="utf-8") as stream:
            page = stream.read()
        assert "Cached dashboard unavailable" in page
        assert "SYNTHETIC_PRIVATE_PATH" not in page


def test_non_failure_error_codes_do_not_report_collection_failed():
    snapshot = synthetic_snapshot()
    snapshot["sources"]["events"].update({
        "status": "fresh", "error_code": "partial_coverage", "coverage_status": "partial",
    })
    snapshot["sources"]["companies"] = {
        "status": "stale", "error_code": "observation_time_unknown",
        "coverage_status": "complete", "coverage_reasons": [],
        "collected_at": "2026-11-16T06:00:00Z",
        "last_success_at": "2026-11-16T06:00:00Z",
        "freshness_seconds": 86400, "record_count": 0,
        "quarantined_count": 0, "redacted_count": 0,
    }
    health = d.build_system_health_view_model(snapshot)
    by_id = {row["id"]: row for row in health["rows"]}
    assert "Only part of this source was collected" in by_id["source-events"]["impact"]
    assert "No usable cached facts" not in by_id["source-events"]["impact"]
    assert "does not record an observation time" in by_id["source-companies"]["impact"]
    assert "The latest collection failed" not in by_id["source-companies"]["impact"]


def main():
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print("  ok  {}".format(test.__name__))
    print("test_dashboard_views: all assertions passed")


if __name__ == "__main__":
    main()
