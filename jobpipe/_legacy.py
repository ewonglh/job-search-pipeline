"""Read the legacy flat files with the scripts' own parsers. Never writes.

Runs as a separate process for the reason given in ``_probe.py``: scripts/ holds
a ``queue.py`` that would shadow the standard library module. Reads a JSON
request on stdin and prints the rows, each with its identity, as JSON.

The functions other than ``main`` need scripts/ on ``sys.path``. ``dual_write.py``
uses them inside a script's own process, where that is already so.
"""
import json
import os
import sys


def _read(path):
    """Return the text, or None when the file does not exist."""
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def parse(source, text):
    """Return the raw rows of a queue, tracker or skip list."""
    if source == "tracker":
        import tracker_compat
        return tracker_compat.parse_application_tracker(text, allow_comment_only=True)
    import queue as q  # scripts/queue.py
    # Not load_queue(): that rejects the duplicate rows we have to resolve.
    return q._parse_flat_entries(text, source, required=source == "queue")


def parse_reviews(text):
    """Return the {PR number: entry} mapping of review_state.json."""
    state = json.loads(text)
    reviewed = state.get("reviewed") if isinstance(state, dict) else None
    if not isinstance(reviewed, dict):
        raise ValueError("review_state: expected a 'reviewed' mapping")
    return reviewed


def describe(row):
    import application_identity as identity
    import queue as q  # scripts/queue.py
    try:
        number = identity.pr_number(row)
    except ValueError:  # pr and pr_number disagree
        number = q.pr_number_of(row)
    return {
        "row": row,
        "identity": identity.application_id(dict(row, pr=None, pr_number=number)),
        "requisition": identity.requisition_key(row),
        "keys": sorted(identity.posting_keys(row)),
        "pr_number": number or None,
        "enqueued_at": q.norm_ts(row.get("enqueued_at")),
        "retry_after": q.norm_ts(row.get("retry_after")),
        "claimed_at": q.norm_ts(row.get("claimed_at")),
    }


def describe_review(number, entry):
    import review_contract as contract
    if not isinstance(entry, dict):
        raise ValueError("review_state: entry %s is not a mapping" % number)
    provenance = entry.get("provenance")
    provenance = provenance if isinstance(provenance, dict) else {}
    artifacts = provenance.get("artifacts")
    return {
        "pr_number": int(number), "entry": entry,
        "identity": provenance.get("posting_identity") or "",
        # The master resume's content decides staleness, not the commit it was read at.
        "master_sha": provenance.get("master_resume_blob") or entry.get("master_resume_blob") or "",
        "jd_sha": provenance.get("current_jd_sha256") or "",
        "profile_sha": provenance.get("profile_sha256") or "",
        "artifact_sha": contract.canonical_sha256(artifacts) if artifacts else "",
        "valid": contract.approval_valid(entry, entry.get("review_head_sha")),
    }


def _work(directory):
    """Work item metadata. Job text, profile data and form answers stay in the files."""
    keep = ("slug", "company", "role", "link", "source", "location", "posted", "status",
            "generated_at", "apply_url", "apply_url_source", "apply_url_evidence",
            "requisition_id", "requisition_evidence")
    rows, ignored = [], 0
    for name in sorted(os.listdir(directory)):
        path = os.path.join(directory, name)
        if not name.endswith(".json") or os.path.islink(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                item = json.load(fh)
        except (OSError, ValueError):
            item = None
        if isinstance(item, dict) and item.get("slug") and item.get("company"):
            rows.append({key: item[key] for key in keep if item.get(key) is not None})
        else:
            ignored += 1
    return rows, ignored


def main():
    import _probe  # beside this file, which is sys.path[0] until the next line
    sys.path[0] = os.path.abspath(sys.argv[1])

    request = json.load(sys.stdin)
    out = {"queue": [], "tracker": [], "skipped": [], "work": [], "reviews": [],
           "gates": None, "missing": [], "ignored_work_files": 0}
    for source in ("queue", "tracker", "skipped"):
        path = request.get(source)
        if not path:
            continue
        text = _read(path)
        if text is None:
            if source == "queue":
                raise ValueError("queue: %s not found" % path)
            out["missing"].append(source)
        else:
            out[source] = parse(source, text)
    if request.get("work"):
        if os.path.isdir(request["work"]):
            out["work"], out["ignored_work_files"] = _work(request["work"])
        else:
            out["missing"].append("work")
    for source in ("queue", "tracker", "skipped", "work"):
        out[source] = [describe(row) for row in out[source]]
    if request.get("gates"):
        if os.path.exists(request["gates"]):
            out["gates"] = _probe.gates(request)
        else:
            out["missing"].append("gates")
    text = _read(request["reviews"]) if request["reviews"] else None
    if text is None:
        out["missing"].append("reviews")
    else:
        out["reviews"] = [describe_review(number, entry) for number, entry in
                          sorted(parse_reviews(text).items(), key=lambda p: int(p[0]))]
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as exc:  # scripts report bad settings with SystemExit
        detail = ": %s" % exc.__cause__ if exc.__cause__ else ""
        sys.exit("cannot read legacy state: %s%s" % (str(exc) or type(exc).__name__, detail))
