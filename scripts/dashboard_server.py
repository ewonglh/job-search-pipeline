#!/usr/bin/env python3
"""Read-only loopback HTTP entrypoint for the cached jobs dashboard."""
import argparse
import hashlib
import json
import mimetypes
import re
import secrets
import ssl
import sys
import threading
import time
from datetime import datetime, timezone
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl

import dashboard
import dashboard_actions
import dashboard_state
import dashboard_v1
import projection
import application_explorer as explorer

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
WEB_ROOT = Path(__file__).with_name("dashboard_web")
MAX_REQUEST_LINE = 4096
MAX_HEADER_BYTES = 16384
MAX_HEADER_COUNT = 32
ROUTES = {
    "/": "page:home", "/index.html": "page:home",
    "/api/snapshot.json": "api", "/healthz": "health",
    # Exact aliases support mounting this app under a Tailscale Serve path.
    "/jobs": "page:home", "/jobs/": "page:home",
    "/jobs/home": "page:home", "/jobs/home/": "page:home",
    "/jobs/index.html": "page:home",
    "/jobs/applications": "page:applications",
    "/jobs/applications/": "page:applications",
    "/jobs/analytics": "page:analytics", "/jobs/analytics/": "page:analytics",

    "/jobs/tailoring": "page:tailoring", "/jobs/tailoring/": "page:tailoring",
    "/jobs/system-health": "page:system-health",
    "/jobs/system-health/": "page:system-health",
    "/jobs/api/snapshot.json": "api", "/jobs/healthz": "health",
    "/jobs/api/view/today.json": "view:today",
    "/jobs/api/view/shell.json": "view:shell",
    "/jobs/api/view/applications.json": "view:applications",
    "/jobs/api/view/application.json": "view:application-detail",
    "/jobs/api/view/analytics.json": "view:analytics",
    "/jobs/api/view/tailoring.json": "view:tailoring",

    "/jobs/api/view/system-health.json": "view:system-health",
    "/jobs/api/v1/meta": "v1:meta",
    "/jobs/api/v1/home": "v1:home",
    "/jobs/api/v1/needs-you": "v1:needs-you",
    "/jobs/api/v1/applications": "v1:applications",
    "/jobs/api/v1/companies": "v1:companies",
    "/jobs/api/v1/setup": "v1:setup",
    "/jobs/api/v1/activity": "v1:activity",
    "/jobs/api/v1/diagnostics/sources": "v1:diagnostics-sources",
    "/jobs/api/v1/diagnostics/tailoring": "v1:diagnostics-tailoring",
}
V1_QUERY_PATHS = frozenset((
    "/jobs/api/v1/needs-you", "/jobs/api/v1/applications",
    "/jobs/api/v1/companies", "/jobs/api/v1/activity"))
V1_STATE_PATHS = frozenset((
    "/jobs/api/v1/meta", "/jobs/api/v1/home", "/jobs/api/v1/needs-you",
    "/jobs/api/v1/companies", "/jobs/api/v1/setup", "/jobs/api/v1/activity"))
ACTION_PATH_RE = re.compile(
    r"^/jobs/api/v1/applications/(\d+)/(drop|retry|reconcile)/?$")
ACTION_EXACT = {
    "/jobs/api/v1/companies/hold": "hold",
    "/jobs/api/v1/companies/unhold": "unhold",
    "/jobs/api/v1/pipeline/run": "run",
}
SECURITY_HEADERS = (
    ("Cache-Control", "no-store, max-age=0"),
    ("Pragma", "no-cache"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "no-referrer"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Content-Security-Policy",
     "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
     "img-src 'self' data:; font-src 'self' data:; connect-src 'none'; base-uri 'none'; "
     "form-action 'self'; frame-ancestors 'none'"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
)
SPA_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'")
SPA_SECURITY_HEADERS = tuple(
    (name, SPA_CSP) if name == "Content-Security-Policy" else (name, value)
    for name, value in SECURITY_HEADERS)
SPA_PAGES = {
    "applications", "analytics", "tailoring", "system-health",
    "needs-you", "companies", "setup", "advanced",
}
REACT_JOBS_CUTOVER = True
VIEW_CACHE_SECONDS = 60


def _view_cache_bucket():
    """Return the current view-cache time bucket."""
    return int(time.time() // VIEW_CACHE_SECONDS)


def _classify_web_request(path):
    """Return a safe SPA or asset request, or None for an invalid web path."""
    if path in ("/jobs", "/jobs/", "/jobs/home", "/jobs/home/",
                "/jobs/index.html"):
        return "index", None
    prefix = "/jobs/"
    if not path.startswith(prefix):
        return None
    relative = path[len(prefix):]
    if relative.startswith("assets/"):
        asset = relative[len("assets/"):]
        parts = asset.split("/")
        if (not asset or any(part in ("", ".", "..") for part in parts)
                or any(not re.fullmatch(r"[A-Za-z0-9._-]+", part) for part in parts)):
            return None
        return "asset", "assets/" + asset
    if re.fullmatch(r"applications/[0-9a-f]{64}/?", relative):
        return "index", None
    page = relative[:-1] if relative.endswith("/") else relative
    if page in SPA_PAGES:
        return "index", None
    return None


def _parse_application_detail_query(query):
    """Accept only a bounded opaque key and an optional local list return URL."""
    if not isinstance(query, str) or len(query) > 3072:
        raise ValueError("query too long")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=2, encoding="utf-8", errors="strict") if query else []
    except (ValueError, UnicodeError):
        raise ValueError("malformed query")
    values = {}
    for name, value in pairs:
        if name not in ("key", "from") or name in values:
            raise ValueError("unsupported query parameter")
        values[name] = value
    key = values.get("key", "")
    from_href = values.get("from")
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise ValueError("invalid application key")
    if (from_href is not None and
            (len(from_href) > 2048 or any(ord(char) < 32 or ord(char) == 127
                                         for char in from_href))):
        raise ValueError("invalid list return URL")
    return key, from_href


def _parse_shell_view_query(query):
    """Resolve one bounded route path for the shell's active navigation state."""
    if not isinstance(query, str) or len(query) > 512:
        raise ValueError("query too long")
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True,
                          max_num_fields=1, encoding="utf-8", errors="strict") if query else []
    except (ValueError, UnicodeError):
        raise ValueError("malformed query")
    if not pairs:
        return "/jobs/"
    if len(pairs) != 1 or pairs[0][0] != "path":
        raise ValueError("unsupported query parameter")
    path = pairs[0][1]
    known_paths = {
        "/jobs", "/jobs/",
        "/jobs/needs-you", "/jobs/needs-you/",
        "/jobs/applications", "/jobs/applications/",
        "/jobs/companies", "/jobs/companies/",
        "/jobs/setup", "/jobs/setup/",
        "/jobs/advanced", "/jobs/advanced/",
        "/jobs/analytics", "/jobs/analytics/",
        "/jobs/tailoring", "/jobs/tailoring/",
        "/jobs/system-health", "/jobs/system-health/",
        "/jobs/next", "/jobs/next/",
        "/jobs/next/needs-you", "/jobs/next/needs-you/",
        "/jobs/next/applications", "/jobs/next/applications/",
        "/jobs/next/companies", "/jobs/next/companies/",
        "/jobs/next/setup", "/jobs/next/setup/",
        "/jobs/next/advanced", "/jobs/next/advanced/",
        "/jobs/next/analytics", "/jobs/next/analytics/",
        "/jobs/next/tailoring", "/jobs/next/tailoring/",
        "/jobs/next/system-health", "/jobs/next/system-health/",
    }
    if (path not in known_paths and not re.fullmatch(
            r"/jobs/applications/[0-9a-f]{64}/?", path)
            and not re.fullmatch(
                r"/jobs/next/applications/[0-9a-f]{64}/?", path)):
        raise ValueError("invalid route path")
    return path


