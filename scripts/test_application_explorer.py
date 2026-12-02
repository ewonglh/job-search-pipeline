"""Synthetic boundedness and query-contract checks for application explorer."""
import copy
import re
from urllib.parse import urlencode

import application_explorer as explorer
import dashboard as d
import dashboard_charts
from test_dashboard_views import synthetic_snapshot


def many_snapshot():
    snapshot = synthetic_snapshot()
    stages = explorer.STAGES
    snapshot["facts"]["applications"] = []
    for index in range(270):
        stage = stages[index % len(stages)]
        if stage == "Outcome unverified":
            stage = "outcome_unknown"
        app_id = "synthetic-application-{:03d}".format(index)
        snapshot["facts"]["applications"].append({
            "application_id": app_id,
            "row": {"company": "Company {:03d}".format(index),
                    "role": "Synthetic role", "source": "Synthetic board",
                    "stage": stage, "applied_date": "2026-11-01",
                    "link": "https://example.invalid/jobs/{}".format(index)},
            "source": "tracker", "submission_date_claims": [],
        })
    snapshot["facts"]["attempts"] = []
    snapshot["facts"]["events"] = []
    snapshot["facts"]["application_aliases"] = {}
    return snapshot


def test_search_sort_filter_and_paging_compose_for_late_records():
    snapshot = many_snapshot()
    data = d.build_snapshot_data(snapshot)
    assert len(data["applications"]) == 270
    assert all("timeline" not in row for row in data["applications"])
    state = explorer.parse_query("q=Company+269&stage=Unknown+%2F+unmatched&sort=role&dir=desc&page=9")
    matches = explorer.filtered_rows(data["applications"], state)
    assert [row["company"] for row in matches] == ["Company 269"]
    late_page = explorer.filtered_rows(data["applications"], explorer.parse_query("sort=company&page=11"))
    assert late_page[(11 - 1) * 25]["company"] == "Company 250"
    recent = explorer.filtered_rows(
        [{"company": "A", "applied_date": "2026-11-10"}, {"company": "Z", "applied_date": "2026-11-12"}],
        explorer.parse_query(""))
    assert recent[0]["company"] == "Z"
    key = matches[0]["application_key"]
    detail = d._application_detail(snapshot, key)
    assert detail["company"] == "Company 269"
    assert detail["next_check"] is None


def test_react_applications_view_model_matches_classic_rows_and_population():
    snapshot = many_snapshot()
    data = d.build_snapshot_data(snapshot)
    state = explorer.parse_query(
        "q=Company+034&stage=Found&sort=company&dir=asc&page=1&view=table")
    classic_selected, selection_note = dashboard_charts.filter_applications(
        snapshot, data["applications"], state)
    classic_rows = explorer.filtered_rows(classic_selected, state)
    view = d.build_applications_view_model(snapshot, state)
    assert selection_note is None
    assert view["total"] == len(classic_rows) == 1
    assert [row["application_key"] for row in view["rows"]] == [
        row["application_key"] for row in classic_rows]
    assert view["count_label"] == "1 application"
    assert view["filters"]["action"] == "/jobs/applications/"
    assert view["filters"]["stage_value"] == "Found"
    assert view["filters"]["sort"] == "company"
    assert view["filters"]["company_sort_aria"] == "ascending"
    assert view["filters"]["company_sort_indicator"] == "asc"
    assert view["rows"][0]["href"].startswith(
        "/jobs/applications/")

    paged = explorer.parse_query("sort=company&dir=desc&page=2")
    paged_classic, _note = dashboard_charts.filter_applications(
        snapshot, data["applications"], paged)
    paged_rows = explorer.filtered_rows(paged_classic, paged)
    paged_view = d.build_applications_view_model(snapshot, paged)
    assert paged_view["total"] == len(paged_rows)
    assert [row["application_key"] for row in paged_view["rows"]] == [
        row["application_key"] for row in paged_rows[25:50]]


