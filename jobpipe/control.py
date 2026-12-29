"""Command-layer helpers for jobpipe's queue controls and company holds.

Queue changes run through ``scripts/queue.py`` so they keep its lock and
dual-write mirror. ``gates.yaml`` is edited line-by-line under its own lock and
through ``write_atomic``, keeping comments and unrelated entries intact, then
imported into the configured shadow database with ``migrate.import_policy``.
"""
import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import date, datetime

from jobpipe import db, migrate, paths
from jobpipe.adapters.vcs.protocol import write_atomic


class ControlError(ValueError):
    """A refused command with a stable machine-readable code."""

    def __init__(self, code, message, hint=None):
        super().__init__(message)
        self.code = code
        self.hint = hint


# ---------------------------------------------------------------- queue controls

RETRYABLE = ("blocked", "failed", "retry_later")
DROP_STATUSES = ("queued", "retry_later", "blocked", "outcome_unknown")
RETIREABLE = ("queued", "retry_later", "failed", "blocked", "outcome_unknown",
              "skipped")
# Kept in sync with scripts/queue.py RETIRED_REASONS.
RETIRED_REASONS = ("posting_closed", "stale_age", "duplicate", "policy_hold",
                   "ineligible", "owner_dropped", "bot_gate", "auth_required")
DASHBOARD_RUN_LANES = ("discover", "rank", "tailor", "automerge", "enqueue",
                       "shadow-diff")
_SENT_RE = re.compile(
    r"\b(submitted|submission received|application received|confirmation number)\b", re.I)
_NOT_SENT_RE = re.compile(
    r"\b(no application|no submission|not submitted|no record|draft only|still in draft|"
    r"submission absent)\b", re.I)
_CONFIRM_RE = re.compile(
    r"\b(submitted|submission received|application received|confirmation|receipt|"
    r"successfully applied|thank you for applying)\b", re.I)
# A sent-evidence note that mentions "no application fee" or "no application ID"
# is not a negated submission. Require a submission verb/object after the
# negative word so those phrases stay valid while real negations are refused.
_NEGATED_SENT_RE = re.compile(
    r"\b(?:"
    r"(?:not|never|did not|didn'?t|was not|wasn'?t|were not|weren'?t|"
    r"has not|hasn'?t|have not|haven'?t|had not|hadn'?t|is not|isn'?t|"
    r"am not)\s+(?:yet\s+)?(?:ever\s+|been\s+)?"
    r"(?:submit(?:ted)?|submission|send|sending|sent|apply|applied|"
    r"application\s+(?:was\s+|has\s+been\s+|is\s+)?(?:submitted|sent|made)|"
    r"applied\s+through)"
    r"|(?:no|without)\s+(?:a\s+|any\s+|an\s+)?"
    r"(?:submission|submit(?:ted|ting)?|sending|"
    r"application\s+(?:was\s+|has\s+been\s+|is\s+)?(?:submitted|sent|made))"
    r")\b",
    re.I)


def _run_queue(config, args):
    script = os.path.join(paths.scripts_dir(), "queue.py")
    return subprocess.run([sys.executable, script] + list(args),
                          env=dict(os.environ, **config.env()),
                          capture_output=True, text=True)


def _queue_message(stderr):
    lines = [line.strip() for line in (stderr or "").splitlines() if line.strip()]
    line = lines[-1] if lines else ""
    for prefix in ("queue: retry failed: ", "queue: retire failed: ",
                   "queue: reconcile blocked: ", "queue: operation failed closed: "):
        if line.startswith(prefix):
            return line[len(prefix):]
    if line.startswith("queue: "):
        return line[7:]
    return line or "queue command failed"


def _classify(message):
    lower = message.lower()
    if "own this browser" in lower or "browser ownership" in lower or "browser owner" in lower:
        return "browser_owner_active"
    if "outcome_unknown" in lower or "unresolved submission" in lower:
        return "outcome_unknown"
    if "must contain exactly one item" in lower or "no item for pr" in lower:
        return "not_found"
    if "credential" in lower or "must be" in lower:
        return "invalid_argument"
    if "applies only" in lower or "requires" in lower:
        return "invalid_transition"
    return "queue_error"


