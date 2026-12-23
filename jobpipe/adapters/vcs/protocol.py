"""The approval interface, and the tracker export that every adapter shares."""
import abc
import json
import os
import re
import tempfile
from datetime import datetime

from jobpipe import migrate
from jobpipe.states import State as S

# An application that is not in the tracker was not submitted.
TRACKER_STATUS = {S.SUBMITTED: "Applied", S.INTERVIEW: "Interview", S.OFFER: "Offer",
                  S.REJECTED: "Rejected", S.WITHDRAWN: "Withdrawn"}
FIELDS = ("company", "role", "link", "source", "status", "applied_date", "variant", "pr", "notes")
# JSON leaves these raw, but a YAML reader may take some of them as line breaks.
UNSAFE_RE = re.compile("[\x7f-\x9f\u2028\u2029\ufeff]")


class ApprovalAdapter(abc.ABC):
    """One way for the owner to approve exactly what will be sent."""
    name = ""

    def __init__(self, config):
        self.config = config

    @abc.abstractmethod
    def check(self):
        """Return doctor lines for the tools and sign-ins this adapter needs."""

    @abc.abstractmethod
    def approve(self, conn, app_id, *, note="", use_master=False):
        """Approve and queue one application, or raise AdapterError saying what to do."""

    def pr_url(self, number):
        return ""

    def tracker_rows(self, conn):
        """Return one row for each application that was sent, oldest first."""
        rows = []
        for app in conn.execute(
                "SELECT * FROM applications WHERE state IN (%s) ORDER BY submitted_at, id"
                % ",".join("?" * len(TRACKER_STATUS)), [s.value for s in TRACKER_STATUS]):
            # An imported row keeps its own notes, and its status while that still holds.
            imported = (json.loads(app["payload_json"]).get("tracker") or [{}])[-1]
            state = S(app["state"])
            row = dict(imported, company=app["company"], role=app["role"], link=app["link"],
                       source=app["source"], variant=app["variant"])
            if not imported.get("status") or migrate.tracker_state(imported) is not state:
                row["status"] = TRACKER_STATUS[state]
            row["applied_date"] = imported.get("applied_date") or _local_date(app["submitted_at"])
            if app["pr_number"] and not row.get("pr"):
                row["pr"] = self.pr_url(app["pr_number"])
            order = FIELDS + tuple(sorted(set(row) - set(FIELDS)))
            rows.append({key: row[key] for key in order if row.get(key) not in (None, "")})
        return rows


def _local_date(value):
    """The owner's calendar day. An imported plain date is already one."""
    if not value or "T" not in value:
        return value or ""
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone().date().isoformat()


def _quote(value):
    text = json.dumps(str(value), ensure_ascii=False)
    return UNSAFE_RE.sub(lambda match: "\\u%04x" % ord(match.group()), text)


def tracker_yaml(rows):
    """Render rows in the flat-list form that ``scripts/tracker_compat.py`` reads."""
    out = ["# Written by 'jobpipe export-tracker'. Edits here are lost on the next export."]
    for row in rows:
        for number, (key, value) in enumerate(row.items()):
            out.append("%s %s: %s" % (" " if number else "-", key, _quote(value)))
    return "\n".join(out + ([] if rows else ["[]"])) + "\n"


def tracker_json(rows):
    return json.dumps(rows, ensure_ascii=False, indent=2) + "\n"


def write_atomic(path, text):
    """Replace ``path`` in one step, so a reader never sees half a file."""
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".jobpipe-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise
