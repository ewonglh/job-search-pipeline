"""Mirror single flat-file changes into SQLite while the files stay authoritative.

Only the rows that a write changed are applied, never the whole file, so a
change that was missed stays visible to ``shadow-diff`` until that row is
written again (which warns) or ``import-legacy`` repairs it. A state change goes
through ``states.transition()``. When that refuses a queue move, the application
is left as it was and a warning says why: the refusal is what shadow mode is
there to find. Three kinds of change are the owner's decision, recorded in the
files alone, and are copied with an event that says so: a merged PR entering the
queue, a manually recorded submission, and rows of the tracker, skip list and
review state.

This needs scripts/ on ``sys.path``; ``scripts/shadow_mirror.py`` is the caller.
"""
import collections
import contextlib
import json

from jobpipe import _legacy, db, migrate, states
from jobpipe.states import State

ACTOR = states.SHADOW_ACTOR
# A flat-file writer holds its lock meanwhile, so wait less than other commands.
BUSY_TIMEOUT_MS = 3000


@contextlib.contextmanager
def connect(path):
    with contextlib.closing(db.connect(path)) as conn:
        conn.execute("PRAGMA busy_timeout = %d" % BUSY_TIMEOUT_MS)
        yield conn


def mirror_rows(conn, source, before, after):
    """Apply what changed between two readings of the queue, tracker or skip list.

    Returns warnings. One refused row does not stop the others.
    """
    warnings = []
    with db.transaction(conn):
        groups = _groups(conn)
        for old, new in _changes(before, after, source):
            try:
                with db.transaction(conn):
                    app_id = _apply(conn, groups, source, old, new, warnings)
            except states.TransitionError as exc:
                warnings.append("%s not mirrored: %s" % (_name(source, new or old), exc))
            else:
                if app_id is not None:
                    groups[app_id] = _load(conn, app_id)
    return warnings


def mirror_reviews(conn, before, after):
    """Apply changed entries of two {PR number: entry} mappings; return warnings."""
    warnings = ["review of PR %s was removed; the database keeps it" % number
                for number in before if number not in after]
    with db.transaction(conn):
        groups = _groups(conn)
        for number, entry in sorted(after.items(), key=lambda pair: int(pair[0])):
            if before.get(number) == entry:
                continue
            review = _legacy.describe_review(number, entry)
            app_id = _reviewed(groups, review)
            migrate.write_review(conn, app_id, review)
            if app_id is None:
                continue
            app, members = groups[app_id]
            # A review only decides the state of a posting that is a work item so far.
            if members and migrate.rank_members(members)[0]["source"] == "work":
                _save(conn, app, members, {"source": "reviews", "pr_number": int(number)},
                      copy=True)
                groups[app_id] = _load(conn, app_id)
    return warnings


def record(conn, source, rows, *, pr_number=None, link=None):
    """Mirror the rows of one PR or posting as the file has them now.

    For writers that cannot tell what the file held before.
    """
    def chosen(item):
        return (pr_number is not None and item["pr_number"] == pr_number
                or link is not None and "link:" + link in item["keys"])

    stored = [m["row"] for _, members in _groups(conn).values() for m in members
              if m["source"] == source and chosen(m)]
    return mirror_rows(conn, source, stored,
                       [row for row in rows if chosen(_legacy.describe(row))])


def _changes(before, after, source):
    """Yield (old, new) described rows; either may be None. Equal rows are dropped."""
    def minus(rows, others):
        left = collections.Counter(map(migrate.dump, others))
        for row in rows:
            key = migrate.dump(row)
            if left[key]:
                left[key] -= 1
            else:
                yield _legacy.describe(row)

    olds = list(minus(before, after))
    for new in minus(after, before):
        old = next((item for item in olds if _same_row(source, item, new)), None)
        if old is not None:
            olds.remove(old)
        yield old, new
    for old in olds:
        yield old, None


def _same_row(source, left, right):
    """Whether two described rows are the same flat-file row.

    Posting keys or identities decide first. A shared PR bridges the identity
    of tracker and skip rows, never queue rows: two different postings that
    happen to cite one PR are not the same row.
    """
    if not migrate.compatible([left], right):
        return False
    if left["identity"] == right["identity"] or set(left["keys"]) & set(right["keys"]):
        return True
    if source != "queue" and left["pr_number"] and right["pr_number"]:
        return left["pr_number"] == right["pr_number"]
    return False


def _name(source, item):
    return "%s row of PR %s" % (source, item["pr_number"] or "none")


def _load(conn, app_id):
    app = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    return app, _members(app)


def _groups(conn):
    """{application id: (row, its legacy rows as group members)}, oldest first."""
    return {app["id"]: (app, _members(app))
            for app in conn.execute("SELECT * FROM applications ORDER BY id").fetchall()}


def _members(app):
    payload = json.loads(app["payload_json"])
    return [migrate.member(source, number, _legacy.describe(row))
            for source in migrate.SOURCES for number, row in enumerate(payload.get(source, ()), 1)]


def _holding(groups, source, item, exact):
    """Return (application id, position) of a stored row, or (None, None)."""
    text = migrate.dump(item["row"])
    for app_id, (_, members) in groups.items():
        for position, held in enumerate(members):
            if held["source"] == source and (
                    migrate.dump(held["row"]) == text
                    if exact else _same_row(source, held, item)):
                return app_id, position
    return None, None