def _queue_error(message):
    code = _classify(message)
    if code == "browser_owner_active":
        return ControlError(
            code, message,
            hint="finish or release the browser owner (queue.py finish-attempt) before "
                 "retrying, retiring or reconciling")
    return ControlError(code, message)


def _queue_rows(config):
    proc = _run_queue(config, ["list", "--json"])
    if proc.returncode:
        raise ControlError("queue_unavailable", _queue_message(proc.stderr))
    try:
        rows = json.loads(proc.stdout)
    except ValueError:
        raise ControlError("queue_unavailable",
                           "queue.py list returned invalid JSON") from None
    if not isinstance(rows, list):
        raise ControlError("queue_unavailable", "queue.py list returned an unexpected shape")
    return rows


def _row_pr(row):
    number = row.get("pr_number")
    if number not in (None, ""):
        try:
            return int(number)
        except (TypeError, ValueError):
            return None
    match = re.search(r"/(\d+)$", str(row.get("pr") or ""))
    return int(match.group(1)) if match else None


def find_row(config, pr):
    """Return the single queue row for ``pr``, or raise a structured error."""
    matches = [row for row in _queue_rows(config) if _row_pr(row) == int(pr)]
    if not matches:
        raise ControlError("not_found", "queue has no item for PR #%s" % pr)
    if len(matches) > 1:
        raise ControlError("not_found", "queue has more than one item for PR #%s" % pr)
    return matches[0]


def _require_queue_mode(config, command):
    if config.local:
        raise ControlError(
            "approval_mode_local",
            "'jobpipe %s' works on the pull-request queue; with 'approval: local' the "
            "SQLite record decides" % command)


def drop(config, pr, note=""):
    """Drop one queued, retry_later, blocked or outcome_unknown row; never a live claim."""
    _require_queue_mode(config, "drop")
    text = " ".join(str(note or "").split())
    if not text:
        raise ControlError("invalid_argument", "note must be non-empty")
    row = find_row(config, pr)
    current = str(row.get("status") or "queued")
    if current not in DROP_STATUSES:
        raise ControlError(
            "invalid_transition",
            "drop applies only to queued, retry_later, blocked or outcome_unknown rows; "
            "PR #%s is %s" % (pr, current))
    proc = _run_queue(
        config, ["drop", "--pr=%d" % int(pr), "--note=%s" % text, "--json"])
    if proc.returncode:
        raise _queue_error(_queue_message(proc.stderr))
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise ControlError("queue_error", "queue.py drop returned invalid JSON") from None


def retry(config, pr, note=""):
    """Requeue one blocked, failed or retry_later row; refuse every other state."""
    _require_queue_mode(config, "retry")
    row = find_row(config, pr)
    current = str(row.get("status") or "queued")
    if (current == "outcome_unknown" or row.get("attempt_state") == "outcome_unknown"
            or row.get("outcome_unknown_at") or row.get("submit_started_at")
            or row.get("submit_started_attempt_id")):
        raise ControlError(
            "outcome_unknown",
            "PR #%s is outcome_unknown; resolve it with reconcile before retrying" % pr,
            hint="jobpipe reconcile --pr %s --outcome sent|not_sent" % pr)
    if current not in RETRYABLE:
        raise ControlError(
            "invalid_transition",
            "retry applies only to blocked, failed or retry_later rows; PR #%s is %s"
            % (pr, current))
    args = ["retry", "--pr=%d" % int(pr)]
    text = " ".join(str(note or "").split())
    if text:
        args.append("--note=%s" % text)
    args.append("--json")
    proc = _run_queue(config, args)
    if proc.returncode:
        raise _queue_error(_queue_message(proc.stderr))
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise ControlError("queue_error", "queue.py retry returned invalid JSON") from None


