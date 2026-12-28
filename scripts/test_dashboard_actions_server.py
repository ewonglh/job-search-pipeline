#!/usr/bin/env python3
"""Security and integration tests for dashboard Phase 2b opt-in actions."""
import http.client
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import dashboard_server as server_module
import projection
from jobpipe import config as jobpipe_config

LINK = "https://jobs.example.com/"
GATES = (
    "# keep this header comment\n"
    "- company_aliases: [Nested Technologies]\n"
    "  host: jobs.example.com\n"
    "  gate_until: '2099-12-31'\n"
    "  reason: >-\n"
    "    awaiting their update after the interview\n"
)


def yaml_queue(rows):
    lines = []
    for row in rows:
        for number, (key, value) in enumerate(row.items()):
            lines.append("%s %s: %s" % (
                "-" if number == 0 else " ", key, json.dumps(value)))
    return "\n".join(lines) + "\n"


class ActionServerCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jobpipe-dash-actions-")
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.home, self.bin = self.root / "home", self.root / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for name in ("gh", "git"):
            stub = self.bin / name
            stub.write_text("#!/bin/sh\nexit 0\n")
            stub.chmod(0o755)
        self.repo, self.data = self.root / "resume", self.root / "state"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "data").mkdir()
        (self.repo / "master").mkdir()
        (self.repo / "master" / "resume.tex").write_text(
            "\\documentclass{article}\n")
        self.data.mkdir()
        self.shadow_db = self.root / "shadow.sqlite3"
        self.config = self.root / "config.yaml"
        self.config.write_text(
            "github:\n  repo: example-user/resume\nrepo_dir: resume\n"
            "data_dir: state\nshadow_db: shadow.sqlite3\n")
        self.gates = self.data / "gates.yaml"
        self.queue = self.data / "queue.yaml"
        self.gates.write_text(GATES)
        for name in ("companies.yaml", "skipped.yaml", "deadlines.yaml"):
            (self.data / name).write_text("[]\n")
        (self.data / "review_state.json").write_text(
            json.dumps({"reviewed": {}}))
        (self.repo / "applications.yaml").write_text("[]\n")
        (self.repo / "data" / "postings.json").write_text("[]\n")
        for name in ("work", "outbox", "intake", "submission-snapshots",
                     "projection"):
            (self.data / name).mkdir()
        self.rows = [
            self.row(1, "blocked", attempt_id="attempt-1",
                     attempt_state="blocked",
                     blocked_notes="captcha blocked the form"),
            self.row(2, "failed", attempt_id="attempt-2",
                     attempt_state="failed",
                     failure_evidence="form submit error"),
            self.row(3, "retry_later", retry_after="2027-02-01T00:00:00Z",
                     retry_later_count="1"),
            self.row(4, "outcome_unknown", attempt_id="attempt-4",
                     attempt_state="outcome_unknown",
                     outcome_unknown_at="2027-01-05T00:00:00Z"),
            self.row(5, "in_progress", attempt_id="attempt-5",
                     attempt_state="authorized", submit_gate="durable"),
            self.row(6, "submitted", attempt_id="attempt-6",
                     attempt_state="submitted", submitted_at="2027-01-04"),
            self.row(7, "queued"),
            self.row(8, "outcome_unknown", attempt_id="attempt-8",
                     attempt_state="outcome_unknown",
                     outcome_unknown_at="2027-01-06T00:00:00Z"),
        ]
        self.write_queue(self.rows)
        loaded = jobpipe_config.load(str(self.config))
        env = {key: value for key, value in os.environ.items()
               if not key.startswith(("JOBSEARCH_", "JOBPIPE_", "NRIC_",
                                      "ORCA_"))}
        env.update(loaded.env())
        env.update({
            "HOME": str(self.home),
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "JOBPIPE_CONFIG": str(self.config),
            "PYTHONPATH": str(ROOT),
        })
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        proc = subprocess.run(
            [sys.executable, "-m", "jobpipe", "import-legacy",
             "--config", str(self.config)],
            cwd=str(self.root), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(self.shadow_db.is_file())
        self.projection_db = self.root / "projection.sqlite3"
        published = projection.collect_projection(
            db_path=str(self.projection_db), repo=str(self.repo),
            tracker=str(self.repo / "applications.yaml"), queue=str(self.queue),
            ledger=str(self.data / "recruitment_events.json"),
            ingestion=str(self.data / "email_ingest_state.json"),
            snapshot_root=str(self.data / "submission-snapshots"),
            review_state=str(self.data / "review_state.json"),
            preflight_state=str(self.data / "preflight_records.json"),
            intake_dir=str(self.data / "intake"))
        self.assertTrue(published["published"])

    def row(self, pr, status, **extra):
        row = {
            "company": "Example %d" % pr, "role": "Intern", "source": "board",
            "link": LINK + str(pr),
            "variant": "variants/ex-%d/resume.tex" % pr,
            "pr_number": pr,
            "pr": "https://github.com/example/resume/pull/%d" % pr,
            "enqueued_at": "2027-01-01T00:00:%02dZ" % pr,
            "status": status, "notes": "seed note %d" % pr,
        }
        row.update(extra)
        return row

    def write_queue(self, rows):
        self.queue.write_text(yaml_queue(rows))

    def queue_rows(self):
        proc = subprocess.run(
            [sys.executable, os.path.join(str(ROOT), "scripts", "queue.py"),
             "list", "--queue", str(self.queue), "--json"],
            cwd=str(self.root), capture_output=True, text=True, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return {row["pr_number"]: row for row in json.loads(proc.stdout)}

    def start_server(self, actions_enabled=False):
        server = server_module.DashboardHTTPServer(
            (server_module.HOST, 0), server_module.DashboardHandler,
            db_path=str(self.projection_db),
            actions_enabled=actions_enabled, config_path=str(self.config))
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.daemon = True
        thread.start()

        def stop():
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            self.assertFalse(thread.is_alive())
        self.addCleanup(stop)
        self.server = server
        self.port = server.server_address[1]
        return server

    def raw_request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection(
            server_module.HOST, self.port, timeout=20)
        try:
            conn.request(method, path, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            headers_out = {}
            for name, value in response.getheaders():
                headers_out[name.lower()] = value
            return response.status, headers_out, data
        finally:
            conn.close()

    def csrf(self):
        status, headers, body = self.raw_request("GET", "/jobs/api/v1/csrf")
        self.assertEqual(status, 200, body)
        payload = json.loads(body)
        cookie = headers.get("set-cookie", "").split(";", 1)[0]
        self.assertTrue(cookie.startswith("jobpipe_csrf="))
        return payload["csrf_token"], cookie

    def post(self, path, payload=None, key="key-1", token=None, cookie=None,
             headers=None, content_type="application/json", body=None):
        if token is None or cookie is None:
            token, cookie = self.csrf()
        request_headers = {
            "Content-Type": content_type,
            "X-CSRF-Token": token,
            "Cookie": cookie,
            "Idempotency-Key": key,
        }
        if headers:
            request_headers.update(headers)
        if body is None:
            body = json.dumps(payload if payload is not None else {})
        if isinstance(body, str):
            body = body.encode("utf-8")
        return self.raw_request(
            "POST", path, body=body, headers=request_headers)

    def audit_entries(self):
        path = self.data / "actions.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text().splitlines()
                if line.strip()]

    def test_default_server_without_flag_rejects_every_mutation(self):
        self.start_server(actions_enabled=False)
        status, headers, body = self.raw_request("GET", "/jobs/api/v1/meta")
        self.assertEqual(status, 200)
        meta = json.loads(body)
        self.assertFalse(meta["actions_enabled"])
        self.assertEqual(
            set(meta["capabilities"]),
            {"drop", "retry", "reconcile", "hold", "unhold", "run",
             "approve_merge"})
        self.assertTrue(all(value is False
                            for value in meta["capabilities"].values()))
        self.assertEqual(
            self.raw_request("GET", "/jobs/api/v1/csrf")[0], 404)
        paths = (
            "/jobs/api/v1/applications/1/drop",
            "/jobs/api/v1/applications/1/retry",
            "/jobs/api/v1/applications/1/reconcile",
            "/jobs/api/v1/companies/hold",
            "/jobs/api/v1/companies/unhold",
            "/jobs/api/v1/pipeline/run",
            "/jobs/api/v1/pipeline/pause",
            "/jobs/api/v1/pipeline/resume",
        )
        token, cookie = "token", "jobpipe_csrf=token"
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            for path in paths:
                if method == "POST":
                    status, headers, body = self.post(
                        path, {"note": "x"}, token=token, cookie=cookie)
                else:
                    status, headers, body = self.raw_request(
                        method, path, body=b"SYNTHETIC_CANARY",
                        headers={"Content-Type": "application/json"})
                self.assertEqual(status, 405, (method, path))
                self.assertIn("GET", headers.get("allow", ""))
                self.assertNotIn(b"SYNTHETIC_CANARY", body)
        self.assertFalse((self.data / "actions.jsonl").exists())
        with self.assertRaises(ValueError):
            server_module.DashboardHTTPServer(
                ("0.0.0.0", 0), server_module.DashboardHandler)

    def test_enabled_meta_csrf_cookie_capabilities_and_no_pause(self):
        self.start_server(actions_enabled=True)
        status, headers, body = self.raw_request(
            "GET", "/jobs/api/v1/csrf")
        self.assertEqual(status, 200)
        payload = json.loads(body)
        token = payload["csrf_token"]
        set_cookie = headers.get("set-cookie", "")
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Strict", set_cookie)
        self.assertIn("Path=/jobs/", set_cookie)
        self.assertIn("jobpipe_csrf=" + token, set_cookie)
        self.assertEqual(headers.get("cache-control"), "no-store, max-age=0")

        status, headers, body = self.raw_request("GET", "/jobs/api/v1/meta")
        self.assertEqual(status, 200)
        meta = json.loads(body)
        self.assertTrue(meta["actions_enabled"])
        self.assertEqual(meta["csrf_token"], token)
        self.assertIn("HttpOnly", headers.get("set-cookie", ""))
        self.assertEqual(
            set(meta["capabilities"]),
            {"drop", "retry", "reconcile", "hold", "unhold", "run",
             "approve_merge"})
        for key in ("drop", "retry", "reconcile", "hold", "unhold", "run"):
            self.assertTrue(meta["capabilities"][key], key)
        self.assertFalse(meta["capabilities"]["approve_merge"])
        self.assertNotIn("pause", meta["capabilities"])
        self.assertNotIn("resume", meta["capabilities"])

        for path in ("/jobs/api/v1/pipeline/pause",
                     "/jobs/api/v1/pipeline/resume"):
            status, headers, body = self.post(path, {}, key="no-pause")
            self.assertEqual(status, 404, path)
            self.assertEqual(json.loads(body)["code"], "not_found")
        for method in ("PUT", "PATCH", "DELETE", "OPTIONS"):
            status, headers, _body = self.raw_request(
                method, "/jobs/api/v1/applications/1/drop", body=b"{}")
            self.assertEqual(status, 405, method)

    def test_security_rejections_and_audit_hygiene(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        path = "/jobs/api/v1/applications/1/drop"
        body = json.dumps({"note": "not a fit"}).encode("utf-8")

        status, _headers, data = self.raw_request(
            "POST", path, body=body,
            headers={"Content-Type": "application/json",
                     "Idempotency-Key": "no-csrf"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["code"], "csrf_failed")

        status, _headers, data = self.post(
            path, {"note": "not a fit"}, key="bad-csrf",
            token="wrong", cookie=cookie)
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["code"], "csrf_failed")

        status, _headers, data = self.post(
            path, {"note": "not a fit"}, key="bad-cookie",
            token=token, cookie="jobpipe_csrf=wrong")
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["code"], "csrf_failed")

        status, _headers, data = self.post(
            path, {"note": "not a fit"}, key="cross-origin",
            headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["code"], "forbidden_origin")

        status, _headers, data = self.post(
            path, {"note": "not a fit"}, key="cross-site",
            headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        self.assertEqual(json.loads(data)["code"], "forbidden_origin")

        status, _headers, data = self.post(
            path, None, key="same-origin",
            headers={"Origin": "http://127.0.0.1:%d" % self.port,
                     "Sec-Fetch-Site": "same-origin"},
            body=b"{}")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["code"], "validation_failed")

        status, _headers, data = self.post(
            path, {"note": "not a fit"}, key="wrong-type",
            content_type="text/plain")
        self.assertEqual(status, 415)
        self.assertEqual(json.loads(data)["code"], "unsupported_media_type")

        oversized = json.dumps(
            {"note": "x" * (server_module.dashboard_actions.MAX_BODY_BYTES + 10)}
        ).encode("utf-8")
        status, _headers, data = self.post(
            path, None, key="too-big", body=oversized)
        self.assertEqual(status, 413)
        self.assertEqual(json.loads(data)["code"], "payload_too_large")

        status, _headers, data = self.raw_request(
            "POST", path, body=body,
            headers={"Content-Type": "application/json",
                     "X-CSRF-Token": token, "Cookie": cookie})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["code"], "idempotency_key_required")

        status, _headers, data = self.post(
            path, None, key="bad-json", body=b"{not json")
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["code"], "validation_failed")

        status, _headers, data = self.post(
            path, {"note": "x", "extra": 1}, key="extra-field",
            headers={"Tailscale-User-Login": "owner@example.com"})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(data)["code"], "validation_failed")

        self.assertEqual(self.queue_rows()[1]["status"], "blocked")
        entries = self.audit_entries()
        self.assertTrue(entries)
        for entry in entries:
            self.assertFalse(entry["ok"])
            self.assertTrue(entry["error_code"])
            self.assertRegex(
                entry["timestamp"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
            self.assertNotIn(token, json.dumps(entry))
            self.assertNotIn(cookie, json.dumps(entry))
        self.assertTrue(any(entry["actor"] == "owner@example.com"
                            for entry in entries))
        self.assertTrue(any(entry["error_code"] == "csrf_failed"
                            for entry in entries))

    def test_host_origin_allowlist_rejects_spoofed_host_and_malformed_ports(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        path = "/jobs/api/v1/applications/1/drop"
        before = self.queue_rows()
        status, _headers, data = self.post(
            path, {"note": "spoofed host"}, key="spoof-host",
            token=token, cookie=cookie,
            headers={"Host": "evil.example",
                     "Origin": "https://evil.example"})
        self.assertEqual(status, 403, data)
        self.assertEqual(json.loads(data)["code"], "forbidden_origin")
        self.assertEqual(self.queue_rows(), before)
        self.assertFalse((self.data / "actions.jsonl").exists())

        for host, origin in (
                ("127.0.0.1:notaport", "http://127.0.0.1:notaport"),
                ("127.0.0.1:8765", "http://127.0.0.1:99999"),
                ("127.0.0.1:8765", "http://127.0.0.1:"),
                ("[::1]:bad", "http://[::1]:bad")):
            with self.subTest(host=host, origin=origin):
                status, _headers, data = self.post(
                    path, {"note": "bad port"}, key="bad-port",
                    token=token, cookie=cookie,
                    headers={"Host": host, "Origin": origin})
                self.assertEqual(status, 403, data)
                self.assertEqual(json.loads(data)["code"], "forbidden_origin")
        self.assertEqual(self.queue_rows(), before)
        self.assertFalse((self.data / "actions.jsonl").exists())

        self.config.write_text(
            self.config.read_text()
            + "dashboard:\n  allowed_hosts: [dash.example]\n"
            + "  allowed_origins: [https://dash.example]\n")
        status, _headers, data = self.post(
            path, {}, key="configured-origin",
            token=token, cookie=cookie,
            headers={"Host": "dash.example",
                     "Origin": "https://dash.example"})
        self.assertEqual(status, 400, data)
        self.assertEqual(json.loads(data)["code"], "validation_failed")

    def test_idempotency_body_conflict_and_invalid_body_retry(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        path = "/jobs/api/v1/applications/1/drop"
        status, _headers, data = self.post(
            path, {"note": ""}, key="invalid-retry",
            token=token, cookie=cookie)
        self.assertEqual(status, 400, data)
        self.assertEqual(json.loads(data)["code"], "validation_failed")
        self.assertEqual(self.queue_rows()[1]["status"], "blocked")

        status, _headers, first = self.post(
            path, {"note": "valid after invalid"}, key="invalid-retry",
            token=token, cookie=cookie)
        self.assertEqual(status, 200, first)
        self.assertEqual(self.queue_rows()[1]["status"], "skipped")

        status, _headers, data = self.post(
            path, {"note": "different body"}, key="invalid-retry",
            token=token, cookie=cookie)
        self.assertEqual(status, 409, data)
        self.assertEqual(json.loads(data)["code"], "idempotency_conflict")
        self.assertEqual(self.queue_rows()[1]["status"], "skipped")
        self.assertEqual(self.queue_rows()[1]["skip_note"],
                         "valid after invalid")

        status, headers, replay = self.post(
            path, {"note": "valid after invalid"}, key="invalid-retry",
            token=token, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertEqual(replay, first)
        self.assertEqual(headers.get("idempotency-replayed"), "true")

        invalid_body_path = "/jobs/api/v1/applications/3/retry"
        status, _headers, data = self.post(
            invalid_body_path, {"extra": "not allowed"}, key="retry-key",
            token=token, cookie=cookie)
        self.assertEqual(status, 400, data)
        status, _headers, data = self.post(
            invalid_body_path, {"note": "retry now"}, key="retry-key",
            token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(self.queue_rows()[3]["status"], "queued")

    def test_csrf_cookie_secure_flag_behind_https_proxy(self):
        self.start_server(actions_enabled=True)
        status, headers, body = self.raw_request(
            "GET", "/jobs/api/v1/csrf",
            headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(status, 200, body)
        set_cookie = headers.get("set-cookie", "")
        self.assertIn("Secure", [part.strip() for part in set_cookie.split(";")])
        status, headers, body = self.raw_request(
            "GET", "/jobs/api/v1/meta",
            headers={"X-Forwarded-Proto": "https"})
        self.assertEqual(status, 200, body)
        self.assertIn("Secure", [part.strip() for part in headers.get("set-cookie", "").split(";")])
        status, headers, body = self.raw_request("GET", "/jobs/api/v1/csrf")
        self.assertEqual(status, 200, body)
        self.assertNotIn("Secure", [part.strip() for part in headers.get("set-cookie", "").split(";")])

    def test_bad_unauthenticated_requests_do_not_exhaust_rate_limit(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        path = "/jobs/api/v1/applications/1/drop"
        with mock.patch.object(
                server_module.dashboard_actions, "MUTATION_RATE_LIMIT", 2):
            for index in range(5):
                status, _headers, data = self.post(
                    path, {"note": "bad csrf"}, key="bad-%d" % index,
                    token="wrong", cookie=cookie)
                self.assertEqual(status, 403, data)
            status, _headers, data = self.post(
                path, {"note": ""}, key="count-1",
                token=token, cookie=cookie)
            self.assertEqual(status, 400, data)
            status, _headers, data = self.post(
                path, {"note": ""}, key="count-2",
                token=token, cookie=cookie)
            self.assertEqual(status, 400, data)
            status, _headers, data = self.post(
                path, {"note": ""}, key="count-3",
                token=token, cookie=cookie)
            self.assertEqual(status, 429, data)
            self.assertEqual(json.loads(data)["code"], "rate_limited")


    def test_drop_retry_reconcile_end_to_end_idempotency_and_conflicts(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        actor = {"Tailscale-User-Login": "owner@example.com"}
        origin = {"Origin": "http://127.0.0.1:%d" % self.port}

        status, headers, data = self.post(
            "/jobs/api/v1/applications/1/drop",
            {"note": "no longer interested"}, key="drop-1",
            token=token, cookie=cookie, headers={**actor, **origin})
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["action"], "drop")
        self.assertEqual(payload["item"]["status"], "skipped")
        self.assertEqual(payload["item"]["skip_note"], "no longer interested")
        self.assertEqual(self.queue_rows()[1]["status"], "skipped")

        status2, headers2, data2 = self.post(
            "/jobs/api/v1/applications/1/drop",
            {"note": "no longer interested"}, key="drop-1",
            token=token, cookie=cookie, headers={**actor, **origin})
        self.assertEqual(status2, 200)
        self.assertEqual(data2, data)
        self.assertEqual(headers2.get("idempotency-replayed"), "true")
        drop_logs = [entry for entry in self.audit_entries()
                     if entry["idempotency_key"] == "drop-1"]
        self.assertEqual(len(drop_logs), 1)
        self.assertEqual(drop_logs[0]["actor"], "owner@example.com")
        self.assertEqual(drop_logs[0]["target"], "1")
        self.assertTrue(drop_logs[0]["ok"])

        status, _headers, data = self.post(
            "/jobs/api/v1/applications/2/retry",
            {"note": "retry after fixing the form"}, key="retry-2",
            token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["item"]["status"], "queued")
        self.assertEqual(payload["item"]["retry_note"],
                         "retry after fixing the form")
        self.assertEqual(self.queue_rows()[2]["status"], "queued")

        status, _headers, data = self.post(
            "/jobs/api/v1/applications/4/reconcile",
            {"outcome": "not_sent",
             "note": "not submitted; employer portal shows a draft"},
            key="reconcile-4", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["status"], "queued")
        self.assertEqual(self.queue_rows()[4]["status"], "queued")

        status, _headers, data = self.post(
            "/jobs/api/v1/applications/8/reconcile",
            {"outcome": "sent",
             "note": "employer portal shows submitted confirmation 12345"},
            key="reconcile-8", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["status"], "submitted")
        self.assertEqual(self.queue_rows()[8]["status"], "submitted")

        cases = [
            ("/jobs/api/v1/applications/6/retry", {"note": "x"},
             "invalid", "invalid_transition", 409),
            ("/jobs/api/v1/applications/5/drop", {"note": "x"},
             "in-progress", "invalid_transition", 409),
            ("/jobs/api/v1/applications/1/retry", {"note": "x"},
             "dropped", "invalid_transition", 409),
            ("/jobs/api/v1/applications/99/retry", {"note": "x"},
             "missing", "not_found", 404),
            ("/jobs/api/v1/applications/1/drop", {},
             "no-note", "validation_failed", 400),
            ("/jobs/api/v1/applications/8/reconcile",
             {"outcome": "maybe"}, "bad-outcome", "validation_failed", 400),
        ]
        for path, body, key, code, expected_status in cases:
            with self.subTest(key=key):
                status, _headers, data = self.post(
                    path, body, key=key, token=token, cookie=cookie)
                self.assertEqual(status, expected_status, data)
                self.assertEqual(json.loads(data)["code"], code)

        with sqlite3.connect(self.shadow_db) as conn:
            mirrored = {
                row[0]: row[1] for row in conn.execute(
                    "SELECT pr_number, state FROM applications "
                    "WHERE pr_number IN (1, 2, 4, 8)")
            }
        self.assertEqual(mirrored, {
            1: "skipped", 2: "queued", 4: "queued", 8: "submitted"})

    def test_drop_and_retry_refresh_views_after_mutation(self):
        server = self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        status, _headers, first_body = self.raw_request(
            "GET", "/jobs/api/v1/needs-you")
        self.assertEqual(status, 200, first_body)
        first = json.loads(first_body)
        self.assertEqual(first["total"], 5)
        by_company = {item["company"]: item for item in first["items"]}
        self.assertTrue(
            {"Example 1", "Example 2", "Example 4", "Example 8"}.issubset(by_company))
        key1 = by_company["Example 1"]["application_key"]
        key2 = by_company["Example 2"]["application_key"]
        key4 = by_company["Example 4"]["application_key"]

        status, _headers, body = self.raw_request(
            "GET", "/jobs/api/v1/applications/%s" % key1)
        self.assertEqual(status, 200, body)
        detail1 = json.loads(body)
        self.assertEqual(detail1["pr_number"], 1)
        self.assertEqual(detail1["advanced"]["queue_rows"][0]["status"], "blocked")
        self.assertTrue(server.view_cache)

        status, _headers, drop_body = self.post(
            "/jobs/api/v1/applications/1/drop",
            {"note": "no longer interested"}, key="refresh-drop-1",
            token=token, cookie=cookie)
        self.assertEqual(status, 200, drop_body)
        self.assertEqual(self.queue_rows()[1]["status"], "skipped")
        self.assertEqual(server.view_cache, {})

        status, _headers, second_body = self.raw_request(
            "GET", "/jobs/api/v1/needs-you")
        self.assertEqual(status, 200, second_body)
        second = json.loads(second_body)
        self.assertEqual(second["total"], 4)
        self.assertNotIn(
            "Example 1", {item["company"] for item in second["items"]})
        status, _headers, body = self.raw_request(
            "GET", "/jobs/api/v1/applications/%s" % key1)
        self.assertEqual(status, 200, body)
        detail1 = json.loads(body)
        self.assertEqual(detail1["advanced"]["queue_rows"][0]["status"], "skipped")
        self.assertEqual(detail1["advanced"]["queue_rows"][0]["attempt_state"], "skipped")

        status, _headers, retry_body = self.post(
            "/jobs/api/v1/applications/2/retry",
            {"note": "fixed the form"}, key="refresh-retry-2",
            token=token, cookie=cookie)
        self.assertEqual(status, 200, retry_body)
        self.assertEqual(self.queue_rows()[2]["status"], "queued")
        self.assertEqual(server.view_cache, {})
        status, _headers, third_body = self.raw_request(
            "GET", "/jobs/api/v1/needs-you")
        self.assertEqual(status, 200, third_body)
        third = json.loads(third_body)
        self.assertEqual(third["total"], 3)
        self.assertNotIn(
            "Example 2", {item["company"] for item in third["items"]})
        status, _headers, body = self.raw_request(
            "GET", "/jobs/api/v1/applications/%s" % key2)
        self.assertEqual(status, 200, body)
        detail2 = json.loads(body)
        self.assertEqual(detail2["advanced"]["queue_rows"][0]["status"], "queued")

        status, _headers, reconcile_body = self.post(
            "/jobs/api/v1/applications/4/reconcile",
            {"outcome": "not_sent",
             "note": "not submitted; employer portal shows a draft"},
            key="refresh-reconcile-4", token=token, cookie=cookie)
        self.assertEqual(status, 200, reconcile_body)
        self.assertEqual(self.queue_rows()[4]["status"], "queued")
        status, _headers, fourth_body = self.raw_request(
            "GET", "/jobs/api/v1/needs-you")
        self.assertEqual(status, 200, fourth_body)
        fourth = json.loads(fourth_body)
        self.assertEqual(fourth["total"], 2)
        self.assertNotIn(
            "Example 4", {item["company"] for item in fourth["items"]})
        status, _headers, body = self.raw_request(
            "GET", "/jobs/api/v1/applications/%s" % key4)
        self.assertEqual(status, 200, body)
        detail4 = json.loads(body)
        self.assertEqual(detail4["advanced"]["queue_rows"][0]["status"], "queued")
        self.assertNotEqual(
            detail4["advanced"]["queue_rows"][0]["attempt_state"], "outcome_unknown")

        # The committed snapshot itself stays static; only the read overlay moves.
        committed = projection.read_snapshot(str(self.projection_db))
        statuses = {
            attempt.get("pr_number"): attempt.get("status")
            for attempt in committed["facts"]["attempts"]
        }
        self.assertEqual(statuses[1], "blocked")
        self.assertEqual(statuses[2], "failed")
        self.assertEqual(statuses[4], "outcome_unknown")

    def test_hold_unhold_end_to_end_and_policy_sync(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        status, _headers, data = self.post(
            "/jobs/api/v1/companies/hold",
            {"company": "TikTok", "until": "2027-01-01",
             "reason": "campus cap until January"},
            key="hold-tiktok", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["action"], "hold")
        self.assertEqual(payload["company"], "TikTok")
        self.assertEqual(payload["until"], "2027-01-01")
        self.assertIn("TikTok", self.gates.read_text())
        self.assertIn("campus cap until January", self.gates.read_text())
        self.assertTrue(payload["policy"])

        with sqlite3.connect(self.shadow_db) as conn:
            row = conn.execute(
                "SELECT action, hold_until, active FROM policy "
                "WHERE match_pattern = ?", ("company:tiktok",)).fetchone()
        self.assertEqual(row[:2], ("hold", "2027-01-01"))
        self.assertEqual(row[2], 1)

        status, _headers, data = self.post(
            "/jobs/api/v1/companies/unhold", {"company": "TikTok"},
            key="unhold-tiktok", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertEqual(payload["removed"], 1)
        self.assertNotIn("TikTok", self.gates.read_text())
        self.assertIn("Nested Technologies", self.gates.read_text())

        status, _headers, data = self.post(
            "/jobs/api/v1/companies/unhold", {"company": "TikTok"},
            key="unhold-missing", token=token, cookie=cookie)
        self.assertEqual(status, 404, data)
        status, _headers, data = self.post(
            "/jobs/api/v1/companies/hold",
            {"company": "Acme", "until": "2027-13-40"},
            key="bad-until", token=token, cookie=cookie)
        self.assertEqual(status, 400, data)
        self.assertEqual(json.loads(data)["code"], "invalid_argument")

        actions = [entry for entry in self.audit_entries()
                   if entry["action"] in ("hold", "unhold")]
        self.assertTrue(any(entry["action"] == "hold" and
                            entry["target"] == "TikTok" and entry["ok"]
                            for entry in actions))

    def test_run_lane_allowlist_and_auto_merge_contract(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        status, _headers, data = self.post(
            "/jobs/api/v1/pipeline/run", {"lane": "shadow-diff"},
            key="run-shadow", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        payload = json.loads(data)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["lane"], "shadow-diff")
        self.assertEqual(payload["returncode"], 0)

        status, _headers, data = self.post(
            "/jobs/api/v1/pipeline/run", {"lane": "rm -rf /"},
            key="run-bad", token=token, cookie=cookie)
        self.assertEqual(status, 400, data)
        self.assertEqual(json.loads(data)["code"], "validation_failed")

        status, _headers, data = self.post(
            "/jobs/api/v1/pipeline/run",
            {"lane": "rank", "apply": True},
            key="run-apply-wrong", token=token, cookie=cookie)
        self.assertEqual(status, 400, data)
        self.assertEqual(json.loads(data)["code"], "invalid_argument")

        status, _headers, data = self.post(
            "/jobs/api/v1/pipeline/run",
            {"lane": "automerge", "apply": True},
            key="run-apply-disabled", token=token, cookie=cookie)
        self.assertEqual(status, 409, data)
        self.assertEqual(json.loads(data)["code"], "auto_merge_disabled")

        self.config.write_text(
            self.config.read_text() + "auto_merge: true\n")
        status, _headers, data = self.raw_request(
            "GET", "/jobs/api/v1/meta")
        meta = json.loads(data)
        self.assertTrue(meta["capabilities"]["approve_merge"])

        with mock.patch(
                "jobpipe.control.run_lane_command",
                return_value={"ok": True, "lane": "automerge",
                              "apply": True, "returncode": 0}) as run_mock:
            status, _headers, data = self.post(
                "/jobs/api/v1/pipeline/run",
                {"lane": "automerge", "apply": True},
                key="run-apply-enabled", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertTrue(json.loads(data)["ok"])
        self.assertEqual(run_mock.call_args[0][1], "automerge")
        self.assertIs(run_mock.call_args[0][2], True)

    def test_concurrent_same_target_gets_409_and_audit_activity(self):
        self.start_server(actions_enabled=True)
        token, cookie = self.csrf()
        import jobpipe.control as control_module
        started = threading.Event()
        release = threading.Event()

        def slow_retry(config, pr, note=""):
            started.set()
            release.wait(5)
            return {"pr_number": pr, "status": "queued"}

        first = {}
        with mock.patch.object(control_module, "retry",
                               side_effect=slow_retry):
            def run_first():
                first["result"] = self.post(
                    "/jobs/api/v1/applications/2/retry",
                    {"note": "first"}, key="concurrent-first",
                    token=token, cookie=cookie)
            thread = threading.Thread(target=run_first)
            thread.start()
            self.assertTrue(started.wait(5))
            status, _headers, data = self.post(
                "/jobs/api/v1/applications/2/retry",
                {"note": "second"}, key="concurrent-second",
                token=token, cookie=cookie)
            self.assertEqual(status, 409, data)
            self.assertEqual(json.loads(data)["code"], "busy")
            release.set()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        status, _headers, data = first["result"]
        self.assertEqual(status, 200, data)

        # Different target proceeds while another target is not locked.
        status, _headers, data = self.post(
            "/jobs/api/v1/companies/hold",
            {"company": "Slow Co", "until": "2027-05-01"},
            key="other-target", token=token, cookie=cookie)
        self.assertEqual(status, 200, data)

        status, _headers, data = self.raw_request(
            "GET", "/jobs/api/v1/activity?limit=25")
        self.assertEqual(status, 200)
        activity = json.loads(data)
        self.assertTrue(activity["actions"])
        self.assertTrue(activity["actions"][0]["ok"])
        actions = [item for item in activity["items"]
                   if item["type"] == "action"]
        self.assertTrue(actions)
        self.assertTrue(any(item["action"] == "hold" and
                            item["target"] == "Slow Co"
                            for item in actions))
        self.assertNotIn(token, data.decode("utf-8"))
        self.assertNotIn(cookie, data.decode("utf-8"))

        status, _headers, data = self.raw_request(
            "GET", "/jobs/api/v1/activity?type=action&limit=1")
        self.assertEqual(status, 200)
        limited = json.loads(data)
        self.assertEqual(len(limited["items"]), 1)
        self.assertEqual(limited["items"][0]["type"], "action")
        status, _headers, _data = self.raw_request(
            "GET", "/jobs/api/v1/activity?limit=0")
        self.assertEqual(status, 400)
        status, _headers, _data = self.raw_request(
            "GET", "/jobs/api/v1/activity?limit=999")
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()