def _bundle_file(relative):
    """Resolve one built file while refusing symlinks that escape the bundle."""
    try:
        root = Path(WEB_ROOT).resolve(strict=True)
        candidate = root.joinpath(*relative.split("/")).resolve(strict=True)
        if candidate == root or root not in candidate.parents or not candidate.is_file():
            return None
        return candidate
    except (OSError, RuntimeError, ValueError):
        return None


def _plain_view_value(value):
    """Keep HTML-shaped input as plain text in React JSON view models."""
    if isinstance(value, str):
        value = re.sub(r"<(?=[A-Za-z/])", "‹", value)
        return re.sub(r"datetime\s*=", "date time=", value, flags=re.IGNORECASE)
    if isinstance(value, list):
        return [_plain_view_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _plain_view_value(item) for key, item in value.items()}
    return value


class _BoundedReader:
    """Cap the number of header bytes consumed from a single request."""

    def __init__(self, reader, maximum):
        self.reader = reader
        self.maximum = maximum
        self.used = 0
        self.exceeded = False

    def readline(self, size=-1):
        remaining = self.maximum - self.used
        if remaining <= 0:
            self.exceeded = True
            return b""
        limit = remaining + 1
        if size is not None and size >= 0:
            limit = min(limit, size)
        chunk = self.reader.readline(limit)
        self.used += len(chunk)
        if self.used > self.maximum:
            self.exceeded = True
            chunk = chunk[:max(0, len(chunk) - (self.used - self.maximum))]
        elif self.used >= self.maximum and chunk and not chunk.endswith(b"\n"):
            self.exceeded = True
        return chunk


def _application_detail_response(snapshot, key, from_href):
    detail = dashboard.build_application_detail_view_model(
        snapshot, key, from_href)
    if detail is None:
        return 404, {"status": "unavailable", "code": "application_not_found"}
    if detail == "ambiguous":
        return 409, {"status": "unavailable", "code": "application_ambiguous"}
    return 200, detail


class DashboardHTTPServer(ThreadingHTTPServer):
    """Threaded stdlib server that refuses any non-loopback bind address."""

    allow_reuse_address = True
    daemon_threads = True
    block_on_close = False
    request_queue_size = 16

    def handle_error(self, _request, _client_address):
        # Do not print request or parser details to a runtime log.
        return

    def __init__(self, server_address, handler_class, db_path=None,
                 actions_enabled=False, config_path=None):
        if not isinstance(server_address, tuple) or server_address[0] != HOST:
            raise ValueError("dashboard server must bind to 127.0.0.1")
        self.db_path = db_path
        self.actions_enabled = bool(actions_enabled)
        self.config_path = config_path
        self.csrf_token = secrets.token_urlsafe(32)
        self.action_locks = {}
        self.action_locks_guard = threading.Lock()
        self.idempotency = {}
        self.idempotency_lock = threading.Lock()
        self.mutation_attempts = {}
        self.mutation_rate_lock = threading.Lock()
        self.view_cache = {}
        self.view_cache_generation = None
        self.view_cache_epoch = 0
        self.view_cache_lock = threading.Lock()
        super().__init__(server_address, handler_class)
        if self.server_address[0] != HOST:
            self.server_close()
            raise ValueError("dashboard server must bind to 127.0.0.1")

    def acquire_action_target(self, key):
        with self.action_locks_guard:
            if key in self.action_locks:
                return False
            self.action_locks[key] = True
            return True

    def release_action_target(self, key):
        with self.action_locks_guard:
            self.action_locks.pop(key, None)

    def invalidate_view_cache(self):
        with self.view_cache_lock:
            self.view_cache_epoch += 1
            self.view_cache.clear()
            self.view_cache_generation = None

    def allow_mutation(self, client_key="local"):
        now = time.monotonic()
        cutoff = now - dashboard_actions.MUTATION_RATE_WINDOW_SECONDS
        with self.mutation_rate_lock:
            if len(self.mutation_attempts) > 256:
                expired = [
                    key for key, stamps in self.mutation_attempts.items()
                    if not any(stamp > cutoff for stamp in stamps)]
                for key in expired:
                    self.mutation_attempts.pop(key, None)
            attempts = [
                stamp for stamp in self.mutation_attempts.get(client_key, [])
                if stamp > cutoff]
            if len(attempts) >= dashboard_actions.MUTATION_RATE_LIMIT:
                self.mutation_attempts[client_key] = attempts
                return False
            attempts.append(now)
            self.mutation_attempts[client_key] = attempts
            return True


class DashboardHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PrivateDashboard"
    sys_version = ""

    def setup(self):
        super().setup()
        self.connection.settimeout(5)

    def log_message(self, _format, *_args):
        # Request targets and response details stay out of runtime logs.
        return

    def log_request(self, *_args, **_kwargs):
        return

    def _write_response(self, status, content_type, body, headers=(),
                        security_headers=None):
        self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        response_headers = dict(
            SECURITY_HEADERS if security_headers is None else security_headers)
        response_headers.update(dict(headers))
        for name, value in response_headers.items():
            self.send_header(name, value)
        self.end_headers()
        if getattr(self, "command", "GET") != "HEAD":
            self.wfile.write(body)

    def _serve_web_request(self, kind, relative):
        file_name = "index.html" if kind == "index" else relative
        path = _bundle_file(file_name)
        if path is None:
            if kind == "index":
                body = ("<!doctype html><html lang='en'><meta charset='utf-8'>"
                        "<title>Today unavailable</title><p>Today is temporarily unavailable.</p>"
                        "</html>").encode("utf-8")
                self._write_response(
                    503, "text/html; charset=utf-8", body,
                    security_headers=SPA_SECURITY_HEADERS)
            else:
                self._write_response(
                    404, "text/plain; charset=utf-8", b"not found\n",
                    security_headers=SPA_SECURITY_HEADERS)
            return
        try:
            body = path.read_bytes()
        except OSError:
            self._write_response(
                404, "text/plain; charset=utf-8", b"not found\n",
                security_headers=SPA_SECURITY_HEADERS)
            return
        mime, _encoding = mimetypes.guess_type(str(path))
        mime = mime or "application/octet-stream"
        if mime.startswith("text/") or mime in (
                "application/javascript", "application/json", "image/svg+xml"):
            mime += "; charset=utf-8"
        headers = ()
        if (kind == "asset" and re.search(
                r"-[A-Za-z0-9_-]{8,}\.[A-Za-z0-9]+$", path.name)):
            headers = (("Cache-Control", "public, max-age=31536000, immutable"),)
        else:
            headers = (("Cache-Control", "no-store, max-age=0"),)
        self._write_response(
            200, mime, body, headers=headers,
            security_headers=SPA_SECURITY_HEADERS)

    def send_error(self, code, message=None, explain=None):
        # Never reflect the request target or parser diagnostics.
        status = 405 if code == 501 else code
        if status == 405:
            text = b"method not allowed\n"
            path = getattr(self, "path", "").partition("?")[0]
            allow = ("GET, HEAD" if path == "/jobs"
                     or path.startswith(("/jobs/", "/jobs/next/"))
                     or path == "/jobs/next" else "GET")
            extra = (("Allow", allow),)
        elif status == 414:
            text = b"request target too long\n"
            extra = ()
        elif status == 431:
            text = b"request headers too large\n"
            extra = ()
        else:
            status = 400
            text = b"bad request\n"
            extra = ()
        self._write_response(status, "text/plain; charset=utf-8", text, extra)

    def parse_request(self):
        self.request_version = "HTTP/1.1"
        if len(getattr(self, "raw_requestline", b"")) > MAX_REQUEST_LINE:
            self.send_error(414)
            return False
        original = self.rfile
        bounded = _BoundedReader(original, MAX_HEADER_BYTES)
        self.rfile = bounded
        try:
            try:
                parsed = super().parse_request()
            except Exception:
                self.close_connection = True
                self.send_error(431 if bounded.exceeded else 400)
                return False
        finally:
            self.rfile = original
        if not parsed:
            return False
        if bounded.exceeded:
            self.send_error(431)
            return False
        if getattr(self, "headers", None) is not None:
            header_count = len(list(self.headers.raw_items()))
            if header_count > MAX_HEADER_COUNT:
                self.send_error(431)
                return False
        return parsed

    def _safe_get_only(self):
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) > 1:
            self.send_error(400)
            return False
        if lengths:
            try:
                if int(lengths[0]) != 0:
                    self.send_error(400)
                    return False
            except (TypeError, ValueError):
                self.send_error(400)
                return False
        if self.headers.get("Expect"):
            self.send_error(400)
            return False
        return True

    def _read_snapshot(self):
        return projection.read_snapshot(self.server.db_path)

    def _send_json(self, status, value, headers=()):
        body = dashboard._safe_json_response(value).encode("utf-8")
        self._write_response(status, "application/json; charset=utf-8", body,
                             headers=headers)

    def _send_view_json(self, status, value):
        self._send_json(status, _plain_view_value(value))

    def _is_https_request(self):
        for value in self.headers.get_all("X-Forwarded-Proto") or []:
            if value.split(",", 1)[0].strip().lower() == "https":
                return True
        return isinstance(getattr(self, "connection", None), ssl.SSLSocket)

    def _csrf_cookie(self):
        parts = [
            "%s=%s" % (dashboard_actions.CSRF_COOKIE_NAME,
                       self.server.csrf_token),
            "Path=/jobs/", "HttpOnly", "SameSite=Strict", "Max-Age=43200",
        ]
        if self._is_https_request():
            parts.append("Secure")
        return "; ".join(parts)

    def _handle_csrf_get(self):
        if not self.server.actions_enabled:
            self._send_json(404, {
                "ok": False, "code": "not_found",
                "message": "actions are not enabled"})
            return
        token = self.server.csrf_token
        cookie = self._csrf_cookie()
        self._send_json(200, {
            "csrf_token": token,
            "cookie_name": dashboard_actions.CSRF_COOKIE_NAME,
            "header_name": dashboard_actions.CSRF_HEADER_NAME,
        }, headers=(("Set-Cookie", cookie),))

    def _record_audit(self, action, target, key, ok, error_code=None,
                      note=None, config=None):
        if not self.server.actions_enabled or not action:
            return
        if config is None:
            config = dashboard_actions.load_config(self.server.config_path)
        if config is None:
            return
        directory = dashboard_actions.audit_directory(
            config, self.server.config_path)
        dashboard_actions.append_audit(directory, {
            "actor": dashboard_actions.actor_from_headers(self.headers),
            "action": action,
            "target": target,
            "idempotency_key": key,
            "ok": ok,
            "error_code": error_code,
            "note": note,
        })

    def _store_idempotency(self, key, body_hash, status, body):
        with self.server.idempotency_lock:
            self.server.idempotency[key] = {
                "body_hash": body_hash, "status": status, "body": body}
            while len(self.server.idempotency) > 512:
                self.server.idempotency.pop(
                    next(iter(self.server.idempotency)))

    def _replay_idempotent(self, cache_key, body_hash):
        with self.server.idempotency_lock:
            cached = self.server.idempotency.get(cache_key)
        if cached is None:
            return False
        if cached.get("body_hash") != body_hash:
            raise dashboard_actions.ActionError(
                409, "idempotency_conflict",
                "Idempotency-Key was already used with a different request body")
        self._write_response(
            cached["status"], "application/json; charset=utf-8", cached["body"],
            headers=(("Idempotency-Replayed", "true"),))
        return True

    def _audit_activity_item(self, entry):
        timestamp = entry.get("timestamp") or ""
        action = entry.get("action") or "action"
        target = entry.get("target") or ""
        actor = entry.get("actor") or "local"
        ok = bool(entry.get("ok"))
        error_code = entry.get("error_code")
        note = entry.get("note")
        bits = ["by %s" % actor]
        if target:
            bits.append(target)
        if error_code:
            bits.append(error_code)
        if note:
            bits.append(note)
        digest = hashlib.sha256(
            "|".join((timestamp, action, target, actor,
                      str(entry.get("idempotency_key") or ""))).encode("utf-8")
        ).hexdigest()[:24]
        return {
            "id": "action-" + digest,
            "type": "action",
            "at": timestamp,
            "title": "Action %s%s" % (action, "" if ok else " failed"),
            "detail": " · ".join(bits),
            "application_key": None,
            "href": "/jobs/advanced/",
            "timestamp": timestamp,
            "actor": actor,
            "action": action,
            "target": target,
            "ok": ok,
            "error_code": error_code,
            "note": note,
            "idempotency_key": entry.get("idempotency_key"),
        }

    def _send_cached_view_json(self, snapshot, route, query, builder):
        snapshot_id = snapshot.get("snapshot_id")
        if not isinstance(snapshot_id, str) or not snapshot_id:
            snapshot_id = hashlib.sha256(
                dashboard._safe_json_response(snapshot).encode("utf-8")).hexdigest()
        normalized_query = dashboard._safe_json_response(
            _plain_view_value(query))
        # Source ages and fresh/stale states are computed at read time, so a
        # cached view is reused only within one time bucket. Mutations also
        # bump the cache epoch so a post-action refresh cannot reuse stale rows.
        generation = (
            snapshot_id, _view_cache_bucket(), self.server.view_cache_epoch)
        cache_key = (generation, route, normalized_query)

        with self.server.view_cache_lock:
            if self.server.view_cache_generation != generation:
                self.server.view_cache.clear()
                self.server.view_cache_generation = generation
            entry = self.server.view_cache.get(cache_key)

        if entry is None:
            result = builder()
            if (isinstance(result, tuple) and len(result) == 2
                    and type(result[0]) is int):
                status, value = result
            else:
                status, value = 200, result
            plain_value = _plain_view_value(value)
            body = dashboard._safe_json_response(plain_value).encode("utf-8")
            etag_digest = hashlib.sha256(
                snapshot_id.encode("utf-8") + b"\0" + route.encode("utf-8")
                + b"\0" + normalized_query.encode("utf-8") + b"\0" + body
            ).hexdigest()
            etag = '"{}"'.format(etag_digest)
            modified = None
            modified_value = snapshot.get("generated_at") or snapshot.get("as_of")
            if isinstance(modified_value, str):
                try:
                    parsed = datetime.fromisoformat(
                        modified_value.replace("Z", "+00:00"))
                    if parsed.tzinfo is None:
                        parsed = parsed.replace(tzinfo=timezone.utc)
                    modified = format_datetime(
                        parsed.astimezone(timezone.utc), usegmt=True)
                except ValueError:
                    modified = None
            entry = (status, body, etag, modified)
            with self.server.view_cache_lock:
                if self.server.view_cache_generation == generation:
                    self.server.view_cache[cache_key] = entry
                    while len(self.server.view_cache) > 128:
                        self.server.view_cache.pop(next(iter(self.server.view_cache)))

        status, body, etag, modified = entry
        headers = {
            "Cache-Control": "private, no-cache",
            "ETag": etag,
        }
        if modified:
            headers["Last-Modified"] = modified
        candidates = [
            candidate.strip()
            for value in self.headers.get_all("If-None-Match", [])
            for candidate in value.split(",")
        ]
        if "*" in candidates or etag in candidates or "W/" + etag in candidates:
            self._write_response(
                304, "application/json; charset=utf-8", b"", headers=headers)
            return
        self._write_response(
            status, "application/json; charset=utf-8", body, headers=headers)

    def do_GET(self):
        target = self.path
        if not isinstance(target, str) or len(target) > MAX_REQUEST_LINE:
            self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
            return
        if any(char in target for char in ("\\", "#", "\x00")):
            self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
            return
        path, separator, query = target.partition("?")
        if path == "/jobs/api/v1/csrf":
            if separator or "%" in path:
                self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
                return
            if not self._safe_get_only():
                return
            self._handle_csrf_get()
            return
        if path == "/jobs/next" or path.startswith("/jobs/next/"):
            if ("%" in path
                    or any(ord(char) < 32 or ord(char) == 127 for char in query)):
                self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
                return
            try:
                query.encode("ascii")
            except UnicodeEncodeError:
                self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
                return
            if not self._safe_get_only():
                return
            suffix = path[len("/jobs/next"):]
            location = "/jobs" + suffix if suffix else "/jobs/"
            if separator:
                location += "?" + query
            self._write_response(
                302, "text/plain; charset=utf-8", b"",
                headers=(("Location", location),))
            return
        if REACT_JOBS_CUTOVER and path in ("/", "/index.html"):
            # A service hostname opens at its root; the dashboard lives at /jobs/.
            if not self._safe_get_only():
                return
            self._write_response(
                302, "text/plain; charset=utf-8", b"",
                headers=(("Location", "/jobs/"),))
            return
        detail_match = re.fullmatch(r"/jobs/applications/([0-9a-f]{64})", path)
        v1_detail_match = re.fullmatch(
            r"/jobs/api/v1/applications/([0-9a-f]{64})", path)

        web_path = REACT_JOBS_CUTOVER and (
            path in ("/jobs", "/jobs/", "/jobs/home", "/jobs/home/",
                     "/jobs/index.html")
            or (path.startswith("/jobs/")
                and not path.startswith("/jobs/api/")
                and path != "/jobs/healthz"))
        web_request = _classify_web_request(path) if web_path else None
        spa_applications_path = path in ("/jobs/applications", "/jobs/applications/")
        spa_analytics_path = path in ("/jobs/analytics", "/jobs/analytics/")
        spa_needs_you_path = path in ("/jobs/needs-you", "/jobs/needs-you/")
        spa_companies_path = path in ("/jobs/companies", "/jobs/companies/")
        spa_setup_path = path in ("/jobs/setup", "/jobs/setup/")
        spa_advanced_path = path in ("/jobs/advanced", "/jobs/advanced/")

        spa_application_detail_match = re.fullmatch(
            r"/jobs/applications/([0-9a-f]{64})/?", path)

        applications_view_path = path == "/jobs/api/view/applications.json"
        application_detail_view_path = path == "/jobs/api/view/application.json"

        shell_view_path = path == "/jobs/api/view/shell.json"
        analytics_view_path = path == "/jobs/api/view/analytics.json"

        app_path = path in ("/jobs/applications", "/jobs/applications/")
        analytics_path = path in ("/jobs/analytics", "/jobs/analytics/")

        if (web_path and (web_request is None or
                          (separator and not (spa_applications_path
                                              or spa_analytics_path
                                              or spa_needs_you_path
                                              or spa_companies_path
                                              or spa_setup_path
                                              or spa_advanced_path
                                              or spa_application_detail_match)))
                or "%" in path
                or (not web_path and path not in ROUTES
                    and not detail_match and not v1_detail_match)):
            self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
            return
        query_path_allowed = (app_path or analytics_path
                              or spa_applications_path or spa_analytics_path
                              or spa_needs_you_path or spa_companies_path
                              or spa_setup_path or spa_advanced_path
                              or spa_application_detail_match
                              or applications_view_path or application_detail_view_path
                              or shell_view_path or analytics_view_path
                              or path in V1_QUERY_PATHS)
        allow_application_detail_query = (
            REACT_JOBS_CUTOVER and spa_application_detail_match is not None)
        if separator and (
                not query_path_allowed
                or (detail_match and not allow_application_detail_query)):
            self._write_response(404, "text/plain; charset=utf-8", b"not found\n")
            return
        query_state = None
        application_detail_query = (None, None)
        v1_query = None

        shell_current_path = "/jobs/"
        if (app_path or analytics_path or applications_view_path
                or spa_applications_path or spa_analytics_path
                or analytics_view_path):
            try:
                query_state = explorer.parse_query(query if separator else "")
            except ValueError:
                self._write_response(400, "text/plain; charset=utf-8", b"bad request\n")
                return
        elif application_detail_view_path:
            try:
                application_detail_query = _parse_application_detail_query(
                    query if separator else "")
            except ValueError:
                self._write_response(400, "text/plain; charset=utf-8", b"bad request\n")
                return

        elif shell_view_path:
            try:
                shell_current_path = _parse_shell_view_query(query if separator else "")
            except ValueError:
                self._write_response(400, "text/plain; charset=utf-8", b"bad request\n")
                return
        elif path in V1_QUERY_PATHS:
            try:
                raw_query = query if separator else ""
                if path == "/jobs/api/v1/needs-you":
                    v1_query = dashboard_v1.parse_needs_you_query(raw_query)
                elif path == "/jobs/api/v1/applications":
                    v1_query = dashboard_v1.parse_applications_query(raw_query)
                elif path == "/jobs/api/v1/companies":
                    v1_query = dashboard_v1.parse_companies_query(raw_query)
                else:
                    v1_query = dashboard_v1.parse_activity_query(raw_query)
            except ValueError:
                self._write_response(400, "text/plain; charset=utf-8", b"bad request\n")
                return

        if not self._safe_get_only():
            return
        if web_request is not None:
            self._serve_web_request(*web_request)
            return
        route = ("page:application-detail" if detail_match else
                 "v1:application-detail" if v1_detail_match else ROUTES[path])
        is_page = route.startswith("page:")
        try:
            snapshot = self._read_snapshot()
        except (projection.ProjectionError, OSError, ValueError, KeyError, TypeError):
            if is_page:
                body = dashboard.render_unavailable_html().encode("utf-8")
                self._write_response(503, "text/html; charset=utf-8", body)
            else:
                self._send_json(503, {"status": "unavailable",
                                      "code": "snapshot_unavailable"})
            return
        if route.startswith("v1:") or route == "view:shell":
            snapshot = dashboard_v1.apply_live_queue(snapshot)

        if route == "view:today":
            try:
                self._send_cached_view_json(
                    snapshot, route, {},
                    lambda: dashboard.build_today_view_model(
                        dashboard.build_snapshot_data(snapshot)))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "today_view_unavailable"})
            return
        if route == "view:shell":
            def shell_view():
                try:
                    needs_you = dashboard_v1.needs_you_count(snapshot)
                except (ValueError, KeyError, TypeError, ZeroDivisionError):
                    needs_you = None
                return dashboard.build_shell_view_model(
                    snapshot.get("sources", {}),
                    current_path=shell_current_path,
                    needs_you_count=needs_you)

            self._send_cached_view_json(
                snapshot, route,
                {"path": shell_current_path,
                 "fp": dashboard_state.fingerprint()},
                shell_view)
            return
        if route == "view:applications":
            try:
                self._send_cached_view_json(
                    snapshot, route, query_state,
                    lambda: dashboard.build_applications_view_model(
                        snapshot, query_state))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "applications_view_unavailable"})
            return
        if route == "view:application-detail":
            key, from_href = application_detail_query
            try:
                self._send_cached_view_json(
                    snapshot, route, {"key": key, "from": from_href},
                    lambda: _application_detail_response(snapshot, key, from_href))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "application_view_unavailable"})
                return
            return

        if route == "view:analytics":
            try:
                self._send_cached_view_json(
                    snapshot, route, query_state,
                    lambda: dashboard.build_analytics_view_model(
                        snapshot, query_state))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "analytics_view_unavailable"})
            return
        if route == "view:tailoring":
            try:
                self._send_cached_view_json(
                    snapshot, route, {},
                    lambda: dashboard.build_tailoring_view_model(snapshot))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "tailoring_view_unavailable"})
            return

        if route == "view:system-health":
            try:
                self._send_cached_view_json(
                    snapshot, route, {},
                    lambda: dashboard.build_system_health_view_model(snapshot))
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._send_json(503, {
                    "status": "unavailable", "code": "system_health_view_unavailable"})
            return

        if route.startswith("v1:"):
            self._handle_v1_route(route, snapshot, path, v1_query,
                                  v1_detail_match)
            return

        if is_page:
            try:
                page = route.split(":", 1)[1]
                if page == "application-detail":
                    detail = dashboard._application_detail(snapshot, detail_match.group(1))
                    if detail is None:
                        self._write_response(404, "text/html; charset=utf-8",
                            dashboard.render_snapshot_html(snapshot, page=page,
                                application_key=detail_match.group(1)).encode("utf-8"))
                        return
                    if detail == "ambiguous":
                        self._write_response(409, "text/html; charset=utf-8",
                            dashboard.render_snapshot_html(snapshot, page=page,
                                application_key=detail_match.group(1)).encode("utf-8"))
                        return
                    body = dashboard.render_snapshot_html(snapshot, page=page,
                        application_key=detail_match.group(1)).encode("utf-8")

                elif page == "applications":
                    body = dashboard.render_snapshot_html(snapshot, page=page,
                        query_state=query_state).encode("utf-8")
                elif page == "analytics":
                    body = dashboard.render_snapshot_html(snapshot, page=page,
                        query_state=query_state).encode("utf-8")

                else:
                    body = dashboard.render_snapshot_html(snapshot, page=page).encode("utf-8")
            except (ValueError, KeyError, TypeError, ZeroDivisionError):
                self._write_response(503, "text/html; charset=utf-8",
                                     dashboard.render_unavailable_html().encode("utf-8"))
                return
            self._write_response(200, "text/html; charset=utf-8", body)
            return
        if route == "api":
            self._send_json(200, snapshot)
            return
        if route == "health":
            states = {name: value.get("status", "unavailable")
                      for name, value in snapshot.get("sources", {}).items()
                      if isinstance(value, dict)}
            collecting = (snapshot.get("collection", {}).get("status") == "in_progress")
            status = ("ok" if states and all(value == "fresh" for value in states.values())
                      and not collecting else "degraded")
            self._send_json(200, {"status": status,
                                  "snapshot_id": snapshot.get("snapshot_id"),
                                  "sources": states})

    def _handle_v1_route(self, route, snapshot, path, v1_query,
                         v1_detail_match):
        error_codes = {
            "v1:meta": "meta_view_unavailable",
            "v1:home": "home_view_unavailable",
            "v1:needs-you": "needs_you_view_unavailable",
            "v1:applications": "applications_view_unavailable",
            "v1:companies": "companies_view_unavailable",
            "v1:setup": "setup_view_unavailable",
            "v1:activity": "activity_view_unavailable",
            "v1:diagnostics-sources": "diagnostics_view_unavailable",
            "v1:diagnostics-tailoring": "diagnostics_view_unavailable",
            "v1:application-detail": "application_view_unavailable",
        }
        cache_query = {}
        if path in V1_STATE_PATHS or route == "v1:application-detail":
            cache_query["fp"] = dashboard_state.fingerprint()
        if v1_query is not None:
            cache_query["q"] = v1_query
        try:
            if route == "v1:meta" and self.server.actions_enabled:
                config = dashboard_actions.load_config(self.server.config_path)
                capabilities = dashboard_actions.action_capabilities(config, True)
                token = self.server.csrf_token
                value = dashboard_v1.build_meta_view(
                    snapshot, actions_enabled=True, capabilities=capabilities,
                    csrf_token=token, config=config)
                cookie = self._csrf_cookie()
                body = dashboard._safe_json_response(
                    _plain_view_value(value)).encode("utf-8")
                self._write_response(
                    200, "application/json; charset=utf-8", body,
                    headers={"Set-Cookie": cookie})
            elif route == "v1:meta":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_meta_view(snapshot))
            elif route == "v1:home":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_home_view(snapshot))
            elif route == "v1:needs-you":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_needs_you_view(
                        snapshot, v1_query))
            elif route == "v1:applications":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_applications_view(
                        snapshot, v1_query))
            elif route == "v1:application-detail":
                key = v1_detail_match.group(1)
                cache_query["key"] = key

                def detail_response():
                    result = dashboard_v1.build_application_detail_view(
                        snapshot, key)
                    if result is None:
                        return 404, {"status": "unavailable",
                                     "code": "application_not_found"}
                    if result == "ambiguous":
                        return 409, {"status": "unavailable",
                                     "code": "application_ambiguous"}
                    return 200, result

                self._send_cached_view_json(
                    snapshot, route, cache_query, detail_response)
            elif route == "v1:companies":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_companies_view(
                        snapshot, v1_query))
            elif route == "v1:setup":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_setup_view(snapshot))
            elif route == "v1:activity":
                if self.server.actions_enabled:
                    config = dashboard_actions.load_config(self.server.config_path)
                    directory = dashboard_actions.audit_directory(
                        config, self.server.config_path)
                    rows = dashboard_actions.read_audit(
                        directory, v1_query.get("limit", 25))
                    extra = [self._audit_activity_item(row) for row in rows]
                    result = dashboard_v1.build_activity_view(
                        snapshot, v1_query, extra_items=extra, config=config)
                    result["actions"] = extra
                    self._send_json(200, _plain_view_value(result))
                else:
                    self._send_cached_view_json(
                        snapshot, route, cache_query,
                        lambda: dashboard_v1.build_activity_view(
                            snapshot, v1_query))
            elif route == "v1:diagnostics-sources":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_diagnostics_sources_view(snapshot))
            elif route == "v1:diagnostics-tailoring":
                self._send_cached_view_json(
                    snapshot, route, cache_query,
                    lambda: dashboard_v1.build_diagnostics_tailoring_view(snapshot))
            else:
                self._write_response(
                    404, "text/plain; charset=utf-8", b"not found\n")
        except (ValueError, KeyError, TypeError, ZeroDivisionError):
            self._send_json(503, {
                "status": "unavailable",
                "code": error_codes.get(route, "view_unavailable")})

    def do_HEAD(self):
        path = self.path.partition("?")[0]
        if (path in ("/jobs/next", "/jobs/next/")
                or path.startswith("/jobs/next/")
                or (REACT_JOBS_CUTOVER and
                    (path == "/jobs" or path.startswith("/jobs/")))
                or path.startswith("/jobs/api/view/")
                or path.startswith("/jobs/api/v1/")):
            self.command = "HEAD"
            self.do_GET()
            return
        self.send_error(405)

    def _action_error_body(self, error):
        value = {"ok": False, "code": error.code, "message": error.message}
        if error.hint:
            value["hint"] = error.hint
        return dashboard._safe_json_response(value).encode("utf-8")

    def do_POST(self):
        if not self.server.actions_enabled:
            self.send_error(405)
            return
        target_path = self.path
        if (not isinstance(target_path, str)
                or len(target_path) > MAX_REQUEST_LINE
                or any(char in target_path for char in ("\\", "#", "\x00", "?", "%"))):
            self._send_json(404, {
                "ok": False, "code": "not_found", "message": "not found"})
            return
        normalized_path = (target_path[:-1]
                           if target_path.endswith("/") and target_path != "/"
                           else target_path)
        match = ACTION_PATH_RE.fullmatch(target_path)
        pr = None
        action = ACTION_EXACT.get(normalized_path)
        if match:
            pr = int(match.group(1))
            action = match.group(2)
        if action is None:
            self._send_json(404, {
                "ok": False, "code": "not_found", "message": "not found"})
            return

        key_values = self.headers.get_all("Idempotency-Key") or []
        idem_key = (dashboard_actions._safe_text(key_values[0].strip(), 128)
                    if len(key_values) == 1 else None)
        audit_target = str(pr) if pr is not None else ""
        config = None
        lock_key = None
        acquired = False
        try:
            config = dashboard_actions.load_config(self.server.config_path)
            dashboard_actions.validate_origin(self.headers, config=config)
            dashboard_actions.validate_csrf(self.headers, self.server.csrf_token)
            client_key = (self.client_address[0]
                          if self.client_address else "local")
            if not self.server.allow_mutation(client_key):
                raise dashboard_actions.ActionError(
                    429, "rate_limited",
                    "too many action attempts; try again shortly")
            content_types = self.headers.get_all("Content-Type") or []
            if (len(content_types) != 1
                    or content_types[0].split(";", 1)[0].strip().lower()
                    != "application/json"):
                raise dashboard_actions.ActionError(
                    415, "unsupported_media_type",
                    "Content-Type must be application/json")
            lengths = self.headers.get_all("Content-Length") or []
            if (self.headers.get("Transfer-Encoding") or len(lengths) > 1
                    or self.headers.get("Expect")):
                raise dashboard_actions.ActionError(
                    400, "validation_failed", "invalid request length")
            try:
                length = int(lengths[0]) if lengths else 0
            except (TypeError, ValueError):
                raise dashboard_actions.ActionError(
                    400, "validation_failed", "invalid Content-Length") from None
            if length < 0:
                raise dashboard_actions.ActionError(
                    400, "validation_failed", "invalid Content-Length")
            if length > dashboard_actions.MAX_BODY_BYTES:
                raise dashboard_actions.ActionError(
                    413, "payload_too_large", "request body exceeds 64 KiB")
            raw = self.rfile.read(length) if length else b""
            if len(raw) != length:
                raise dashboard_actions.ActionError(
                    400, "validation_failed", "incomplete request body")
            try:
                text = raw.decode("utf-8")
                payload = json.loads(text) if text.strip() else None
            except (UnicodeError, ValueError):
                raise dashboard_actions.ActionError(
                    400, "validation_failed", "invalid JSON body") from None
            idem_key = dashboard_actions.idempotency_key(self.headers)
            params = dashboard_actions.validate_payload(action, payload, pr=pr)
            body_hash = dashboard_actions.canonical_body_hash(payload)
            cache_key = (normalized_path, idem_key)
            if self._replay_idempotent(cache_key, body_hash):
                return
            if action in ("hold", "unhold"):
                audit_target = params["company"]
                lock_key = "company:" + " ".join(
                    params["company"].split()).casefold()
            elif action == "run":
                audit_target = params["lane"]
                lock_key = "pipeline:run"
            else:
                lock_key = "application:%d" % pr
            if config is None:
                raise dashboard_actions.ActionError(
                    503, "config_unavailable",
                    "jobpipe config is unavailable; run jobpipe init")
            if not self.server.acquire_action_target(lock_key):
                raise dashboard_actions.ActionError(
                    409, "busy",
                    "another action is already running for this target")
            acquired = True
            if self._replay_idempotent(cache_key, body_hash):
                return
            try:
                result = dashboard_actions.execute(action, params, config)
                self.server.invalidate_view_cache()
            except dashboard_actions.ActionError as exc:
                body = self._action_error_body(exc)
                self._record_audit(
                    action, audit_target, idem_key, False, exc.code,
                    exc.message, config)
                self._write_response(
                    exc.status, "application/json; charset=utf-8", body)
                return
            result_ok = bool(result.get("ok", True))
            body = dashboard._safe_json_response(
                _plain_view_value(result)).encode("utf-8")
            self._store_idempotency(cache_key, body_hash, 200, body)
            note = params.get("note") or params.get("reason")
            self._record_audit(
                action, audit_target, idem_key, result_ok,
                None if result_ok else "action_failed", note, config)
            self._write_response(200, "application/json; charset=utf-8", body)
        except dashboard_actions.ActionError as exc:
            if exc.code != "forbidden_origin":
                self._record_audit(
                    action, audit_target, idem_key, False, exc.code,
                    exc.message, config)
            self._write_response(
                exc.status, "application/json; charset=utf-8",
                self._action_error_body(exc))
        except Exception:
            self._record_audit(
                action, audit_target, idem_key, False, "internal_error",
                "action failed", config)
            self._write_response(
                500, "application/json; charset=utf-8",
                dashboard._safe_json_response({
                    "ok": False, "code": "internal_error",
                    "message": "action failed"}).encode("utf-8"))
        finally:
            if acquired and lock_key is not None:
                self.server.release_action_target(lock_key)

    def do_PUT(self):
        self.send_error(405)

    def do_PATCH(self):
        self.send_error(405)

    def do_DELETE(self):
        self.send_error(405)

    def do_OPTIONS(self):
        self.send_error(405)

    def do_TRACE(self):
        self.send_error(405)

    def do_CONNECT(self):
        self.send_error(405)


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT,
                        help="loopback port (default: %(default)s)")
    parser.add_argument("--db", default=None,
                        help="projection database path; read-only")
    parser.add_argument("--enable-actions", action="store_true",
                        help="enable opt-in CSRF-protected POST actions under "
                             "/jobs/api/v1/ (default: GET-only)")
    parser.add_argument("--config", default=None,
                        help="jobpipe config.yaml path used by enabled actions")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.port < 0 or args.port > 65535:
        print("dashboard_server: port must be between 0 and 65535", file=sys.stderr)
        return 2
    try:
        server = DashboardHTTPServer(
            (HOST, args.port), DashboardHandler, db_path=args.db,
            actions_enabled=args.enable_actions, config_path=args.config)
    except (OSError, ValueError):
        print("dashboard_server: could not bind the private loopback endpoint",
              file=sys.stderr)
        return 2
    actual_port = server.server_address[1]
    print("dashboard_server: listening on http://{}:{}/".format(HOST, actual_port),
          file=sys.stderr)
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