def test_grouped_stage_options_count_and_filter_every_population():
    snapshot = many_snapshot()
    snapshot["facts"]["applications"].append({
        "application_id": "synthetic-unclassified",
        "row": {"company": "Company unknown", "role": "Unclassified role",
                "source": "Synthetic board", "stage": "new_unclassified"},
        "source": "tracker", "submission_date_claims": [],
    })
    snapshot["facts"]["attempts"] = [{
        "application_id": None, "status": "failed",
        "company": "Company unmatched", "role": "No tracked record",
    }]
    data = d.build_snapshot_data(snapshot)
    state = explorer.parse_query(
        "q=Company&sort=company&dir=asc&page=3&view=board")
    model = d.build_applications_view_model(snapshot, state)
    filters = model["filters"]
    assert [group["label"] for group in filters["stage_groups"]] == [
        "Hiring status", "Preparation and automation", "Unresolved"]
    assert [option["label"] for option in filters["stage_groups"][0]["options"]] == [
        "Applied", "Callback", "OA", "Interview", "Accepted", "Rejected"]
    assert [option["label"] for option in filters["stage_groups"][1]["options"]] == [
        "Found", "Tailored", "Queued", "In progress", "Failed", "Blocked", "Skipped"]
    unresolved = filters["stage_groups"][2]["options"]
    assert [option["label"] for option in unresolved] == [
        "Outcome unverified", "Unknown stage", "Unmatched queue attempts"]
    all_rows = explorer.filtered_rows(data["applications"],
                                     {**state, "stage": "all"})
    assert filters["all_stages"]["count"] == len(all_rows)
    assert filters["all_stages"]["count"] > 0
    for group in filters["stage_groups"]:
        for option in group["options"]:
            option_state = explorer.parse_query(urlencode({
                "q": "Company", "stage": option["value"], "sort": "company",
                "dir": "asc", "page": "1", "view": "table"}))
            matches = explorer.filtered_rows(data["applications"], option_state)
            assert option["count"] == len(matches), option["label"]
            assert all(explorer.matches_stage(row, option["value"])
                       for row in matches), option["label"]
            assert type(option["count"]) is int
            assert option["icon"] == d._application_stage_icon(option["label"])

    unmatched_option = unresolved[-1]
    assert unmatched_option["count"] == 1
    attempt_state = explorer.parse_query(
        "stage=unmatched_queue_attempts&view=board")
    attempt_board = d.build_applications_view_model(snapshot, attempt_state)
    assert attempt_board["count_label"] == "1 unmatched queue attempt"
    assert [lane["stage"] for lane in attempt_board["board_lanes"]] == [
        "Unmatched queue attempts"]
    assert attempt_board["board_lanes"][0]["count"] == 1


def test_stage_filter_accepts_legacy_bookmarks():
    assert explorer.parse_query("stage=applied")["stage"] == "Applied"
    assert explorer.parse_query("stage=outcome_unverified")["stage"] == (
        "Outcome unverified")
    assert explorer.parse_query(
        "stage=Unknown+%2F+unmatched")["stage"] == "all"
    assert explorer.filtered_rows(
        [{"status": "Applied"}], explorer.parse_query("stage=applied"))


def test_react_detail_restores_valid_list_query_and_rejects_external_return_path():
    snapshot = many_snapshot()
    app = snapshot["facts"]["applications"][0]
    key = explorer.opaque_key(app["application_id"])
    state = explorer.parse_query(
        "q=Company+000&sort=company&dir=desc&page=3&view=table")
    list_href = d._application_spa_href(state)
    detail = d.build_application_detail_view_model(snapshot, key, list_href)
    assert detail["back_href"].startswith("/jobs/applications/?")
    assert "q=Company+000" in detail["back_href"]
    assert "page=3" in detail["back_href"]
    assert detail["status_icon"] == d._application_stage_icon(detail["status"])
    external = d.build_application_detail_view_model(
        snapshot, key, "https://example.invalid/jobs/applications/?q=x")
    assert external["back_href"] == "/jobs/applications/"


def test_first_render_and_independent_board_lanes_are_bounded():
    snapshot = many_snapshot()
    data = d.build_snapshot_data(snapshot)
    listing = d.render_snapshot_html(snapshot, data=data, page="applications")
    # The phone card carries its own detail link in addition to the title link.
    assert len(re.findall(r"href='/jobs/applications/[0-9a-f]{64}'", listing)) == 50
    assert listing.count("Next page</a>") == 2
    state = explorer.parse_query("view=board&load_applied=20")
    board = d.render_snapshot_html(snapshot, data=data, page="applications", query_state=state)
    assert len(re.findall(r"href='/jobs/applications/[0-9a-f]{64}'", board)) == 150
    assert "No applications in this stage" not in board
    # 270 records over 14 stages leaves 20 in Applied, so it is fully loaded.
    assert "load_found=20" in board and "load_applied=30" not in board


def test_details_are_opaque_safe_and_never_choose_ambiguous_rows():
    snapshot = many_snapshot()
    app = snapshot["facts"]["applications"][0]
    key = explorer.opaque_key(app["application_id"])
    app["row"]["link"] = "javascript:alert(1)"
    detail = d._application_detail(snapshot, key)
    assert detail["link"] is None
    rendered = d.render_snapshot_html(snapshot, page="application-detail", application_key=key)
    assert "javascript:" not in rendered and app["application_id"] not in rendered
    snapshot["facts"]["applications"].append(copy.deepcopy(app))
    assert d._application_detail(snapshot, key) == "ambiguous"
    assert d._application_detail(snapshot, "f" * 64) is None


def test_malformed_or_hostile_query_inputs_are_bounded():
    for query in ("page=999999", "stage=<script>", "view=tree", "sort=__import__",
                  "q=one&q=two", "unknown=x", "page=2&", "load_applied=11",
                  "q=" + "x" * 121):
        try:
            explorer.parse_query(query)
        except ValueError:
            continue
        raise AssertionError("accepted malformed query: {!r}".format(query))
    state = explorer.parse_query("q=%3Cscript%3E%26&stage=all")
    assert state["q"] == "<script>&"


def main():
    for name, test in sorted(globals().items()):
        if name.startswith("test_"):
            test()
            print("  ok  {}".format(name))
    print("test_application_explorer: all assertions passed")


if __name__ == "__main__":
    main()
