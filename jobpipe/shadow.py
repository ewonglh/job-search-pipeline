"""Compare the SQLite store with the legacy flat files. Changes neither.

Nothing is imported first, so a change that never reached SQLite is reported.

Each legacy row is checked on its own: its application must exist, carry the
row unchanged and be in the state that the best row for the posting implies.
"""
import collections
import json

from jobpipe import migrate
from jobpipe.states import PRE_QUEUE, State

FLAT = ("queue", "tracker", "skipped")
FIELDS = (("identity", ("company", "role", "link")), ("pr", ("pr_number",)),
          ("schedule", ("enqueued_at", "retry_after")))
# scripts/queue.py mirrors its queue writes in shadow_mirror.mirroring("queue", ...),
# so queue rows are the only source its dual-write owns. Tracker rows are also
# mirrored when queue.py submits, but tracker changes outside queue.py (a pull of
# the resume repo, hand edits) are expected; tracker, skipped, reviews and policy
# are checked and reported as informational under scope='queue'.
OWNED_SOURCES = ("queue",)
SCOPES = ("all", "queue")


def _rows(payload, source):
    return collections.Counter(migrate.dump(row) for row in payload.get(source, ()))


def _extra_source(payload):
    """The effective source of an application with no legacy member."""
    sources = [name for name in FLAT if payload.get(name)]
    owned = [name for name in sources if name in OWNED_SOURCES]
    return owned[0] if owned else "+".join(sources) if sources else "native"


def _group_source(members, best):
    """The effective source of an application-level finding for a group."""
    return next((m["source"] for m in members if m["source"] in OWNED_SOURCES),
                best["source"])


def shadow_diff(conn, *, queue_path, skipped_path, review_state_path, applications_path=None,
                gates_path=None, scope="all"):
    """Return a report whose ``ok`` is True when nothing differs.

    Applications that only have a work item, or have not reached the queue, are
    not in these files; ``outside_flat_files`` counts them. Without
    ``applications_path`` the tracker rows already imported are taken as given.
    With ``gates_path`` the policy rows copied from gates.yaml are compared too;
    a missing gates file is listed in ``missing_sources``, as for the import.

    ``scope='all'`` (default) fails on a mismatch in any source. ``scope='queue'``
    fails only on the queue rows that ``queue.py`` dual-writes; tracker, skipped,
    reviews and policy are still checked and returned in ``informational_counts``
    and ``informational_mismatches``.
    """
    if scope not in SCOPES:
        raise ValueError("scope must be one of: %s" % ", ".join(SCOPES))
    legacy = migrate.read_legacy(
        queue_path=queue_path, skipped_path=skipped_path, review_state_path=review_state_path,
        applications_path=applications_path, gates_path=gates_path)
    policy = None if legacy["gates"] is None else migrate.policy_rows(legacy["gates"])
    findings = []

    def report(kind, app=None, member=None, field=None, legacy_value=None, db_value=None,
               pattern=None, source=None):
        if source is None:
            if pattern is not None:
                source = "policy"
            elif member is not None:
                source = member["source"]
            else:
                payload = json.loads(app["payload_json"]) if app is not None else {}
                source = _extra_source(payload)
        findings.append((source, {
            "kind": kind, "application_id": app["id"] if app else None,
            "source": source,
            "row": member["index"] if member else None,
            "pr_number": member["pr_number"] if member else (app["pr_number"] if app else None),
            "pattern": pattern, "field": field, "legacy": legacy_value, "db": db_value}))

    conn.execute("BEGIN")   # one consistent read, whatever a writer does meanwhile
    try:
        seen, outside = set(), 0
        groups = migrate.group(legacy)
        app_of_group = {}
        for position, members in enumerate(groups):
            found = migrate.find_applications(conn, members)
            if not found:
                for member in members:
                    report("missing", member=member, legacy_value=member["state"].value)
                continue
            app = found[0]
            app_of_group[position] = app["id"]
            seen.add(app["id"])
            _compare(app, members, applications_path is not None, report)

        linked = migrate.link_reviews(legacy, groups)
        closed = _compare_reviews(conn, legacy, linked, app_of_group, report)
        for app in conn.execute("SELECT * FROM applications ORDER BY id").fetchall():
            if app["id"] in seen:
                continue
            payload = json.loads(app["payload_json"])
            untracked = applications_path is None and payload.get("tracker") \
                and not payload.get("queue") and not payload.get("skipped")
            recorded = any(payload.get(source) for source in FLAT)
            if untracked or not recorded and (
                    State(app["state"]) in PRE_QUEUE or app["id"] in closed):
                outside += 1
            else:
                report("extra", app=app, db_value=app["state"])
        if policy is not None:
            _compare_policy(conn, policy, report)
    finally:
        conn.execute("ROLLBACK")

    checked = {name: len(legacy[name]) for name in FLAT + ("reviews",)}
    if policy is not None:
        checked["policy"] = len(policy)
    if scope == "queue":
        mismatches = [item for source, item in findings if source in OWNED_SOURCES]
        informational = [item for source, item in findings if source not in OWNED_SOURCES]
        counts = collections.Counter(item["kind"] for item in mismatches)
        info_counts = collections.Counter(item["kind"] for item in informational)
        return {
            "ok": not mismatches, "scope": scope,
            "checked": checked,
            "matched_applications": len(seen), "outside_flat_files": outside,
            "missing_sources": legacy["missing"],
            "counts": dict(sorted(counts.items())), "mismatches": mismatches,
            "informational_counts": dict(sorted(info_counts.items())),
            "informational_mismatches": informational,
        }
    mismatches = [item for _, item in findings]
    counts = collections.Counter(item["kind"] for item in mismatches)
    return {
        "ok": not mismatches,
        "checked": checked,
        "matched_applications": len(seen), "outside_flat_files": outside,
        "missing_sources": legacy["missing"],
        "counts": dict(sorted(counts.items())), "mismatches": mismatches,
    }