def retire(config, pr, reason, note=""):
    """Terminally retire one queued, retry_later, failed, blocked, unresolved or skipped row."""
    _require_queue_mode(config, "retire")
    code = " ".join(str(reason or "").split())
    if code not in RETIRED_REASONS:
        raise ControlError(
            "invalid_argument",
            "reason must be one of: %s" % ", ".join(RETIRED_REASONS))
    row = find_row(config, pr)
    current = str(row.get("status") or "queued")
    if current not in RETIREABLE:
        raise ControlError(
            "invalid_transition",
            "retire applies only to queued, retry_later, failed, blocked, "
            "outcome_unknown or skipped rows; PR #%s is %s" % (pr, current))
    args = ["retire", "--pr=%d" % int(pr), "--reason=%s" % code]
    text = " ".join(str(note or "").split())
    if text:
        args.append("--note=%s" % text)
    args.append("--json")
    proc = _run_queue(config, args)
    if proc.returncode:
        raise _queue_error(_queue_message(proc.stderr))
    try:
        return json.loads(proc.stdout)
    except ValueError:
        raise ControlError("queue_error", "queue.py retire returned invalid JSON") from None


def _observation(outcome, note):
    text = " ".join(str(note or "").split())
    if outcome == "sent":
        if len(text) >= 20 and _SENT_RE.search(text):
            return text
        phrase = "owner confirmed the application was submitted"
        return (text.rstrip(" .;") + "; " + phrase + ".") if text else (
            "Owner confirmed the application was submitted for this posting.")
    if len(text) >= 20 and _NOT_SENT_RE.search(text):
        return text
    phrase = "owner confirmed no submission was sent"
    return (text.rstrip(" .;") + "; " + phrase + ".") if text else (
        "Owner confirmed no submission was sent for this posting; return it to the queue.")


def _submission_date(row):
    stamp = str(row.get("outcome_unknown_at") or "")
    if re.match(r"^\d{4}-\d{2}-\d{2}", stamp):
        candidate = stamp[:10]
        try:
            datetime.strptime(candidate, "%Y-%m-%d")
            return candidate
        except ValueError:
            pass
    return date.today().isoformat()


def _sent_summary(row):
    variant = str(row.get("variant") or "").strip()
    if variant:
        return "Resume %s and form answers" % variant
    return "Resume PDF and form answers"


def reconcile(config, pr, outcome, note=""):
    """Resolve one outcome_unknown row through ``queue.py reconcile``.

    Returns ``(updated_row, warnings)``. A resolved row is a success even when
    queue.py returns 1 because snapshot provenance or tracker sync still needs
    follow-up; those stderr lines are returned as warnings.
    """
    _require_queue_mode(config, "reconcile")
    if outcome not in ("sent", "not_sent"):
        raise ControlError("invalid_argument", "--outcome must be one of: sent, not_sent")
    row = find_row(config, pr)
    current = str(row.get("status") or "queued")
    if current != "outcome_unknown":
        raise ControlError(
            "invalid_transition",
            "reconcile applies only to outcome_unknown rows; PR #%s is %s" % (pr, current))
    attempt_id = str(row.get("attempt_id") or "").strip()
    if not attempt_id:
        raise ControlError("invalid_argument",
                           "PR #%s has no attempt_id; it cannot be reconciled" % pr)
    text = " ".join(str(note or "").split())
    if outcome == "sent" and _NEGATED_SENT_RE.search(text):
        raise ControlError(
            "invalid_argument",
            "--outcome sent conflicts with a note that says no submission was made",
            hint="use --outcome not_sent when the posting was not submitted")
    args = ["reconcile", "--pr=%d" % int(pr), "--attempt-id=%s" % attempt_id,
            "--result=%s" % ("submitted" if outcome == "sent" else "retry"),
            "--evidence-source=owner dashboard history",
            "--evidence-observation=%s" % _observation(outcome, text)]
    if outcome == "sent":
        confirmation = text if len(text) >= 12 and _CONFIRM_RE.search(text) else (
            "Owner confirmation: the application was submitted via the dashboard.")
        args += ["--date=%s" % _submission_date(row), "--sent=%s" % _sent_summary(row),
                 "--confirmation-evidence=%s" % confirmation]
    proc = _run_queue(config, args)
    if proc.returncode not in (0, 1):
        raise _queue_error(_queue_message(proc.stderr))
    updated = find_row(config, pr)
    expected = "submitted" if outcome == "sent" else "queued"
    if updated.get("status") != expected:
        message = _queue_message(proc.stderr)
        raise ControlError(
            "state_changed",
            "PR #%s did not reach %s (now %s)%s"
            % (pr, expected, updated.get("status"), ": " + message if message else ""))
    warnings = [line.strip() for line in (proc.stderr or "").splitlines() if line.strip()] \
        if proc.returncode else []
    return updated, warnings


