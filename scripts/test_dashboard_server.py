#!/usr/bin/env python3
"""Loopback server route, bounds, privacy, and restart smoke tests."""
import http.client
import copy
import json
import os
import re
import socket
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen
from unittest import mock

import dashboard_server as server_module
import dashboard_charts
import projection
from test_dashboard_views import synthetic_snapshot
from test_application_explorer import many_snapshot


def start_server(port=0, db_path=None, cutover=None):
    cutover_patch = None
    if cutover is not None:
        cutover_patch = mock.patch.object(
            server_module, "REACT_JOBS_CUTOVER", cutover)
        cutover_patch.start()
    try:
        server = server_module.DashboardHTTPServer(
            (server_module.HOST, port), server_module.DashboardHandler,
            db_path=db_path)
    except BaseException:
        if cutover_patch is not None:
            cutover_patch.stop()
        raise
    server.cutover_patch = cutover_patch
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    thread.daemon = True
    thread.start()
    return server, thread


def stop_server(server, thread):
    try:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        assert not thread.is_alive(), "server thread did not stop"
    finally:
        if server.cutover_patch is not None:
            server.cutover_patch.stop()


def request(url, method="GET", headers=None):
    try:
        with urlopen(Request(url, method=method, headers=headers or {}), timeout=3) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_without_redirect(url):
    try:
        with build_opener(_NoRedirect).open(Request(url), timeout=3) as response:
            return response.status, response.headers, response.read()
    except HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def raw_request(port, data):
    connection = socket.create_connection((server_module.HOST, port), timeout=3)
    try:
        connection.sendall(data)
        return connection.recv(8192)
    finally:
        connection.close()


def test_only_exact_routes_and_methods_are_available():
    snapshot = synthetic_snapshot()
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot):
        server, thread = start_server(cutover=False)
        try:
            base = "http://{}:{}".format(server_module.HOST, server.server_address[1])
            for path in ("/", "/index.html", "/jobs", "/jobs/", "/jobs/home/"):
                status, headers, body = request(base + path)
                assert status == 200 and b"Private jobs dashboard" in body
                assert b"Daily submission goal" in body
                assert headers.get("Cache-Control") == "no-store, max-age=0"
                assert headers.get("X-Content-Type-Options") == "nosniff"
                assert headers.get("Content-Security-Policy")

            page_routes = (
                ("/jobs/applications/", b"Acme &amp; Co", b"Daily submission goal"),
                ("/jobs/analytics/", b"Eligible applications", b"Acme &amp; Co"),
                ("/jobs/runs/", b"job-alpha", b"Acme &amp; Co"),
                ("/jobs/tailoring/", b"Your review", b"Acme &amp; Co"),
                ("/jobs/system-health/", b"Source health", b"Acme &amp; Co"),
            )
            for path, present, absent in page_routes:
                status, headers, body = request(base + path)
                assert status == 200 and present in body and absent not in body, path
                assert headers.get("Cache-Control") == "no-store, max-age=0"
                assert b"aria-current='page'" in body
            status, headers, body = request(
                base + "/jobs/analytics/?period=custom&start=2026-11-01&end=2026-11-16")
            assert status == 200 and b"Selected dates: 1 Nov 2026 to 16 Nov 2026" in body
            assert b"method='get' action='/jobs/analytics/'" in body
            assert "form-action 'self'" in headers.get("Content-Security-Policy")
            status, _headers, body = request(base + "/jobs/analytics/?period=custom&start=bad")
            assert status == 400 and b"bad request" in body
            status, headers, body = request(base + "/api/snapshot.json")
            assert status == 200 and headers.get_content_type() == "application/json"
            assert json.loads(body)["snapshot_id"] == snapshot["snapshot_id"]
            assert b"no-store" in headers.get("Cache-Control").encode("ascii")
            status, _headers, body = request(base + "/jobs/api/snapshot.json")
            assert status == 200 and json.loads(body)["snapshot_id"] == snapshot["snapshot_id"]
            status, _headers, body = request(base + "/healthz")
            assert status == 200 and json.loads(body)["status"] == "degraded"

            for path in ("/private.sqlite3", "/scripts/dashboard_server.py",
                         "/api/snapshot.json?download=1", "/api%2Fsnapshot.json",
                         "/%2e%2e/private.sqlite3", "/.git/config",
                         "/jobs//applications/"):
                status, _headers, body = request(base + path)
                assert status == 404, (path, status, body)
            status, _headers, body = request(base + "/jobs/applications/?tab=all")
            assert status == 400 and body == b"bad request\n"

            connection = http.client.HTTPConnection(
                server_module.HOST, server.server_address[1], timeout=3)
            connection.request("POST", "/", body="SYNTHETIC_POST_CANARY")
            response = connection.getresponse()
            body = response.read()
            assert response.status == 405 and "GET" in response.getheader("Allow", "")
            assert b"SYNTHETIC_POST_CANARY" not in body
            connection.close()

            connection = http.client.HTTPConnection(
                server_module.HOST, server.server_address[1], timeout=3)
            connection.request("HEAD", "/")
            response = connection.getresponse()
            response.read()
            assert response.status == 405
            connection.close()
        finally:
            stop_server(server, thread)