def _compare(app, members, has_tracker, report):
    payload = json.loads(app["payload_json"])
    if not has_tracker and payload.get("tracker"):
        members = members + [_from_payload(app, row) for row in payload["tracker"]]
    best = migrate.rank_members(members)[0]
    group_source = _group_source(members, best)
    if app["state"] != best["state"].value:
        report("state", app, best, "state", best["state"].value, app["state"],
               source=group_source)
    expected = migrate.columns(members)
    for kind, names in FIELDS:
        for name in names:
            if app[name] != expected[name]:
                report(kind, app, best, name, expected[name], app[name], source=group_source)
    for source in FLAT:
        if source == "tracker" and not has_tracker:
            continue
        stored = _rows(payload, source)
        for member in members:
            if member["source"] == source:
                key = migrate.dump(member["row"])
                if stored[key]:
                    stored[key] -= 1
                else:
                    report("payload", app, member, source, "changed or missing in the database")
        for _ in stored.elements():
            report("payload", app, None, source, None, "row no longer in the file",
                   source=source)


def _compare_policy(conn, wanted, report):
    """Rules added in SQLite itself (another origin) are not in the file; skip them."""
    stored = {row["match_pattern"]: row for row in
              conn.execute("SELECT * FROM policy WHERE origin = 'legacy' AND active = 1")}
    for pattern in sorted(set(wanted) | set(stored)):
        rule, row = wanted.get(pattern), stored.get(pattern)
        if row is None:
            report("missing_policy", pattern=pattern, legacy_value=rule["action"])
        elif rule is None:
            report("extra_policy", pattern=pattern, db_value=row["action"])
        else:
            for name, value in rule.items():
                if row[name] != value:
                    report("policy", pattern=pattern, field=name, legacy_value=value,
                           db_value=row[name])


def _from_payload(app, row):
    state, known = migrate._state_of("tracker", row)
    number = row.get("pr_number")
    return {"row": row, "source": "tracker", "index": None, "state": state, "known": known,
            "identity": app["posting_identity"], "requisition": "", "keys": [],
            "pr_number": number if isinstance(number, int) else None,
            "enqueued_at": "", "retry_after": "", "claimed_at": ""}


def _compare_reviews(conn, legacy, linked, app_of_group, report):
    """Report review differences; return the applications whose review is closed."""
    owners = {review["pr_number"]: app_of_group.get(position)
              for position, reviews in linked.items() for review in reviews}
    closed, numbers = set(), set()
    for review in legacy["reviews"]:
        number = review["pr_number"]
        numbers.add(number)
        member = {"source": "reviews", "index": None, "pr_number": number}
        stored = migrate.latest_legacy_review(conn, number)
        if stored is None:
            report("missing_review", member=member, legacy_value=review["entry"].get("verdict"))
            continue
        for name, value in migrate.review_columns(review).items():
            if stored[name] != value:
                short = name != "payload_json"
                report("review", None, member, name, value if short else "changed",
                       stored[name] if short else "changed")
        if owners[number] is not None and stored["application_id"] != owners[number]:
            report("review", None, member, "application_id", owners[number],
                   stored["application_id"])
        if review["entry"].get("verdict") == "closed":
            closed.add(stored["application_id"])
    for row in conn.execute("SELECT DISTINCT pr_number FROM reviews WHERE origin = 'legacy'"):
        if row["pr_number"] not in numbers:
            report("extra_review", member={"source": "reviews", "index": None,
                                           "pr_number": row["pr_number"]})
    return closed
