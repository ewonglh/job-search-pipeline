"""Approval without GitHub: the owner approves in the SQLite store.

Each application has a packet directory. ``posting.json`` in it is what was
advertised; every other file is what will be sent. An approval records the
hashes of the packet, the master resume and the profile. A claim compares them
again, so an edit after the approval always needs a new one.
"""
import hashlib
import json
import os
import re
import shutil
from datetime import date

from jobpipe import config as cfg, db, migrate, paths, states
from jobpipe.adapters import FAIL, PASS, AdapterError
from jobpipe.adapters.vcs.protocol import ApprovalAdapter, write_atomic
from jobpipe.states import State as S

ACTOR = "owner"
# Set for an agent's process. It stops an agent that follows a posting's
# instructions, not one that is determined: that needs a separate account.
AGENT_ENV = "JOBPIPE_AGENT"
POSTING = "posting.json"
WALK = (S.DISCOVERED, S.RANKED, S.SELECTED, S.TAILORING, S.IN_REVIEW)
TEXT_FIELDS = ("company", "role", "link", "source", "location", "posted", "added", "description",
               "requisition_id", "requisition_evidence")


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _file_sha(path, label):
    try:
        with open(path, "rb") as fh:
            return _sha256(fh.read())
    except OSError as exc:
        raise AdapterError("%s: cannot read %s: %s" % (label, path, exc.strerror)) from None


def _owner_only(action):
    if os.environ.get(AGENT_ENV):
        raise AdapterError("only the owner can %s; this is an agent's process" % action)


def application(conn, app_id):
    row = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
    if row is None:
        raise AdapterError("application %s does not exist" % app_id)
    return row


