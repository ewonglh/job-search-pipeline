"""Safe read-only helpers for dashboard flat state and setup checks.

Every reader is bounded and returns a status instead of raising on a missing,
unreadable or malformed file, so an empty or demo config still renders. No
environment values, tokens or notification settings are returned.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from datetime import date, datetime
from urllib.parse import urlsplit

MAX_FILE_BYTES = 2 * 1024 * 1024
BAN_FROM = "2099-01-01"
DEFAULT_TIMEZONE = "Asia/Singapore"
QUEUE_STATUSES = (
    "queued", "in_progress", "submitted", "failed", "blocked",
    "outcome_unknown", "skipped", "retry_later", "retired")

_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_-]*$")
_INT_RE = re.compile(r"[+-]?(?:0|[1-9][0-9]*)$")


def _jobpipe_modules():
    """Import jobpipe lazily and make a checkout importable from scripts/."""
    try:
        from jobpipe import __version__, config, doctor
        return __version__, config, doctor
    except ImportError:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)
        from jobpipe import __version__, config, doctor
        return __version__, config, doctor


def _default_runtime_path(filename):
    base = os.path.join(os.path.expanduser("~"), ".local", "state",
                        "job-search-pipeline")
    return os.path.join(base, filename) if filename else base


def _clean_path(value):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        return None
    try:
        return os.path.abspath(os.path.expanduser(value.strip()))
    except (OSError, ValueError):
        return None


def _env_path(name):
    return _clean_path(os.environ.get(name))


def load_config():
    try:
        _version, config_module, _doctor = _jobpipe_modules()
        return config_module.load()
    except Exception:
        return None


def resolve_paths(config=None):
    """Resolve config, data and flat state files the same way the lanes do."""
    if config is None:
        config = load_config()
    if config is not None:
        data_dir = _clean_path(config["data_dir"])
        config_path = _clean_path(getattr(config, "path", None))
        gates_default = _clean_path(config["gates"])
    else:
        data_dir = _default_runtime_path("")
        config_path = None
        gates_default = _clean_path(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "gates.yaml"))
    if data_dir is None:
        data_dir = _default_runtime_path("")
    gates = _env_path("JOBSEARCH_GATES") or gates_default
    skipped = (_env_path("JOBSEARCH_SKIPPED")
               or os.path.join(data_dir, "skipped.yaml"))
    deadlines = (_env_path("JOBSEARCH_DEADLINES")
                 or os.path.join(data_dir, "deadlines.yaml"))
    if config is not None:
        automerge_default = _clean_path(config.env().get("ORCA_AUTOMERGE_STATE"))
    else:
        automerge_default = None
    automerge = (_env_path("ORCA_AUTOMERGE_STATE")
                 or automerge_default
                 or _clean_path(os.path.join(
                     os.path.expanduser("~"), ".local", "state",
                     "orca-pipelines", "automerge-state.json")))
    queue = (_env_path("JOBSEARCH_QUEUE")
             or os.path.join(data_dir, "queue.yaml"))
    return {
        "config": config,
        "config_path": config_path,
        "data_dir": data_dir,
        "gates": gates,
        "skipped": skipped,
        "deadlines": deadlines,
        "automerge": automerge,
        "queue": queue,
    }


def _default_timezone(config=None):
    if config is not None:
        zone = config["timezone"]
        if isinstance(zone, str) and zone.strip():
            return zone.strip()
    zone = os.environ.get("JOBSEARCH_TIMEZONE")
    return zone.strip() if isinstance(zone, str) and zone.strip() else DEFAULT_TIMEZONE


def jobpipe_version():
    try:
        version, _config, _doctor = _jobpipe_modules()
        return version
    except Exception:
        return "unknown"


def _read_text(path):
    if not path:
        return None, "missing"
    try:
        stat = os.stat(path)
        if not os.path.isfile(path):
            return None, "unreadable"
        if stat.st_size > MAX_FILE_BYTES:
            return None, "unreadable"
        with open(path, encoding="utf-8") as handle:
            return handle.read(MAX_FILE_BYTES + 1), "ok"
    except FileNotFoundError:
        return None, "missing"
    except (OSError, UnicodeError):
        return None, "unreadable"


def _strip_comment(line):
    quote = None
    out = []
    index = 0
    while index < len(line):
        char = line[index]
        if quote:
            out.append(char)
            if char == quote:
                if quote == "'" and index + 1 < len(line) and line[index + 1] == "'":
                    out.append("'")
                    index += 2
                    continue
                quote = None
            elif char == "\\" and quote == '"' and index + 1 < len(line):
                out.append(line[index + 1])
                index += 2
                continue
        else:
            if char in "\"'":
                quote = char
                out.append(char)
            elif char == "#" and (index == 0 or line[index - 1].isspace()):
                break
            else:
                out.append(char)
        index += 1
    return "".join(out).rstrip()


def _parse_inline_list(text, label, line_no):
    body = text[1:-1].strip()
    items, current, quote = [], [], None
    index = 0
    while index < len(body):
        char = body[index]
        if quote:
            current.append(char)
            if char == quote:
                if quote == "'" and index + 1 < len(body) and body[index + 1] == "'":
                    current.append("'")
                    index += 2
                    continue
                quote = None
            elif char == "\\" and quote == '"' and index + 1 < len(body):
                current.append(body[index + 1])
                index += 2
                continue
        elif char in "\"'":
            quote = char
            current.append(char)
        elif char == ",":
            item = "".join(current).strip()
            if not item:
                raise ValueError("%s:%d: empty list item" % (label, line_no))
            items.append(_parse_scalar(item, label, line_no))
            current = []
        else:
            current.append(char)
        index += 1
    if quote:
        raise ValueError("%s:%d: unclosed quoted list item" % (label, line_no))
    item = "".join(current).strip()
    if item:
        items.append(_parse_scalar(item, label, line_no))
    elif items:
        raise ValueError("%s:%d: trailing comma in list" % (label, line_no))
    return items


def _parse_scalar(text, label, line_no):
    text = text.strip()
    if text in ("", "~", "null"):
        return None
    if text.startswith("'"):
        if not re.fullmatch(r"'(?:[^']|'')*'", text, re.S):
            raise ValueError("%s:%d: malformed quoted string" % (label, line_no))
        return text[1:-1].replace("''", "'")
    if text.startswith('"'):
        try:
            value = json.loads(text)
        except ValueError:
            raise ValueError("%s:%d: malformed quoted string" % (label, line_no)) from None
        if not isinstance(value, str):
            raise ValueError("%s:%d: expected a quoted string" % (label, line_no))
        return value
    if text.startswith("["):
        if not text.endswith("]"):
            raise ValueError("%s:%d: unclosed list" % (label, line_no))
        return _parse_inline_list(text, label, line_no)
    if text[0] in "&*!{}%@`,?" or text.startswith("- "):
        raise ValueError("%s:%d: unsupported YAML syntax" % (label, line_no))
    if ": " in text or text.endswith(":"):
        raise ValueError("%s:%d: quote a value that contains a colon" % (label, line_no))
    if text in ("true", "false"):
        return text == "true"
    if _INT_RE.match(text):
        return int(text)
    return text


def _split_key(item, label, line_no):
    if ":" not in item:
        raise ValueError("%s:%d: expected key: value" % (label, line_no))
    key, value = item.split(":", 1)
    key = key.strip()
    if not _KEY_RE.match(key):
        raise ValueError("%s:%d: invalid field name" % (label, line_no))
    return key, value.strip()


def _parse_flat_rows(text, label="file"):
    """Parse the flat list-of-mappings YAML subset used by state files."""
    rows, current, saw_empty = [], None, False
    current_indent = 0
    lines = text.splitlines()
    index = 0

    def assign(row, key, raw_value, field_indent, line_no, next_index):
        if key in row:
            raise ValueError("%s:%d: duplicate field %s" % (label, line_no, key))
        if raw_value in (">", ">-", ">+", "|", "|-", "|+"):
            collected = []
            cursor = next_index
            while cursor < len(lines):
                raw_line = lines[cursor]
                clean = _strip_comment(raw_line)
                if not clean.strip():
                    collected.append("")
                    cursor += 1
                    continue
                indent = len(raw_line) - len(raw_line.lstrip(" "))
                if indent <= field_indent:
                    break
                collected.append(raw_line)
                cursor += 1
            non_blank = [line for line in collected if line.strip()]
            base = min((len(line) - len(line.lstrip(" ")) for line in non_blank),
                       default=field_indent + 2)
            content = [(line[base:] if line.strip() else "").rstrip()
                       for line in collected]
            while content and not content[-1]:
                content.pop()
            while content and not content[0]:
                content.pop(0)
            if raw_value.startswith(">"):
                paragraphs, current_paragraph = [], []
                for line in content:
                    if line.strip():
                        current_paragraph.append(line.strip())
                    elif current_paragraph:
                        paragraphs.append(" ".join(current_paragraph))
                        current_paragraph = []
                if current_paragraph:
                    paragraphs.append(" ".join(current_paragraph))
                row[key] = "\n".join(paragraphs)
            else:
                row[key] = "\n".join(content)
            return cursor
        row[key] = _parse_scalar(raw_value, label, line_no)
        return next_index

    while index < len(lines):
        raw = lines[index]
        line_no = index + 1
        if "\t" in raw:
            raise ValueError("%s:%d: tabs are not supported" % (label, line_no))
        clean = _strip_comment(raw)
        stripped = clean.strip()
        if not stripped or stripped in ("---", "..."):
            index += 1
            continue
        if stripped == "[]":
            if rows or current is not None or saw_empty:
                raise ValueError("%s:%d: mixed empty and populated list" % (label, line_no))
            saw_empty = True
            index += 1
            continue
        if saw_empty:
            raise ValueError("%s:%d: content after empty list" % (label, line_no))
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.startswith("- "):
            current = {}
            current_indent = indent
            rows.append(current)
            item = clean[indent + 2:]
            key, value = _split_key(item, label, line_no)
            index = assign(current, key, value, indent + 2, line_no, index + 1)
        elif current is not None and indent > current_indent and indent >= 2:
            item = clean[indent:]
            key, value = _split_key(item, label, line_no)
            index = assign(current, key, value, indent, line_no, index + 1)
        else:
            raise ValueError("%s:%d: expected a flat list mapping" % (label, line_no))
    return [] if saw_empty else rows


def _stable_id(prefix, parts):
    joined = "\0".join(str(part) for part in parts)
    return prefix + "-" + hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def _text(value, limit=300):
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        return None
    cleaned = " ".join(str(value).split())
    if not cleaned:
        return None
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 1] + "\u2026"


def _safe_url(value):
    """Return an absolute HTTP(S) URL, excluding credentials and controls."""
    if not isinstance(value, str) or any(
            ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme.lower() not in ("http", "https")
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None):
            return None
        return value
    except ValueError:
        return None


def _valid_day(value):
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def load_gates(path=None, today=None):
    config = load_config() if path is None else None
    path = path or resolve_paths(config)["gates"]
    text, status = _read_text(path)
    if status != "ok":
        return {"status": status, "path": path, "holds": []}
    try:
        rows = _parse_flat_rows(text, "gates.yaml")
    except ValueError:
        return {"status": "malformed", "path": path, "holds": []}
    day = (today or date.today()).isoformat()
    holds = []
    for row in rows:
        aliases = row.get("company_aliases") or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if not isinstance(aliases, list):
            return {"status": "malformed", "path": path, "holds": []}
        aliases = [str(alias).strip() for alias in aliases
                   if isinstance(alias, (str, int, float))
                   and not isinstance(alias, bool) and str(alias).strip()]
        host = row.get("host")
        host = (host.strip().lower().strip(".")
                if isinstance(host, str) and host.strip() else None)
        if not aliases and not host:
            return {"status": "malformed", "path": path, "holds": []}
        until_raw = row.get("gate_until")
        until = None
        if until_raw not in (None, ""):
            if not _valid_day(str(until_raw).strip()):
                return {"status": "malformed", "path": path, "holds": []}
            until = str(until_raw).strip()
        banned = until is None or until >= BAN_FROM
        action = "ban" if banned else "hold"
        holds.append({
            "id": _stable_id("hold", [aliases, host, until_raw]),
            "company": aliases[0] if aliases else host,
            "aliases": aliases,
            "host": host,
            "action": action,
            "until": None if banned else until,
            "permanent": banned,
            "reason": _text(row.get("reason"), 300) or "",
            "active": banned or until >= day,
            "origin": "gates_yaml",
        })
    return {"status": "ok", "path": path, "holds": holds}


def load_skips(path=None):
    config = load_config() if path is None else None
    path = path or resolve_paths(config)["skipped"]
    text, status = _read_text(path)
    if status != "ok":
        return {"status": status, "path": path, "items": []}
    try:
        rows = _parse_flat_rows(text, "skipped.yaml")
    except ValueError:
        return {"status": "malformed", "path": path, "items": []}
    items = []
    for row in rows:
        company = _text(row.get("company"), 120)
        role = _text(row.get("role"), 120)
        link = _safe_url(_text(row.get("link"), 500)) or ""
        pr_number = row.get("pr_number")
        if pr_number in ("", None):
            pr_number = None
        elif isinstance(pr_number, int):
            pass
        elif isinstance(pr_number, str) and pr_number.strip().isdigit():
            pr_number = int(pr_number.strip())
        else:
            return {"status": "malformed", "path": path, "items": []}
        if not company and not link and not pr_number:
            return {"status": "malformed", "path": path, "items": []}
        items.append({
            "id": _stable_id("skip", [pr_number, link, company, role]),
            "company": company or "Company unknown",
            "role": role or "Role unknown",
            "link": link,
            "pr_number": pr_number,
            "skipped_at": _text(row.get("skipped_at"), 40),
            "skip_kind": _text(row.get("skip_kind"), 60),
            "reason": _text(row.get("reason"), 300) or "",
            "revisit_if": _text(row.get("revisit_if"), 300),
        })
    return {"status": "ok", "path": path, "items": items}


def load_queue_state(path=None):
    """Read the live queue flat file for read-model overlay; never raises."""
    config = load_config() if path is None else None
    path = path or resolve_paths(config)["queue"]
    text, status = _read_text(path)
    if status != "ok":
        return {"status": status, "path": path, "items": []}
    try:
        rows = _parse_flat_rows(text, "queue.yaml")
    except ValueError:
        return {"status": "malformed", "path": path, "items": []}
    for row in rows:
        if not isinstance(row, dict):
            return {"status": "malformed", "path": path, "items": []}
        status_value = row.get("status", "queued")
        if status_value not in QUEUE_STATUSES:
            return {"status": "malformed", "path": path, "items": []}
    return {"status": "ok", "path": path, "items": rows}


def load_deadlines(path=None):
    config = load_config() if path is None else None
    path = path or resolve_paths(config)["deadlines"]
    text, status = _read_text(path)
    if status != "ok":
        return {"status": status, "path": path, "items": []}
    try:
        rows = _parse_flat_rows(text, "deadlines.yaml")
    except ValueError:
        return {"status": "malformed", "path": path, "items": []}
    items = []
    for row in rows:
        due = row.get("due")
        due_text = str(due).strip() if isinstance(due, (str, int)) else None
        what = _text(row.get("what"), 240) or ""
        where = _text(row.get("where"), 240) or ""
        if not due_text and not what:
            return {"status": "malformed", "path": path, "items": []}
        items.append({
            "id": _stable_id("deadline", [due_text, what, where]),
            "due": due_text,
            "what": what,
            "where": where,
        })
    items.sort(key=lambda item: (item["due"] is None, item["due"] or "",
                                 item["what"].casefold(), item["id"]))
    return {"status": "ok", "path": path, "items": items}


def load_automerge_state(path=None):
    config = load_config() if path is None else None
    path = path or resolve_paths(config)["automerge"]
    text, status = _read_text(path)
    empty = {"status": status, "path": path, "generated_at": None, "open_prs": 0,
             "ready": [], "blocked": [], "merged": [], "merge_errors": []}
    if status != "ok":
        return empty
    try:
        payload = json.loads(text)
    except ValueError:
        empty["status"] = "malformed"
        return empty
    if not isinstance(payload, dict):
        empty["status"] = "malformed"
        return empty

    def number(value):
        if isinstance(value, bool):
            return None
        if isinstance(value, int) and value > 0:
            return value
        if isinstance(value, str) and value.isdigit() and int(value) > 0:
            return int(value)
        return None

    ready = sorted({num for num in (number(item) for item in payload.get("ready", []))
                    if num is not None}) if isinstance(payload.get("ready", []), list) else []
    merged = sorted({num for num in (number(item) for item in payload.get("merged", []))
                     if num is not None}) if isinstance(payload.get("merged", []), list) else []
    blocked = []
    raw_blocked = payload.get("blocked", [])
    if isinstance(raw_blocked, list):
        for item in raw_blocked:
            if not isinstance(item, dict):
                continue
            pr_number = number(item.get("number"))
            blocked.append({
                "number": pr_number,
                "title": _text(item.get("title"), 160) or "",
                "verdict": _text(item.get("verdict"), 40),
                "ready": False,
                "reason": _text(item.get("reason"), 300) or "blocked",
            })
    merge_errors = []
    raw_errors = payload.get("merge_errors", [])
    if isinstance(raw_errors, list):
        for item in raw_errors:
            if isinstance(item, dict):
                merge_errors.append({
                    "number": number(item.get("number")),
                    "title": _text(item.get("title"), 160) or "",
                    "error": _text(item.get("error"), 200) or "",
                })
    open_prs = payload.get("open_prs")
    if isinstance(open_prs, bool) or not isinstance(open_prs, int) or open_prs < 0:
        open_prs = len(blocked) + len(ready)
    return {
        "status": "ok",
        "path": path,
        "generated_at": _text(payload.get("generated_at"), 40),
        "open_prs": open_prs,
        "ready": ready,
        "blocked": blocked,
        "merged": merged,
        "merge_errors": merge_errors,
    }


def load_state(config=None, today=None):
    """Read every flat state file the v1 read models use."""
    if config is None:
        config = load_config()
    paths = resolve_paths(config)
    return {
        "paths": paths,
        "config": paths["config"],
        "today": today or date.today(),
        "gates": load_gates(paths["gates"], today=today),
        "skips": load_skips(paths["skipped"]),
        "deadlines": load_deadlines(paths["deadlines"]),
        "automerge": load_automerge_state(paths["automerge"]),
    }


def collect_doctor():
    """Return structured setup checks without leaking an exception to the API."""
    try:
        _version, _config, doctor = _jobpipe_modules()
        return doctor.collect()
    except Exception as exc:
        return [{
            "id": "doctor",
            "title": "Setup checks",
            "status": "fail",
            "group": "installation",
            "summary": "Setup checks could not run.",
            "hint": None,
            "technical": type(exc).__name__,
        }]


def doctor_groups():
    try:
        _version, _config, doctor = _jobpipe_modules()
        return [tuple(group) for group in doctor.GROUPS]
    except Exception:
        return []


def fingerprint():
    """Cheap cache key for endpoints that read flat state files."""
    paths = resolve_paths()
    parts = []
    for key in ("config_path", "data_dir", "gates", "skipped", "deadlines",
                "automerge", "queue"):
        path = paths.get(key)
        if not path:
            parts.append("%s:missing" % key)
            continue
        if key == "data_dir":
            parts.append("%s:dir" % key)
            continue
        try:
            stat = os.stat(path)
            parts.append("%s:%d:%d" % (key, stat.st_size, stat.st_mtime_ns))
        except OSError:
            parts.append("%s:missing" % key)
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]