def test_private_files_are_never_served_and_errors_are_generic():
    snapshot = synthetic_snapshot()
    with tempfile.TemporaryDirectory() as root:
        private_path = os.path.join(root, "private.sqlite3")
        with open(private_path, "w", encoding="utf-8") as stream:
            stream.write("SYNTHETIC_PRIVATE_FILE_CANARY")
        with mock.patch.object(projection, "read_snapshot", side_effect=projection.ProjectionError(
                "C:\\synthetic-private\\private.sqlite3")):
            server, thread = start_server(db_path=private_path)
            try:
                base = "http://{}:{}".format(server_module.HOST, server.server_address[1])
                status, _headers, body = request(base + "/healthz")
                assert status == 503
                assert b"C:\\synthetic-private" not in body
                assert b"private.sqlite3" not in body
                assert json.loads(body) == {"code": "snapshot_unavailable",
                                           "status": "unavailable"}
                status, _headers, body = request(base + "/private.sqlite3")
                assert status == 404 and b"SYNTHETIC_PRIVATE_FILE_CANARY" not in body
                assert b"SYNTHETIC_PRIVATE_FILE_CANARY" not in request(base + "/")[2]
            finally:
                stop_server(server, thread)


def test_loopback_only_bind_and_request_bounds():
    try:
        server_module.DashboardHTTPServer(("0.0.0.0", 0), server_module.DashboardHandler)
    except ValueError as exc:
        assert "127.0.0.1" in str(exc)
    else:
        raise AssertionError("non-loopback bind was accepted")

    with mock.patch.object(projection, "read_snapshot", return_value=synthetic_snapshot()):
        server, thread = start_server()
        try:
            port = server.server_address[1]
            too_long = b"GET /" + b"a" * (server_module.MAX_REQUEST_LINE + 10) + b" HTTP/1.1\r\nHost: local\r\n\r\n"
            response = raw_request(port, too_long)
            assert b"414" in response.split(b"\r\n", 1)[0], response[:200]

            large_header = (b"GET /healthz HTTP/1.1\r\nHost: local\r\nX-Large: "
                            + b"a" * (server_module.MAX_HEADER_BYTES + 20)
                            + b"\r\n\r\n")
            response = raw_request(port, large_header)
            assert b"431" in response.split(b"\r\n", 1)[0], response[:200]

            many_headers = (b"GET /healthz HTTP/1.1\r\nHost: local\r\n" +
                            b"".join(b"X-Test: x\r\n" for _ in range(server_module.MAX_HEADER_COUNT + 1)) +
                            b"\r\n")
            response = raw_request(port, many_headers)
            assert b"431" in response.split(b"\r\n", 1)[0], response[:200]
        finally:
            stop_server(server, thread)


def test_restart_smoke_on_same_ephemeral_loopback_port():
    snapshot = synthetic_snapshot()
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot):
        first, first_thread = start_server()
        port = first.server_address[1]
        base = "http://{}:{}/api/snapshot.json".format(server_module.HOST, port)
        status, _headers, body = request(base)
        assert status == 200 and json.loads(body)["snapshot_id"] == snapshot["snapshot_id"]
        stop_server(first, first_thread)

        second, second_thread = start_server(port=port)
        try:
            status, _headers, body = request(base)
            assert status == 200 and json.loads(body)["snapshot_id"] == snapshot["snapshot_id"]
        finally:
            stop_server(second, second_thread)