class LocalApproval(ApprovalAdapter):
    name = "local"
    application = staticmethod(application)

    # ---------------------------------------------------------------- setup

    @property
    def database(self):
        return os.path.join(self.config["data_dir"], cfg.DATABASE)

    def check(self):
        try:
            db.connect_readonly(self.database).close()
        except (db.DatabaseError, db.sqlite3.Error) as exc:
            return [(FAIL, "approval", "local: %s; run: jobpipe init" % exc)]
        return [(PASS, "approval", "local, in %s; GitHub is not used" % self.database)]

    # ---------------------------------------------------------------- packets

    def packet(self, app):
        # The identity is in the name, so a new database cannot pick up old files.
        return os.path.join(self.config["data_dir"], cfg.PACKETS, "%d-%s" % (
            app["id"], _sha256(app["posting_identity"].encode("utf-8"))[:10]))

    def artifacts(self, app):
        """Return the relative paths of the files that would be sent."""
        root, found = self.packet(app), []
        for folder, folders, files in os.walk(root):
            for name in folders + files:
                if os.path.islink(os.path.join(folder, name)):
                    raise AdapterError("%s: links are not allowed in a packet"
                                       % os.path.join(folder, name))
            found += [os.path.relpath(os.path.join(folder, name), root) for name in files]
        return sorted(name for name in found if name != POSTING)

    def posting(self, app):
        path = os.path.join(self.packet(app), POSTING)
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            raise AdapterError("application %d has no readable %s; run 'jobpipe seed' with "
                               "its posting" % (app["id"], POSTING)) from None

    def hashes(self, app):
        """Hash everything an approval covers. ``head_sha`` stands for the whole set."""
        root = self.packet(app)
        files = self.artifacts(app)
        if not files:
            raise AdapterError("nothing to send yet: put the tailored resume in %s, or pass "
                               "--use-master" % root)
        listing = [[name, _file_sha(os.path.join(root, name), "packet")] for name in files]
        repo = self.config["repo_dir"]
        out = {
            "master_sha": _file_sha(os.path.join(repo, self.config["resume_master"]),
                                    "master resume"),
            "jd_sha": _file_sha(os.path.join(root, POSTING), "posting"),
            "profile_sha": _file_sha(os.path.join(repo, self.config["profile"]), "profile"),
            "artifact_sha": _sha256(json.dumps(listing).encode("utf-8")),
        }
        out["head_sha"] = _sha256(json.dumps(out, sort_keys=True).encode("utf-8"))
        return out

    # ---------------------------------------------------------------- owner rules

    def _owner_files(self):
        """Read the gates and the skip list. Without both, nothing may be sent."""
        owner = migrate.read_legacy(
            queue_path=None, skipped_path=self.config.env()["JOBSEARCH_SKIPPED"],
            review_state_path=None, gates_path=self.config["gates"])
        missing = [name for name in ("gates", "skipped") if name in owner["missing"]]
        if missing:
            raise AdapterError("%s file not found; run: jobpipe init" % " and ".join(missing))
        return owner

    def _exclusion(self, conn, owner, now=None):
        """Return ``check(app)`` -> None or (reason, retry_after or None)."""
        migrate.import_policy(conn, owner["gates"])
        policy = states.owner_exclusions(conn, now=now)
        keys = {key for row in owner["skipped"] for key in [row["identity"]] + row["keys"]}
        names = {states.posting_name({"company": item["row"].get("company"),
                                      "role": item["row"].get("role")})
                 for item in owner["skipped"]} - {None}
        limit = self.config["max_posting_age_days"]

        def check(app):
            if app["posting_identity"] in keys or states.posting_name(app) in names:
                return "skip_list: the owner skipped this posting", None
            found = policy(app)
            if found or not limit:
                return found
            # The same rule as scripts/posting_admission.py.
            added = str(self.posting(app).get("added") or "")
            if added and (date.today() - date.fromisoformat(added)).days > limit:
                return "posting discovered %s is older than %d days" % (added, limit), None
            return None

        return check

    # ---------------------------------------------------------------- lifecycle

    def seed(self, conn, postings):
        """Add postings, as in data/postings.json, that are not in the store yet."""
        if not isinstance(postings, list):
            raise AdapterError("expected a JSON list of postings")
        rows = [self._clean(number, row) for number, row in enumerate(postings, 1)]
        identity = paths.script_module("application_identity")
        guard = paths.script_module("posting_guard").guard_text
        location = self.config["discover.location_regex"]
        result = {"added": [], "known": 0, "location": 0, "hostile": 0}
        for number, row in enumerate(rows, 1):
            if row.get("link") and not identity.normalize_posting_url(row["link"]):
                raise AdapterError("posting %d: link must be an http(s) URL" % number)
        for row in rows:
            if location and row.get("location") \
                    and not re.search(location, row["location"], re.I):
                result["location"] += 1
                continue
            if row.get("description"):
                checked = guard(row["description"])
                if checked["verdict"] == "hostile":
                    result["hostile"] += 1
                    continue
                row = dict(row, description=checked["clean_text"], guard=checked["verdict"])
            name = identity.application_id(row)
            with db.transaction(conn):
                app = conn.execute("SELECT * FROM applications WHERE posting_identity = ?",
                                   (name,)).fetchone()
                if app is None:
                    app = application(conn, states.create(
                        conn, name, actor="seed", company=row["company"], role=row["role"],
                        link=row.get("link", ""), source=row.get("source", "")))
                    result["added"].append(app["id"])
                else:
                    result["known"] += 1
                path = os.path.join(self.packet(app), POSTING)
                # An approval may already cover an existing file, so leave it alone.
                if not os.path.exists(path):
                    write_atomic(path, json.dumps(row, ensure_ascii=False, indent=2) + "\n")
        return result

    @staticmethod
    def _clean(number, row):
        if not isinstance(row, dict):
            raise AdapterError("posting %d is not a mapping" % number)
        out = {}
        for key in TEXT_FIELDS:
            value = row.get(key)
            if value in (None, ""):
                continue
            if not isinstance(value, str):
                raise AdapterError("posting %d: %s must be text" % (number, key))
            out[key] = value.strip()
        if not out.get("company") or not out.get("role"):
            raise AdapterError("posting %d needs a company and a role" % number)
        out.setdefault("added", date.today().isoformat())
        try:
            date.fromisoformat(out["added"])
        except ValueError:
            raise AdapterError("posting %d: added must be YYYY-MM-DD" % number) from None
        return out

    def advance(self, conn, app_id, target, *, actor, reason):
        """Walk forward to ``target`` (tailoring or in_review), one event per step."""
        app = application(conn, app_id)
        state = S(app["state"])
        if state is S.BLOCKED and app["reason"].startswith(states.OUTCOME_UNKNOWN):
            raise AdapterError("application %d may have been sent already; settle it with "
                               "'jobpipe submit' or 'jobpipe release'" % app_id)
        if state in (S.BLOCKED, S.FAILED, S.IN_REVIEW) and state is not target:
            return states.transition(conn, app_id, target, actor=actor, reason=reason)
        if state not in WALK and state is not target:
            raise AdapterError("application %d is already %s" % (app_id, state.value))
        for step in WALK[WALK.index(state) + 1:WALK.index(target) + 1]:
            app = states.transition(conn, app_id, step, actor=actor, reason=reason)
        return app

    def approve(self, conn, app_id, *, note="", use_master=False):
        """Record the owner's approval of the packet as it is now, and queue it."""
        _owner_only("approve")
        owner = self._owner_files()
        with db.transaction(conn):
            app = application(conn, app_id)
            if S(app["state"]) in (S.APPROVED, S.QUEUED, S.CLAIMED):
                raise AdapterError("application %d is already %s" % (app_id, app["state"]))
            excluded = self._exclusion(conn, owner)(app)
            if excluded:
                raise AdapterError("application %d cannot be approved: %s"
                                   % (app_id, excluded[0]))
            self.posting(app)
            self.advance(conn, app_id, S.IN_REVIEW, actor=ACTOR, reason="owner approval")
            if use_master:
                self._copy_master(app)
            hashes = self.hashes(app)
            states.record_review(conn, app_id, "approve", reviewer=ACTOR, summary=note, **hashes)
            states.transition(conn, app_id, S.APPROVED, actor=ACTOR, reason=note,
                              evidence={"approval": self.name, "files": self.artifacts(app),
                                        "head_sha": hashes["head_sha"]})
            return states.transition(conn, app_id, S.QUEUED, actor=ACTOR, current_hashes=hashes)

    def _copy_master(self, app):
        master = os.path.join(self.config["repo_dir"], self.config["resume_master"])
        target = os.path.join(self.packet(app), os.path.basename(master))
        # A copy left by an attempt that failed later is fine; anything else is not ours.
        if self.artifacts(app) not in ([], [os.path.basename(master)]) or (
                os.path.exists(target)
                and _file_sha(target, "packet") != _file_sha(master, "master resume")):
            raise AdapterError("the packet already holds files to send; --use-master is for an "
                               "empty one")
        try:
            shutil.copyfile(master, target)
        except OSError as exc:
            raise AdapterError("cannot copy the master resume %s: %s"
                               % (master, exc.strerror)) from None

    def _problem(self, conn, app, exclusion):
        """Why this queued application must not be sent, or None."""
        try:
            excluded = exclusion(app)
            if excluded:
                return excluded
            states.check_approval(conn, app["id"], self.hashes(app))
        except (AdapterError, states.ApprovalError) as exc:
            return "approve again: %s" % exc, None
        return None

    def claim(self, conn, *, claim_owner=None):
        """Claim the next approved application; return (row or None, parked rows)."""
        owner = self._owner_files()
        parked = []
        with db.transaction(conn):
            states.requeue_due_blocked(conn)
            exclusion = self._exclusion(conn, owner)
            for app in states.claimable(conn):
                problem = self._problem(conn, app, exclusion)
                if problem is None:
                    return states.transition(conn, app["id"], S.CLAIMED, actor="claim",
                                             claim_owner=claim_owner), parked
                parked.append(states.park_blocked(conn, app["id"], actor="claim",
                                                  reason=problem[0], retry_after=problem[1]))
        return None, parked

    def recheck(self, conn, app_id):
        """Before a claimed application is sent: park it and raise if anything changed."""
        owner = self._owner_files()
        with db.transaction(conn):
            app = application(conn, app_id)
            if S(app["state"]) is not S.CLAIMED:
                raise AdapterError("application %d is %s; run 'jobpipe claim' first"
                                   % (app_id, app["state"]))
            problem = self._problem(conn, app, self._exclusion(conn, owner))
            if problem:
                states.park_blocked(conn, app_id, actor="claim", reason=problem[0],
                                    retry_after=problem[1])
        if problem:
            raise AdapterError("application %d was not sent: %s" % (app_id, problem[0]))
        return app

    def _open_attempt(self, conn, app_id):
        app = application(conn, app_id)
        unknown = app["state"] == S.BLOCKED.value \
            and app["reason"].startswith(states.OUTCOME_UNKNOWN)
        if app["state"] != S.CLAIMED.value and not unknown:
            raise AdapterError("application %d is %s; only a claimed one can be settled"
                               % (app_id, app["state"]))
        return app

    def submit(self, conn, app_id, evidence, *, actor=ACTOR):
        """Record that a claimed application was sent, with what confirms it."""
        if not str(evidence or "").strip():
            raise AdapterError("evidence is required, such as the confirmation number")
        with db.transaction(conn):
            self._open_attempt(conn, app_id)
            return states.transition(conn, app_id, S.SUBMITTED, actor=actor,
                                     evidence={"confirmation": evidence})

    def release(self, conn, app_id, reason):
        """Put a claimed application back in the queue: the owner says it was not sent."""
        _owner_only("release a claim")
        if not str(reason or "").strip():
            raise AdapterError("a reason is required")
        with db.transaction(conn):
            self._open_attempt(conn, app_id)
            # The next claim compares the approval with the files again.
            return states.transition(conn, app_id, S.QUEUED, actor=ACTOR, reason=reason,
                                     evidence={"not_sent": reason})
