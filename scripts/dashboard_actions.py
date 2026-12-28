"""Action service helpers for the opt-in dashboard write surface.

The HTTP layer only validates shape, CSRF, origin, idempotency and locking.
Every state change goes through ``jobpipe.control`` functions, which own the
queue locks, gates.yaml lock and shadow-policy sync.
"""
import hashlib
import hmac
import json
import os
import re
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from urllib.parse import urlsplit

import dashboard_state as state_reader

MAX_BODY_BYTES = 64 * 1024
MAX_NOTE_CHARS = 1000
MAX_ACTIONS_FILE_BYTES = 512 * 1024
MAX_AUDIT_LIMIT = 200
ACTION_CAPABILITY_KEYS = (
    "drop", "retry", "reconcile", "hold", "unhold", "run", "approve_merge")
RUN_LANES = ("discover", "rank", "tailor", "automerge", "enqueue", "shadow-diff")
ACTIONS_LOG_NAME = "actions.jsonl"
CSRF_COOKIE_NAME = "jobpipe_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"
MUTATION_RATE_LIMIT = 60
MUTATION_RATE_WINDOW_SECONDS = 60
DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "::1")

_AUDIT_LOCK = threading.Lock()
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class ActionError(Exception):
    """A refused action request with an HTTP status and stable code."""

    def __init__(self, status, code, message, hint=None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.hint = hint


def _modules():
    try:
        from jobpipe import config as jobpipe_config, control, db, states
        from jobpipe.adapters import AdapterError
        return jobpipe_config, control, db, states, AdapterError
    except ImportError:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
        from jobpipe import config as jobpipe_config, control, db, states
        from jobpipe.adapters import AdapterError
        return jobpipe_config, control, db, states, AdapterError


def _safe_text(value, limit=500):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    text = _CONTROL_CHARS.sub(" ", value).strip()
    return text[:limit]


def _one_header(headers, name):
    values = headers.get_all(name) if hasattr(headers, "get_all") else None
    if values is None:
        value = headers.get(name) if hasattr(headers, "get") else None
        return value
    if len(values) > 1:
        raise ActionError(403, "forbidden_origin", "repeated security header")
    return values[0] if values else None


def utc_timestamp():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical_body_hash(payload):
    """Stable SHA-256 of a validated JSON object for idempotency binding."""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def _config_list(config, key):
    if config is None:
        return []
    values = getattr(config, "values", None)
    if isinstance(values, dict):
        value = values.get(key)
    elif isinstance(config, dict):
        value = config.get(key)
    else:
        try:
            value = config[key]
        except Exception:
            value = None
    if not isinstance(value, (list, tuple)):
        return []
    return [item.strip() for item in value
            if isinstance(item, str) and item.strip()]


def load_config(explicit=None):
    """Return the jobpipe config, or None when it cannot be loaded."""
    try:
        config_module, _control, _db, _states, _adapter = _modules()
        return config_module.load(explicit)
    except Exception:
        return None


def action_capabilities(config, enabled):
    capabilities = {key: False for key in ACTION_CAPABILITY_KEYS}
    if not enabled or config is None:
        return capabilities
    flat = not config.local
    capabilities.update({
        "drop": flat,
        "retry": flat,
        "reconcile": flat,
        "hold": True,
        "unhold": True,
        "run": True,
        "approve_merge": bool(flat and config["auto_merge"]),
    })
    return capabilities


def audit_directory(config, config_path=None):
    if config is not None:
        return config["data_dir"]
    paths = state_reader.resolve_paths(config)
    return paths["data_dir"] if paths else state_reader._default_runtime_path("")


def actor_from_headers(headers):
    value = _safe_text(headers.get("Tailscale-User-Login") if headers else None, 200)
    return value or "local"


def append_audit(data_dir, entry):
    """Append one bounded JSON line to actions.jsonl; never log headers or secrets."""
    if not data_dir:
        return
    record = {
        "timestamp": utc_timestamp(),
        "actor": _safe_text(entry.get("actor"), 200) or "local",
        "action": _safe_text(entry.get("action"), 40) or "unknown",
        "target": _safe_text(entry.get("target"), 200) or "",
        "idempotency_key": _safe_text(entry.get("idempotency_key"), 128),
        "ok": bool(entry.get("ok")),
        "error_code": _safe_text(entry.get("error_code"), 80),
        "note": _safe_text(entry.get("note"), MAX_NOTE_CHARS),
    }
    line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    path = os.path.join(data_dir, ACTIONS_LOG_NAME)
    try:
        with _AUDIT_LOCK:
            os.makedirs(data_dir, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
    except OSError:
        return


def read_audit(data_dir, limit=25):
    """Return recent actions.jsonl entries, newest first, safely bounded."""
    if not data_dir:
        return []
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 25
    limit = max(1, min(limit, MAX_AUDIT_LIMIT))
    path = os.path.join(data_dir, ACTIONS_LOG_NAME)
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            start = max(0, size - MAX_ACTIONS_FILE_BYTES)
            handle.seek(start)
            blob = handle.read(MAX_ACTIONS_FILE_BYTES)
    except OSError:
        return []
    text = blob.decode("utf-8", "replace")
    lines = text.splitlines()
    if start > 0 and lines:
        lines = lines[1:]
    entries = []
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            item = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(item, dict):
            continue
        timestamp = _safe_text(item.get("timestamp"), 40)
        entries.append({
            "timestamp": timestamp,
            "actor": _safe_text(item.get("actor"), 200) or "local",
            "action": _safe_text(item.get("action"), 40) or "unknown",
            "target": _safe_text(item.get("target"), 200) or "",
            "idempotency_key": _safe_text(item.get("idempotency_key"), 128),
            "ok": bool(item.get("ok")),
            "error_code": _safe_text(item.get("error_code"), 80),
            "note": _safe_text(item.get("note"), MAX_NOTE_CHARS),
        })
        if len(entries) >= limit:
            break
    return entries


def _reject_origin(message="request origin is not allowed"):
    raise ActionError(403, "forbidden_origin", message)


def _parse_host_token(value, message="invalid request host"):
    """Parse Host or an allowed host entry, raising 403 instead of ValueError."""
    if not isinstance(value, str) or len(value) > 255:
        _reject_origin(message)
    text = value.strip()
    if (not text or text.endswith(":")
            or any(char in text for char in "/?#@\\ \t\r\n,;%\"'()<>")):
        _reject_origin(message)
    candidate = text
    if not candidate.startswith("[") and candidate.count(":") > 1:
        candidate = "[" + candidate + "]"
    try:
        parsed = urlsplit("//" + candidate)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        _reject_origin(message)
    if (not hostname or parsed.username is not None
            or parsed.password is not None or parsed.path not in ("", "/")
            or parsed.query or parsed.fragment):
        _reject_origin(message)
    if port is not None and not 1 <= port <= 65535:
        _reject_origin(message)
    return hostname.casefold().rstrip("."), port


def _parse_origin_token(value):
    if not isinstance(value, str) or len(value) > 512:
        _reject_origin("invalid request origin")
    text = value.strip()
    if (not text or text.lower() == "null" or text.endswith(":")
            or any(ord(char) < 32 or ord(char) == 127 for char in text)):
        _reject_origin("invalid request origin")
    try:
        parsed = urlsplit(text)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        _reject_origin("invalid request origin")
    scheme = parsed.scheme.lower()
    if (scheme not in ("http", "https") or not hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
        _reject_origin("invalid request origin")
    if port is not None and not 1 <= port <= 65535:
        _reject_origin("invalid request origin")
    host = hostname.casefold().rstrip(".")
    effective = port if port is not None else (443 if scheme == "https" else 80)
    return scheme, host, effective


def _allowed_host_entries(config=None, extra=None, include_defaults=True):
    entries = []
    values = list(DEFAULT_ALLOWED_HOSTS) if include_defaults else []
    configured = _config_list(config, "dashboard.allowed_hosts")
    if extra is not None:
        configured = list(configured) + list(extra)
    for value in values + configured:
        try:
            entries.append(_parse_host_token(value, "invalid allowed host"))
        except ActionError:
            continue
    return entries


def _allowed_origin_entries(config=None, extra=None):
    entries = []
    configured = _config_list(config, "dashboard.allowed_origins")
    if extra is not None:
        configured = list(configured) + list(extra)
    for value in configured:
        try:
            entries.append(_parse_origin_token(value))
        except ActionError:
            continue
    return entries


def _host_allowed(hostname, port, entries):
    for allowed_host, allowed_port in entries:
        if allowed_host == hostname and (
                allowed_port is None or allowed_port == port):
            return True
    return False


def validate_origin(headers, allowed_hosts=None, allowed_origins=None,
                    config=None):
    """Enforce a Host and Origin allowlist; reject cross-origin mutations."""
    fetch_site = _one_header(headers, "Sec-Fetch-Site")
    if fetch_site is not None:
        if fetch_site.strip().lower() not in ("same-origin", "none"):
            _reject_origin("cross-site action requests are refused")
    host_header = _one_header(headers, "Host")
    if not host_header:
        _reject_origin("request has no Host header")
    host_host, host_port = _parse_host_token(host_header)
    host_entries = _allowed_host_entries(config, allowed_hosts)
    if not _host_allowed(host_host, host_port, host_entries):
        _reject_origin("request Host is not allowlisted")
    origin = _one_header(headers, "Origin")
    if origin is None:
        return True
    scheme, origin_host, origin_port = _parse_origin_token(origin)
    origin_entries = _allowed_origin_entries(config, allowed_origins)
    if (scheme, origin_host, origin_port) in origin_entries:
        return True
    same_host = origin_host == host_host
    if host_port is not None:
        port_matches = origin_port == host_port
    else:
        port_matches = origin_port == (443 if scheme == "https" else 80)
    if not (same_host and port_matches and _host_allowed(
            origin_host, origin_port, host_entries)):
        _reject_origin("cross-origin action requests are refused")
    return True


def validate_csrf(headers, expected_token):
    """Require the X-CSRF-Token header to match the jobpipe_csrf cookie."""
    header = _one_header(headers, CSRF_HEADER_NAME)
    cookie = _one_header(headers, "Cookie")
    token = None
    if cookie:
        for part in cookie.split(";"):
            name, sep, value = part.strip().partition("=")
            if sep and name == CSRF_COOKIE_NAME:
                token = value.strip().strip('"')
                break
    if not header or not token or not expected_token:
        raise ActionError(403, "csrf_failed", "missing action CSRF token")
    expected = expected_token.encode("utf-8")
    header_ok = hmac.compare_digest(header.encode("utf-8"), expected)
    cookie_ok = hmac.compare_digest(token.encode("utf-8"), expected)
    if not (header_ok and cookie_ok):
        raise ActionError(403, "csrf_failed", "action CSRF token does not match")
    return True


def idempotency_key(headers):
    values = headers.get_all("Idempotency-Key") if hasattr(headers, "get_all") else None
    if values is None:
        value = headers.get("Idempotency-Key") if hasattr(headers, "get") else None
    else:
        if len(values) > 1:
            raise ActionError(400, "validation_failed", "repeated Idempotency-Key header")
        value = values[0] if values else None
    if value is None or not value.strip():
        raise ActionError(400, "idempotency_key_required",
                          "Idempotency-Key header is required")
    text = value.strip()
    if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", text):
        raise ActionError(400, "validation_failed", "invalid Idempotency-Key header")
    return text


def _require_str(payload, field, required=True, limit=MAX_NOTE_CHARS, default=""):
    if field not in payload:
        if required:
            raise ActionError(400, "validation_failed", "%s is required" % field)
        return default
    value = payload[field]
    if value is None and not required:
        return None
    if not isinstance(value, str):
        raise ActionError(400, "validation_failed", "%s must be text" % field)
    text = " ".join(value.split()) if limit == MAX_NOTE_CHARS else value.strip()
    if not text:
        if required:
            raise ActionError(400, "validation_failed", "%s must be non-empty" % field)
        return default
    if len(text) > limit:
        raise ActionError(400, "validation_failed",
                          "%s must be at most %d characters" % (field, limit))
    if _CONTROL_CHARS.search(text):
        raise ActionError(400, "validation_failed",
                          "%s must not contain control characters" % field)
    return text


def validate_payload(action, payload, pr=None):
    if not isinstance(payload, dict):
        raise ActionError(400, "validation_failed", "request body must be a JSON object")
    if action in ("drop", "retry"):
        allowed = {"note"}
        required = {"note"} if action == "drop" else set()
    elif action == "reconcile":
        allowed = {"outcome", "note"}
        required = {"outcome"}
    elif action == "hold":
        allowed = {"company", "until", "reason"}
        required = {"company"}
    elif action == "unhold":
        allowed = {"company"}
        required = {"company"}
    elif action == "run":
        allowed = {"lane", "apply"}
        required = {"lane"}
    else:
        raise ActionError(404, "not_found", "unknown action")
    unknown = sorted(set(payload) - allowed)
    if unknown:
        raise ActionError(
            400, "validation_failed", "unknown field: %s" % ", ".join(unknown))
    missing = sorted(required - set(payload))
    if missing:
        raise ActionError(400, "validation_failed",
                          "%s is required" % ", ".join(missing))
    if action in ("drop", "retry"):
        note = _require_str(payload, "note", required=(action == "drop"))
        return {"pr": pr, "note": note or ""}
    if action == "reconcile":
        outcome = _require_str(payload, "outcome", limit=32)
        if outcome not in ("sent", "not_sent"):
            raise ActionError(
                400, "validation_failed", "outcome must be sent or not_sent")
        note = _require_str(payload, "note", required=False, limit=MAX_NOTE_CHARS)
        return {"pr": pr, "outcome": outcome, "note": note or ""}
    if action == "hold":
        company = _require_str(payload, "company", limit=200)
        until = _optional_text(payload, "until", 32)
        reason = _optional_text(payload, "reason", MAX_NOTE_CHARS)
        return {"company": company, "until": until, "reason": reason}
    if action == "unhold":
        company = _require_str(payload, "company", limit=200)
        return {"company": company}
    if action == "run":
        lane = _require_str(payload, "lane", limit=40)
        if lane not in RUN_LANES:
            raise ActionError(
                400, "validation_failed",
                "lane must be one of: %s" % ", ".join(RUN_LANES))
        apply = payload.get("apply", False)
        if not isinstance(apply, bool):
            raise ActionError(400, "validation_failed", "apply must be true or false")
        if apply and lane != "automerge":
            raise ActionError(
                400, "invalid_argument", "apply only applies to the automerge lane")
        return {"lane": lane, "apply": apply}


def _optional_text(payload, field, limit):
    if field not in payload or payload[field] is None:
        return None
    value = payload[field]
    if not isinstance(value, str):
        raise ActionError(400, "validation_failed", "%s must be text" % field)
    text = value.strip()
    if not text:
        raise ActionError(400, "validation_failed", "%s must be non-empty" % field)
    if len(text) > limit:
        raise ActionError(400, "validation_failed",
                          "%s must be at most %d characters" % (field, limit))
    if _CONTROL_CHARS.search(text):
        raise ActionError(400, "validation_failed",
                          "%s must not contain control characters" % field)
    return text


def _map_control_error(exc):
    code = str(getattr(exc, "code", None) or "action_failed")
    status = {
        "invalid_argument": 400,
        "invalid_arguments": 400,
        "unknown_lane": 400,
        "validation_failed": 400,
        "not_found": 404,
        "invalid_transition": 409,
        "outcome_unknown": 409,
        "browser_owner_active": 409,
        "state_changed": 409,
        "busy": 409,
        "duplicate_hold": 409,
        "approval_mode_local": 409,
        "approval_mode_github": 409,
        "auto_merge_disabled": 409,
        "capability_disabled": 409,
        "action_not_allowed": 409,
        "shadow_db_invalid": 409,
        "gates_locked": 409,
        "queue_error": 409,
        "run_failed": 409,
        "queue_unavailable": 503,
        "run_timeout": 504,
        "malformed_gates": 500,
    }.get(code, 409 if code.endswith("_error") else 500)
    message = _safe_text(str(exc), 500) or "action failed"
    hint = _safe_text(getattr(exc, "hint", None), 300)
    return ActionError(status, code, message, hint)


def execute(action, params, config):
    """Call the matching jobpipe.control function and return a JSON-safe result."""
    config_module, control, db_module, states, adapter_error = _modules()
    try:
        if action == "drop":
            item = control.drop(config, params["pr"], params["note"])
            return {"ok": True, "action": "drop", "pr": params["pr"], "item": item}
        if action == "retry":
            item = control.retry(config, params["pr"], params["note"])
            return {"ok": True, "action": "retry", "pr": params["pr"], "item": item}
        if action == "reconcile":
            item, warnings = control.reconcile(
                config, params["pr"], params["outcome"], params["note"])
            return {
                "ok": True, "action": "reconcile", "pr": params["pr"],
                "outcome": params["outcome"], "status": item.get("status"),
                "item": item, "warnings": warnings,
            }
        if action == "hold":
            result = control.hold(
                config, params["company"], until=params["until"],
                reason=params["reason"])
            return {
                "ok": True, "action": "hold", "company": result["company"],
                "until": result["until"], "updated": result["updated"],
                "entry": result["entry"], "policy": result["policy"],
                "warnings": result["warnings"],
            }
        if action == "unhold":
            result = control.unhold(config, params["company"])
            return {
                "ok": True, "action": "unhold", "company": result["company"],
                "removed": result["removed"], "policy": result["policy"],
                "warnings": result["warnings"],
            }
        if action == "run":
            result = control.run_lane_command(
                config, params["lane"], params["apply"])
            return {
                "ok": bool(result["ok"]), "action": "run", "lane": result["lane"],
                "apply": bool(result["apply"]),
                "returncode": result["returncode"],
            }
    except control.ControlError as exc:
        raise _map_control_error(exc) from None
    except config_module.ConfigError as exc:
        raise ActionError(503, "config_unavailable", _safe_text(str(exc), 300)
                          or "config unavailable") from None
    except states.TransitionError as exc:
        raise ActionError(409, "invalid_transition", _safe_text(str(exc), 300)
                          or "invalid state transition") from None
    except adapter_error as exc:
        text = str(exc)
        if "auto_merge: true" in text:
            raise ActionError(409, "auto_merge_disabled", _safe_text(text, 300)) from None
        if "approval: local" in text or "without GitHub" in text:
            raise ActionError(409, "approval_mode_local", _safe_text(text, 300)) from None
        raise ActionError(409, "adapter_error", _safe_text(text, 300)) from None
    except (db_module.DatabaseError, sqlite3.Error):
        raise ActionError(500, "database_error", "state database is unavailable") from None
    except OSError:
        raise ActionError(500, "io_error", "state files could not be updated") from None
    except ValueError as exc:
        raise ActionError(400, "validation_failed", _safe_text(str(exc), 300)
                          or "invalid action input") from None
    raise ActionError(404, "not_found", "unknown action")