def test_application_queries_and_opaque_detail_routes():
    snapshot = many_snapshot()
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot):
        server, thread = start_server(cutover=False)
        try:
            base = "http://{}:{}".format(server_module.HOST, server.server_address[1])
            status, headers, body = request(base + "/jobs/applications/?q=Company+269&stage=Rejected")
            assert status == 200 and b"Company 269" in body and b"Company 268" not in body
            csp = headers.get("Content-Security-Policy")
            assert "form-action 'self'" in csp and "form-action 'none'" not in csp
            assert b"method='get'" in body
            assert b"No next step recorded" not in body
            status, _headers, body = request(base + "/jobs/applications/?page=999999")
            assert status == 400 and b"999999" not in body
            status, _headers, body = request(base + "/jobs/applications/?q=%3Cscript%3Ealert(1)%3C/script%3E")
            assert status == 200
            assert b"<script>alert(1)</script>" not in body
            assert b"value='&lt;script&gt;alert(1)&lt;/script&gt;'" in body
            key = server_module.explorer.opaque_key("synthetic-application-269")
            status, headers, body = request(base + "/jobs/applications/" + key)
            assert status == 200 and b"<h1 id=\'page-heading\'>Company 269</h1>" in body
            assert headers.get("Referrer-Policy") == "no-referrer"
            assert b"synthetic-application-269" not in body
            status, _headers, _body = request(base + "/jobs/applications/" + "f" * 64)
            assert status == 404
            status, _headers, _body = request(base + "/jobs/applications/not-a-key")
            assert status == 404
        finally:
            stop_server(server, thread)