def run_lane_command(config, lane, apply=False, timeout=900):
    """Run one allowlisted pipeline lane through ``jobpipe run --json``."""
    if lane not in DASHBOARD_RUN_LANES:
        raise ControlError(
            "unknown_lane",
            "unknown lane '%s'; allowed lanes: %s"
            % (lane, ", ".join(DASHBOARD_RUN_LANES)))
    if apply and lane != "automerge":
        raise ControlError(
            "invalid_argument", "apply only applies to the automerge lane")
    if lane == "automerge" and apply and not config["auto_merge"]:
        raise ControlError(
            "auto_merge_disabled",
            "automerge apply requires 'auto_merge: true' in config.yaml; "
            "the default reports readiness only")
    command = [sys.executable, "-m", "jobpipe", "run",
               "--config", config.path, "--lane", lane, "--json"]
    if apply:
        command.append("--apply")
    env = dict(os.environ, **config.env())
    root = os.path.dirname(paths.PACKAGE)
    existing = env.get("PYTHONPATH")
    env["PYTHONPATH"] = root + (os.pathsep + existing if existing else "")
    try:
        proc = subprocess.run(command, env=env, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ControlError(
            "run_timeout", "lane %s timed out after %s seconds" % (lane, timeout))
    try:
        payload = json.loads(proc.stdout or "")
    except ValueError:
        payload = None
    if isinstance(payload, dict) and payload.get("ok") is False:
        error = payload.get("error")
        if isinstance(error, dict):
            raise ControlError(
                str(error.get("code") or "run_failed"),
                str(error.get("message") or "lane failed"),
                error.get("hint"))
    if not isinstance(payload, dict) or proc.returncode not in (0, 1):
        raise ControlError("run_failed", _queue_message(proc.stderr)
                           or "jobpipe run failed")
    return {
        "ok": bool(payload.get("ok")),
        "lane": payload.get("lane", lane),
        "apply": bool(payload.get("apply", apply)),
        "returncode": payload.get("returncode", proc.returncode),
    }


# ---------------------------------------------------------------- company holds

GATE_FIELDS = ("company_aliases", "host", "gate_until", "reason")


@contextlib.contextmanager
def _file_lock(path):
    """Serialize gates.yaml edits across processes."""
    lock_path = os.path.abspath(path) + ".lock"
    directory = os.path.dirname(lock_path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(lock_path, "a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            deadline = time.monotonic() + 120
            while True:
                try:
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise ControlError("gates_locked",
                                           "timed out waiting for the gates.yaml lock")
                    time.sleep(0.05)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        inner = value[1:-1]
        if value[0] == "'":
            return inner.replace("''", "'")
        try:
            return json.loads(value)
        except ValueError:
            return inner
    return value


def _parse_inline_list(value, line_no):
    if not (value.startswith("[") and value.endswith("]")):
        raise ControlError("malformed_gates",
                           "gates.yaml line %d: company_aliases must be an inline list"
                           % line_no)
    body = value[1:-1].strip()
    if not body:
        return []
    parts, buf, quote = [], [], None
    for char in body:
        if quote:
            buf.append(char)
            if char == quote:
                quote = None
        elif char in "\"'":
            quote = char
            buf.append(char)
        elif char == ",":
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(char)
    parts.append("".join(buf).strip())
    return [_unquote(part) for part in parts if part]


def _read_block_scalar(lines, start):
    """Return ``(content, raw_lines, next_index)`` for a reason block scalar."""
    raw_lines, cursor = [], start + 1
    while cursor < len(lines):
        raw = lines[cursor]
        if not raw.strip():
            look = cursor
            while look < len(lines) and not lines[look].strip():
                look += 1
            if look < len(lines):
                following = lines[look]
                indent = len(following) - len(following.lstrip(" "))
                if indent > 2 and not following.lstrip().startswith("#"):
                    raw_lines.append(raw)
                    cursor += 1
                    continue
            break
        indent = len(raw) - len(raw.lstrip(" "))
        if indent <= 2:
            break
        raw_lines.append(raw)
        cursor += 1
    non_blank = [line for line in raw_lines if line.strip()]
    base = min((len(line) - len(line.lstrip(" ")) for line in non_blank), default=4)
    content = [(line[base:] if line.strip() else "").rstrip() for line in raw_lines]
    while content and not content[-1]:
        content.pop()
    while content and not content[0]:
        content.pop(0)
    return content, raw_lines, cursor


def parse_gates(text):
    """Return ``(marker_lines, entries)`` for the gates.yaml subset.

    Entries keep the raw line span in ``_start``/``_end`` so edits preserve
    surrounding comments and unrelated entries. Block-scalar reasons keep both
    their parsed text (for the policy sync) and original lines (for re-rendering).
    """
    lines = text.splitlines()
    entries, markers = [], []
    current = None
    index = 0

    def finish_current():
        if current is not None:
            current["_end"] = current["_last"] + 1
            entries.append(current)

    while index < len(lines):
        raw = lines[index]
        stripped = raw.strip()
        line_no = index + 1
        if not stripped or stripped.startswith("#"):
            index += 1
            continue
        if stripped == "[]":
            if entries or current is not None or markers:
                raise ControlError("malformed_gates",
                                   "gates.yaml line %d: empty-list marker is not alone"
                                   % line_no)
            markers.append(index)
            index += 1
            continue
        if stripped.startswith("- "):
            finish_current()
            current = {"_start": index, "_last": index, "_end": index + 1, "_order": []}
            value_line = stripped[2:].strip()
        elif current is not None and raw.startswith("  ") and not raw.startswith("   "):
            value_line = stripped
        elif current is None:
            raise ControlError("malformed_gates",
                               "gates.yaml line %d: expected a '- ' entry" % line_no)
        else:
            raise ControlError("malformed_gates",
                               "gates.yaml line %d: unexpected indentation" % line_no)
        key, sep, value = value_line.partition(":")
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key) or key in current:
            raise ControlError("malformed_gates",
                               "gates.yaml line %d: malformed field" % line_no)
        current["_last"] = index
        current["_order"].append(key)
        if key == "reason" and value in (">-", ">", "|", "|-", ">+", "|+"):
            content, raw_lines, cursor = _read_block_scalar(lines, index)
            if value.startswith(">"):
                paragraphs, paragraph = [], []
                for line in content:
                    if line.strip():
                        paragraph.append(line.strip())
                    elif paragraph:
                        paragraphs.append(" ".join(paragraph))
                        paragraph = []
                if paragraph:
                    paragraphs.append(" ".join(paragraph))
                current[key] = "\n".join(paragraphs)
            else:
                current[key] = "\n".join(content)
            current["_reason_block"] = {"style": value, "lines": raw_lines}
            if raw_lines:
                current["_last"] = cursor - 1
            index = cursor
            continue
        if key == "company_aliases":
            current[key] = _parse_inline_list(value, line_no)
        elif key == "gate_until":
            current[key] = _unquote(value) or None
        else:
            current[key] = _unquote(value)
        index += 1
    finish_current()
    return markers, entries


def _plain(entry):
    return {key: value for key, value in entry.items() if not key.startswith("_")}


def _quote(value):
    text = str(value)
    if "'" in text and '"' not in text:
        return '"' + text + '"'
    return "'" + text.replace("'", "''") + "'"


def _render_entry(entry):
    order = [key for key in GATE_FIELDS
             if key in entry and entry.get(key) not in (None, "", [])]
    extras = [key for key in entry.get("_order", ())
              if key not in GATE_FIELDS and key in entry and not key.startswith("_")]
    fields = []
    for key in order + extras:
        value = entry[key]
        if key == "reason" and entry.get("_reason_block"):
            block = entry["_reason_block"]
            fields.append(("reason: " + block["style"], list(block["lines"])))
            continue
        if key == "company_aliases":
            text = "[%s]" % ", ".join(_quote(alias) for alias in value)
        else:
            text = _quote(value)
        fields.append(("%s: %s" % (key, text), None))
    if not fields:
        return ["- {}"]
    lines, first = [], True
    for text, block in fields:
        lines.append(("- " if first else "  ") + text)
        first = False
        if block:
            lines.extend(block)
    return lines


def _validate_gates_text(text):
    """Validate with the scripts' own strict reader before replacing the file."""
    with tempfile.TemporaryDirectory(prefix="jobpipe-gates-") as directory:
        candidate = os.path.join(directory, "gates.yaml")
        with open(candidate, "w", encoding="utf-8") as fh:
            fh.write(text)
        request = {"gates": candidate, "companies": None, "postings": None,
                   "profile": None, "tracker": None, "queue": None, "snapshots": None}
        proc = subprocess.run(
            [sys.executable, "-B", os.path.join(paths.PACKAGE, "_probe.py"),
             paths.scripts_dir()],
            input=json.dumps(request), capture_output=True, text=True)
        try:
            results = json.loads(proc.stdout)
        except ValueError:
            results = {}
        problem = results.get("gates") or (
            _queue_message(proc.stderr) if proc.returncode else None)
        if problem:
            raise ControlError("malformed_gates",
                               "refusing to write gates.yaml: %s" % problem)


def _commit_gates(path, lines):
    text = "\n".join(lines).rstrip("\n")
    if text:
        text += "\n"
    markers, entries = parse_gates(text) if text else ([], [])
    if not entries and not markers:
        text += "[]\n"
    _validate_gates_text(text)
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    write_atomic(path, text)
    _, final = parse_gates(text)
    return [_plain(entry) for entry in final]


def _read_gates(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return ""


def _norm_company(name):
    return " ".join(str(name or "").split()).casefold()


def _valid_company(name):
    text = " ".join(str(name or "").split())
    if not text:
        raise ControlError("invalid_argument", "company must be non-empty")
    if len(text) > 200:
        raise ControlError("invalid_argument", "company must be at most 200 characters")
    if re.search(r"[\x00-\x1f\x7f]", text):
        raise ControlError("invalid_argument", "company must not contain control characters")
    if "," in text:
        raise ControlError("invalid_argument",
                           "company must not contain a comma: gates.yaml lists aliases inline")
    return text


def _valid_until(value):
    if value is None:
        return None
    text = str(value).strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        raise ControlError("invalid_argument", "--until must be YYYY-MM-DD")
    try:
        datetime.strptime(text, "%Y-%m-%d")
    except ValueError:
        raise ControlError("invalid_argument",
                           "--until is not a valid calendar date: %s" % text) from None
    return text


def _valid_reason(value):
    if value is None:
        return None
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", str(value)):
        raise ControlError("invalid_argument", "--reason contains control characters")
    text = " ".join(str(value).split()).strip()
    if not text:
        raise ControlError("invalid_argument", "--reason must be non-empty when given")
    return text


def _entry_matches(entry, company):
    wanted = _norm_company(company)
    aliases = entry.get("company_aliases") or []
    if any(_norm_company(alias) == wanted for alias in aliases):
        return True
    host = entry.get("host")
    return bool(host) and str(host).strip().strip(".").lower() == wanted


def shadow_database(config):
    """The configured shadow database path, or None when shadow mode is off."""
    override = os.environ.get("JOBPIPE_SHADOW_DB", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    value = config["shadow_db"]
    return os.path.abspath(os.path.expanduser(value)) if value else None


def _open_shadow(config):
    """Validate and open the configured shadow DB before any gates write.

    A missing database is never created here: policy sync is skipped with a
    warning so a first-time setup cannot become a policy-only database. An
    existing database that cannot be opened fails the command before gates.yaml
    changes.
    """
    target = shadow_database(config)
    if not target:
        return None, None, []
    if not os.path.exists(target):
        return None, None, [
            "shadow database %s does not exist; skipped policy sync" % target]
    conn = None
    try:
        conn = db.connect(target)
        conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' LIMIT 1").fetchone()
    except (sqlite3.Error, db.DatabaseError, OSError) as exc:
        if conn is not None:
            conn.close()
        raise ControlError(
            "shadow_db_invalid",
            "cannot open shadow database %s: %s" % (target, exc),
            hint="fix or remove shadow_db in config.yaml, then retry") from None
    return target, conn, []


def _sync_policy(conn, target, entries):
    """Import ``entries`` into the already validated shadow database."""
    if conn is None:
        return []
    try:
        counts = migrate.import_policy(conn, entries)
    except (sqlite3.Error, db.DatabaseError, OSError) as exc:
        raise ControlError(
            "shadow_db_invalid",
            "cannot sync policy into shadow database %s: %s" % (target, exc),
            hint="the gates.yaml edit was rolled back; fix shadow_db and retry") from None
    return [{"database": target, "counts": counts}]


def _restore_gates(path, old_text, existed):
    if existed:
        write_atomic(path, old_text)
    else:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass


def hold(config, company, until=None, reason=None):
    name = _valid_company(company)
    until = _valid_until(until)
    reason = _valid_reason(reason)
    path = config["gates"]
    target, conn, warnings = _open_shadow(config)
    try:
        with _file_lock(path):
            old_exists = os.path.exists(path)
            old_text = _read_gates(path) if old_exists else None
            text = old_text or ""
            markers, entries = parse_gates(text) if text.strip() else ([], [])
            matches = [entry for entry in entries if _entry_matches(entry, name)]
            if len(matches) > 1:
                raise ControlError(
                    "duplicate_hold",
                    "gates.yaml has %d entries matching %s; resolve the duplicate first"
                    % (len(matches), name))
            lines = text.splitlines()
            if matches:
                entry = matches[0]
                updated = True
                if until is None:
                    entry.pop("gate_until", None)
                else:
                    entry["gate_until"] = until
                    if "gate_until" not in entry.get("_order", ()):
                        entry.setdefault("_order", []).append("gate_until")
                if reason is not None:
                    entry["reason"] = reason
                    entry.pop("_reason_block", None)
                    if "reason" not in entry.get("_order", ()):
                        entry.setdefault("_order", []).append("reason")
                lines[entry["_start"]:entry["_end"]] = _render_entry(entry)
            else:
                updated = False
                entry = {"company_aliases": [name], "_order": ["company_aliases"]}
                if until is not None:
                    entry["gate_until"] = until
                    entry["_order"].append("gate_until")
                if reason is not None:
                    entry["reason"] = reason
                    entry["_order"].append("reason")
                for index in reversed(markers):
                    del lines[index]
                if lines and lines[-1].strip():
                    lines.append("")
                lines.extend(_render_entry(entry))
            final = _commit_gates(path, lines)
            try:
                policy = _sync_policy(conn, target, final)
            except BaseException:
                _restore_gates(path, old_text, old_exists)
                raise
    finally:
        if conn is not None:
            conn.close()
    chosen = next((item for item in final if _entry_matches(item, name)), None)
    return {"company": name, "until": chosen.get("gate_until") if chosen else until,
            "entry": chosen, "updated": updated, "policy": policy, "warnings": warnings}


def unhold(config, company):
    name = _valid_company(company)
    path = config["gates"]
    target, conn, warnings = _open_shadow(config)
    try:
        with _file_lock(path):
            old_exists = os.path.exists(path)
            old_text = _read_gates(path) if old_exists else None
            text = old_text or ""
            _, entries = parse_gates(text) if text.strip() else ([], [])
            matches = [entry for entry in entries if _entry_matches(entry, name)]
            if not matches:
                raise ControlError("not_found",
                                   "no gates.yaml entry matches company %s" % name)
            lines = text.splitlines()
            for entry in sorted(matches, key=lambda item: item["_start"], reverse=True):
                del lines[entry["_start"]:entry["_end"]]
            final = _commit_gates(path, lines)
            try:
                policy = _sync_policy(conn, target, final)
            except BaseException:
                _restore_gates(path, old_text, old_exists)
                raise
    finally:
        if conn is not None:
            conn.close()
    return {"company": name, "removed": len(matches), "entries": final,
            "policy": policy, "warnings": warnings}
