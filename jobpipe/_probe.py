"""Validate user files with the scripts' own parsers. Run by ``jobpipe doctor``.

This runs as a separate process because scripts/ holds a ``queue.py`` that would
shadow the standard library module inside the jobpipe process. Reads a JSON
request on stdin and prints {check name: null or the problem}.
"""
import json
import os
import sys


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


def _gate_key(entry):
    aliases = entry.get("company_aliases") or []
    return (list(aliases) if isinstance(aliases, list) else aliases,
            entry.get("host") or None, entry.get("gate_until") or None)


def gates(request):
    """Return the entries, or raise when a lane could misread one."""
    import queue as q  # scripts/queue.py
    import tailor
    from datetime import datetime
    strict = q._read_gate_entries(request["gates"], required=True)
    for number, entry in enumerate(strict, 1):
        if not entry.get("company_aliases") and not entry.get("host"):
            raise ValueError("entry %d needs company_aliases or host" % number)
        if entry.get("gate_until"):
            try:
                datetime.strptime(str(entry["gate_until"]), "%Y-%m-%d")
            except ValueError:
                raise ValueError("entry %d: gate_until must be YYYY-MM-DD" % number)
    # tailor.py has a lenient reader of the same file. A disagreement would
    # mean a hold that one lane enforces and another silently ignores.
    if [_gate_key(e) for e in strict] != [_gate_key(e) for e in tailor.load_gates(request["gates"])]:
        raise ValueError("tailor.py and queue.py read this file differently; "
                         "use the documented inline format")
    return strict


def companies(request):
    import discover
    discover.parse_companies(_read(request["companies"]))


def postings(request):
    if not isinstance(json.loads(_read(request["postings"])), list):
        raise ValueError("expected a JSON list")


def profile(request):
    import tailor
    if not tailor.parse_yaml_map(_read(request["profile"])):
        raise ValueError("no 'key: value' lines")


def tracker(request):
    import tracker_compat
    tracker_compat.parse_application_tracker(_read(request["tracker"]), allow_comment_only=True)


def queue(request):
    import queue as q  # scripts/queue.py
    q.load_queue(request["queue"])


def snapshots(request):
    import submission_snapshot
    submission_snapshot.ensure_external_storage(
        request["snapshots"], os.path.dirname(sys.path[0]), request["repo_dir"])


CHECKS = {f.__name__: f for f in (gates, companies, postings, profile, tracker, queue, snapshots)}


def main():
    sys.path[0] = os.path.abspath(sys.argv[1])
    request = json.load(sys.stdin)
    results = {}
    for name, check in CHECKS.items():
        if name in request and request[name] is None:   # not needed in this setup
            results[name] = None
            continue
        try:
            check(request)
            results[name] = None
        except FileNotFoundError:
            results[name] = "not found"
        except (Exception, SystemExit) as exc:  # scripts report bad settings with SystemExit
            results[name] = str(exc) or type(exc).__name__
    json.dump(results, sys.stdout)


if __name__ == "__main__":
    main()