def test_react_bundle_and_view_routes_are_read_only_and_csp_restricted():
    snapshot = synthetic_snapshot()
    with tempfile.TemporaryDirectory() as bundle:
        assets = os.path.join(bundle, "assets")
        os.makedirs(assets)
        with open(os.path.join(bundle, "index.html"), "w", encoding="utf-8") as handle:
            handle.write('<!doctype html><link rel="stylesheet" href="/jobs/assets/app-abcdef1234.css">')
        with open(os.path.join(assets, "app-abcdef1234.css"), "w", encoding="utf-8") as handle:
            handle.write("body{color:#000}")
        with mock.patch.object(projection, "read_snapshot", return_value=snapshot), \
                mock.patch.object(server_module, "WEB_ROOT", bundle):
            server, thread = start_server(cutover=True)
            try:
                base = "http://{}:{}".format(
                    server_module.HOST, server.server_address[1])
                status, headers, body = request(base + "/jobs/")
                assert status == 200 and b"/jobs/assets/app-abcdef1234.css" in body
                assert headers.get("Content-Security-Policy") == server_module.SPA_CSP
                assert headers.get("Cache-Control") == "no-store, max-age=0"
                status, _headers, _body = request(
                    base + "/jobs/applications/")
                assert status == 200
                status, headers, body = request(
                    base + "/jobs/assets/app-abcdef1234.css")
                assert status == 200 and body == b"body{color:#000}"
                assert headers.get("Content-Type").startswith("text/css")
                assert headers.get("Cache-Control") == (
                    "public, max-age=31536000, immutable")

                status, _headers, body = request(
                    base + "/jobs/api/view/today.json")
                today = json.loads(body)
                assert status == 200 and today["title"] == "Today"
                assert today["stats"]["queue"]["state"] == "stale"
                assert today["stats"]["queue"]["value_state"] == "stale"
                first_etag = _headers.get("ETag")
                assert first_etag and _headers.get("Last-Modified")
                assert _headers.get("Cache-Control") == "private, no-cache"
                status, conditional_headers, body = request(
                    base + "/jobs/api/view/today.json",
                    headers={"If-None-Match": first_etag})
                assert status == 304 and body == b""
                assert conditional_headers.get("ETag") == first_etag
                status, _headers, body = request(
                    base + "/jobs/api/view/shell.json")
                shell = json.loads(body)
                assert status == 200 and shell["navigation"]["items"][0]["current"]
                status, _headers, body = request(base + "/jobs/api/view/shell.json?" +
                    urlencode({"path": "/jobs/applications/"}))
                shell = json.loads(body)
                assert status == 200
                assert shell["navigation"]["items"][1]["current"]

                list_query = urlencode({"q": "Acme", "stage": "Interview",
                                        "sort": "company", "dir": "asc",
                                        "page": "1", "view": "board"})
                status, _headers, body = request(
                    base + "/jobs/api/view/applications.json?" + list_query)
                listing = json.loads(body)
                assert status == 200 and listing["title"] == "Applications"
                assert listing["total"] == len(listing["rows"])
                assert listing["filters"]["sort"] == "company"
                assert listing["filters"]["stage_value"] == "Interview"
                assert listing["view"] == "board"
                assert listing["filters"]["company_sort_aria"] == "ascending"
                assert listing["rows"][0]["href"].startswith(
                    "/jobs/applications/")
                for invalid in ("page=0", "sort=__import__", "dir=sideways",
                                "view=cards", "q=a&q=b"):
                    status, _headers, _body = request(
                        base + "/jobs/api/view/applications.json?" + invalid)
                    assert status == 400, invalid

                detail_key = server_module.explorer.opaque_key("app-alpha")
                detail_query = urlencode({
                    "key": detail_key,
                    "from": "/jobs/applications/?q=Acme&sort=company&dir=asc&page=2&view=table",
                })
                status, _headers, body = request(
                    base + "/jobs/api/view/application.json?" + detail_query)
                detail = json.loads(body)
                assert status == 200 and detail["company"] == "Acme & Co"
                assert "q=Acme" in detail["back_href"]
                assert "page=2" in detail["back_href"]
                status, _headers, _body = request(
                    base + "/jobs/api/view/application.json?key=bad")
                assert status == 400
                status, _headers, _body = request(
                    base + "/jobs/api/view/applications.json?page=0")
                assert status == 400
                status, _headers, _body = request(
                    base + "/jobs/applications/" + detail_key + "/" +
                    "?from=%2Fjobs%2Fapplications%2F%3Fq%3DAcme")
                assert status == 200
                status, _headers, _body = request(
                    base + "/jobs/applications/?view=board&q=Acme&stage=Rejected")
                assert status == 200
                run_key = server_module.dashboard.run_detail_key(
                    snapshot["facts"]["traces"]["runs"][0])
                status, headers, _body = request(
                    base + "/jobs/runs/" + run_key + "/")
                assert status == 200
                assert headers.get("Content-Security-Policy") == server_module.SPA_CSP

                status, _headers, body = request(
                    base + "/jobs/api/view/today.json", method="HEAD")
                assert status == 200 and body == b""
                status, headers, _body = request(
                    base + "/jobs/api/view/today.json", method="POST")
                assert status == 405 and headers.get("Allow") == "GET, HEAD"
                status, _headers, _body = request(base + "/jobs/unknown/")
                assert status == 404
                assert server_module._classify_web_request(
                    "/jobs/assets/../index.html") is None
                with tempfile.TemporaryDirectory() as outside:
                    secret = os.path.join(outside, "secret.js")
                    with open(secret, "w", encoding="utf-8") as handle:
                        handle.write("outside")
                    link = os.path.join(assets, "escape.js")
                    try:
                        os.symlink(secret, link)
                    except OSError:
                        pass
                    else:
                        assert server_module._bundle_file(
                            "assets/escape.js") is None
                status, headers, _body = request_without_redirect(
                    base + "/jobs/next/analytics/?x=1")
                assert status == 302 and headers.get("Location") == "/jobs/analytics/?x=1"
                status, headers, _body = request_without_redirect(
                    base + "/jobs/next/?view=board")
                assert status == 302 and headers.get("Location") == "/jobs/?view=board"
                for root in ("/", "/index.html", "/?x=1"):
                    status, headers, body = request_without_redirect(base + root)
                    assert status == 302 and headers.get("Location") == "/jobs/", root
                    assert body == b""
            finally:
                stop_server(server, thread)


def test_view_etag_and_memo_cache_follow_snapshot_identity_and_normalized_query():
    first_snapshot = synthetic_snapshot()
    next_snapshot = copy.deepcopy(first_snapshot)
    next_snapshot["snapshot_id"] = "b" * 64
    next_snapshot["generated_at"] = "2026-11-17T00:00:00Z"
    with mock.patch.object(
            projection, "read_snapshot",
            side_effect=[first_snapshot, first_snapshot, next_snapshot]), \
            mock.patch.object(server_module, "_view_cache_bucket", return_value=1):
        server, thread = start_server()
        try:
            base = "http://{}:{}".format(
                server_module.HOST, server.server_address[1])
            with mock.patch.object(
                    server_module.dashboard, "build_today_view_model",
                    wraps=server_module.dashboard.build_today_view_model) as build_today:
                first_status, first_headers, _body = request(
                    base + "/jobs/api/view/today.json")
                repeated_status, repeated_headers, _body = request(
                    base + "/jobs/api/view/today.json")
                changed_status, changed_headers, _body = request(
                    base + "/jobs/api/view/today.json")
                assert first_status == repeated_status == changed_status == 200
                assert first_headers.get("ETag") == repeated_headers.get("ETag")
                assert first_headers.get("ETag") != changed_headers.get("ETag")
                assert first_headers.get("Last-Modified") != changed_headers.get(
                    "Last-Modified")
                assert build_today.call_count == 2
        finally:
            stop_server(server, thread)

    # Ages are computed when the snapshot is read, so a new time bucket
    # rebuilds the view even when the snapshot identity is unchanged.
    with mock.patch.object(projection, "read_snapshot", return_value=first_snapshot), \
            mock.patch.object(server_module, "_view_cache_bucket",
                              side_effect=[1, 1, 2]):
        server, thread = start_server()
        try:
            base = "http://{}:{}".format(
                server_module.HOST, server.server_address[1])
            with mock.patch.object(
                    server_module.dashboard, "build_today_view_model",
                    wraps=server_module.dashboard.build_today_view_model) as build_today:
                for _ in range(3):
                    status, _headers, _body = request(
                        base + "/jobs/api/view/today.json")
                    assert status == 200
                assert build_today.call_count == 2
        finally:
            stop_server(server, thread)

    snapshot = many_snapshot()
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot), \
            mock.patch.object(server_module, "_view_cache_bucket", return_value=1):
        server, thread = start_server()
        try:
            base = "http://{}:{}".format(
                server_module.HOST, server.server_address[1])
            query_a = "q=Company+269&stage=Rejected&sort=company&dir=asc&view=table"
            query_b = "view=table&dir=asc&sort=company&stage=Rejected&q=Company+269"
            with mock.patch.object(
                    server_module.dashboard, "build_applications_view_model",
                    wraps=server_module.dashboard.build_applications_view_model) as build_list:
                status_a, _headers, _body = request(
                    base + "/jobs/api/view/applications.json?" + query_a)
                status_b, _headers, _body = request(
                    base + "/jobs/api/view/applications.json?" + query_b)
                assert status_a == status_b == 200
                assert build_list.call_count == 1
        finally:
            stop_server(server, thread)


def test_missing_react_bundle_returns_503_and_switch_restores_classic_routes():
    snapshot = synthetic_snapshot()
    with tempfile.TemporaryDirectory() as empty_bundle:
        with mock.patch.object(projection, "read_snapshot", return_value=snapshot), \
                mock.patch.object(server_module, "WEB_ROOT", empty_bundle):
            server, thread = start_server()
            try:
                base = "http://{}:{}".format(
                    server_module.HOST, server.server_address[1])
                status, headers, body = request(base + "/jobs/")
                assert status == 503 and b"temporarily unavailable" in body
                assert headers.get("Content-Security-Policy") == server_module.SPA_CSP
                with mock.patch.object(server_module, "REACT_JOBS_CUTOVER", False):
                    status, _headers, classic = request(base + "/jobs/")
                assert status == 200 and b"Private jobs dashboard" in classic
            finally:
                stop_server(server, thread)


def test_bounded_run_routes_and_sanitized_detail():
    snapshot = synthetic_snapshot()
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot):
        server, thread = start_server(cutover=False)
        try:
            base = "http://{}:{}".format(server_module.HOST, server.server_address[1])
            status, _headers, listing = request(base + "/jobs/runs/?page=1")
            assert status == 200 and b"job-alpha" in listing
            assert b"browser.open" not in listing
            assert b"PRIVATE_TOOL_OUTPUT_CANARY" not in listing
            assert b"form-action 'self'" in request(base + "/jobs/runs/")[1].get(
                "Content-Security-Policy").encode("ascii")

            for query in ("?page=0", "?page=51", "?page=1&page=2", "?q=private",
                          "?page=2"):
                status, _headers, body = request(base + "/jobs/runs/" + query)
                assert status == 400 and b"private" not in body

            run = snapshot["facts"]["traces"]["runs"][0]
            key = server_module.dashboard.run_detail_key(run)
            status, headers, detail = request(base + "/jobs/runs/" + key)
            assert status == 200 and headers.get("Referrer-Policy") == "no-referrer"
            assert b"browser.open" in detail
            assert b"PRIVATE_TOOL_OUTPUT_CANARY" not in detail
            assert b"OTP-123-CANARY" not in detail
            assert b"MAIL_BODY_CANARY" not in detail
            status, _headers, _body = request(base + "/jobs/runs/" + "f" * 64)
            assert status == 404
        finally:
            stop_server(server, thread)