def _joining(groups, source, item):
    """The application a new row belongs to, by the rules of ``migrate.group``."""
    names = set(item["keys"]) | {item["identity"]}
    same_pr = []
    for app_id, (app, members) in groups.items():
        known = {app["posting_identity"]}.union(*(m["keys"] for m in members),
                                                (m["identity"] for m in members))
        if names & known and migrate.compatible(members, item):
            return app_id
        if item["pr_number"] and any(m["pr_number"] == item["pr_number"] for m in members):
            same_pr.append(app_id)
    if source != "queue" and len(same_pr) == 1 \
            and migrate.compatible(groups[same_pr[0]][1], item):
        return same_pr[0]
    return None


def _apply(conn, groups, source, old, new, warnings):
    """Replace, add or remove one legacy row; return its application's id."""
    app_id = position = None
    if old is not None:
        app_id, position = _holding(groups, source, old, exact=True)
    if app_id is None and new is not None:
        app_id, position = _holding(groups, source, new, exact=True)
        if app_id is not None:      # an import got here first
            return app_id
    if app_id is None and (old is not None or source == "queue"):
        app_id, position = _holding(groups, source, old or new, exact=False)
        if app_id is not None or old is not None:
            warnings.append("%s was already different in the database" % _name(source, new or old))
    if app_id is None:
        if new is None:
            return None
        app_id = _joining(groups, source, new)

    app, members = groups[app_id] if app_id is not None else (None, [])
    members = list(members)
    if position is not None:
        members[position:position + 1] = []
    if new is not None:
        members.insert(len(members) if position is None else position,
                       migrate.member(source, 0, new))
    members.sort(key=lambda m: migrate.SOURCES.index(m["source"]))   # as an import has them

    evidence = {"source": source, "pr_number": (new or old)["pr_number"],
                "legacy_status": [item and item["row"].get("status") for item in (old, new)]}
    resolution = new["row"].get("reconciliation_evidence") if new else None
    if resolution and not (old and old["row"].get("reconciliation_evidence") == resolution):
        evidence["reconciliation"] = resolution
    copy = source != "queue" or new is not None and (
        old is None or str(new["row"].get("manual_override")).lower() == "true")
    app_id = _save(conn, app, members, evidence, copy=copy)
    _link_reviews(conn, app_id, members)
    return app_id


def _save(conn, app, members, evidence, *, copy):
    """Store ``members`` and move the application to the state they imply."""
    stamp = db.timestamp()
    if app is None:
        values = migrate.columns(members)
        app_id = migrate.insert_application(conn, members, values, stamp)
        states.add_event(conn, app_id, None, values["state"], ACTOR, values["reason"],
                         evidence, stamp)
        return app_id
    if members:
        values = migrate.columns(members, _newest_review(conn, app["id"]))
    elif app["state"] == State.SKIPPED.value:   # taken off the skip list
        values = {"state": State.RANKED.value, "reason": "", "payload_json": "{}"}
    else:
        raise states.TransitionError("its last legacy row was removed")
    if values["state"] != app["state"]:
        try:
            _transition(conn, app, values, evidence)
        except states.TransitionError as exc:
            if not copy:
                raise
            states.add_event(conn, app["id"], app["state"], values["state"], ACTOR,
                             values["reason"], dict(evidence, copied=str(exc)), stamp)
    # The files decide every other column too, for example their own timestamps.
    values["updated_at"] = stamp
    conn.execute("UPDATE applications SET %s WHERE id = ?"
                 % ", ".join(name + " = ?" for name in values),
                 tuple(values.values()) + (app["id"],))
    return app["id"]


def _transition(conn, app, values, evidence):
    # transition() accepts any evidence here, and ours is never empty.
    # Retiring an unknown outcome is terminal, not a resolution of what happened.
    if (app["state"] == State.BLOCKED.value
            and app["reason"].startswith(states.OUTCOME_UNKNOWN)
            and evidence["source"] == "queue" and "reconciliation" not in evidence
            and values["state"] != State.RETIRED.value):
        raise states.TransitionError("evidence is needed to resolve an unknown outcome")
    states.transition(conn, app["id"], values["state"], actor=ACTOR, reason=values["reason"],
                      evidence=evidence, retry_after=values.get("retry_after"),
                      claim_owner=values.get("claim_owner"),
                      submitted_at=values.get("submitted_at"))


def _newest_review(conn, app_id):
    row = conn.execute("SELECT pr_number, payload_json FROM reviews WHERE origin = 'legacy' "
                       "AND application_id = ? ORDER BY pr_number DESC, id DESC LIMIT 1",
                       (app_id,)).fetchone()
    return [{"pr_number": row["pr_number"], "entry": json.loads(row["payload_json"])}] \
        if row else []


def _reviewed(groups, review):
    """The application a review is about: by PR, then by posting identity."""
    for wanted, key in ((review["pr_number"], "pr_number"), (review["identity"], "identity")):
        for app_id, (_, members) in groups.items():
            if wanted and any(m[key] == wanted for m in members):
                return app_id
    return None


def _link_reviews(conn, app_id, members):
    """Attach reviews that were recorded before this application had their PR."""
    numbers = {m["pr_number"] for m in members if m["pr_number"]}
    identities = {m["identity"] for m in members}
    for row in conn.execute(
            "SELECT id, application_id, pr_number, payload_json FROM reviews WHERE id IN "
            "(SELECT MAX(id) FROM reviews WHERE origin = 'legacy' GROUP BY pr_number) "
            "AND application_id IS NOT ?", (app_id,)).fetchall():
        if row["pr_number"] in numbers or row["application_id"] is None and \
                _legacy.describe_review(row["pr_number"], json.loads(row["payload_json"])
                                        )["identity"] in identities:
            conn.execute("UPDATE reviews SET application_id = ? WHERE id = ?",
                         (app_id, row["id"]))