def test_every_react_view_json_endpoint_returns_plain_text_and_keeps_classic_parity():
    snapshot = synthetic_snapshot()
    detail_key = server_module.explorer.opaque_key("app-alpha")
    custom = urlencode({"period": "custom", "start": "2026-11-16",
                        "end": "2026-11-16"})
    with mock.patch.object(projection, "read_snapshot", return_value=snapshot):
        server, thread = start_server()
        try:
            base = "http://{}:{}".format(server_module.HOST, server.server_address[1])
            paths = [
                "/jobs/api/view/today.json",
                "/jobs/api/view/shell.json?" + urlencode({"path": "/jobs/analytics/"}),
                "/jobs/api/view/applications.json",
                "/jobs/api/view/application.json?" + urlencode({"key": detail_key}),
                "/jobs/api/view/analytics.json?" + custom,
                "/jobs/api/view/tailoring.json",
                "/jobs/api/view/runs.json?page=1",
                "/jobs/api/view/run.json?" + urlencode({
                    "key": server_module.dashboard.run_detail_key(
                        snapshot["facts"]["traces"]["runs"][0])}),
                "/jobs/api/view/system-health.json",
            ]
            payloads = []
            for path in paths:
                status, headers, body = request(base + path)
                assert status == 200, (path, body[:200])
                assert headers.get("Content-Type", "").startswith("application/json")
                payload = json.loads(body)
                payloads.append(payload)

                def check_plain(value):
                    if isinstance(value, str):
                        assert not re.search(r"<[A-Za-z/]", value), (path, value)
                        assert "datetime=" not in value.casefold(), (path, value)
                    elif isinstance(value, dict):
                        for child in value.values():
                            check_plain(child)
                    elif isinstance(value, list):
                        for child in value:
                            check_plain(child)

                check_plain(payload)

            shell = payloads[1]
            assert shell["navigation"]["items"][2]["current"] is True
            assert shell["navigation"]["items"][2]["href"] == "/jobs/analytics/"
            analytics = payloads[4]
            expected_state = server_module.explorer.parse_query(custom)
            expected_report = dashboard_charts.build_report(
                snapshot, expected_state["period"], expected_state["start"],
                expected_state["end"])
            assert analytics["activity"]["query"]["period"] == "custom"
            expected_all_dates = dashboard_charts.build_report(
                snapshot, "alltime")
            assert analytics["status"]["overall_total"] == (
                expected_all_dates["applications"]["canonical_count"])
            assert analytics["activity"]["query"]["period"] == \
                expected_report["period"]["name"]
            assert analytics["why_counts_differ"]["label"] == "Why counts differ"
            tailoring = payloads[5]
            assert tailoring["comparison"]["available"] is False
            assert tailoring["comparison"]["label"] == "Unavailable"
            runs = payloads[6]
            classic_runs = server_module.dashboard._ordered_runs(
                snapshot["facts"]["traces"]["runs"])
            assert runs["pagination"]["total"] == len(classic_runs)
            assert runs["rows"][0]["run_id"] == classic_runs[0]["run_id"]
            run_detail = payloads[7]
            assert run_detail["state"] == "available"
            assert "PRIVATE_TOOL_OUTPUT_CANARY" not in json.dumps(run_detail)
            assert "OTP-123-CANARY" not in json.dumps(run_detail)
            health = payloads[8]
            assert health["rows"][0]["id"].startswith("source-")

            for route in ("/jobs/analytics/?" + custom,
                          "/jobs/runs/?page=1",
                          "/jobs/tailoring/",
                          "/jobs/system-health/#source-queue"):
                status, _headers, _body = request(base + route.split("#", 1)[0])
                assert status == 200, route
            status, headers, _body = request_without_redirect(
                base + "/jobs/next/analytics/?x=1")
            assert status == 302 and headers.get("Location") == "/jobs/analytics/?x=1"
            with mock.patch.object(server_module, "REACT_JOBS_CUTOVER", False):
                status, _headers, classic = request(
                    base + "/jobs/analytics/?" + custom)
                assert status == 200 and b"Submission activity" in classic
                status, _headers, classic = request(base + "/jobs/runs/?page=1")
                assert status == 200 and b"job-alpha" in classic
        finally:
            stop_server(server, thread)


def main():
    tests = [value for name, value in sorted(globals().items())
             if name.startswith("test_") and callable(value)]
    for test in tests:
        test()
        print("  ok  {}".format(test.__name__))
    print("test_dashboard_server: all assertions passed")


if __name__ == "__main__":
    main()
