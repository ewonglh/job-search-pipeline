"""Behavioural tests for JOBPIPE_SHADOW_DB: the real queue.py, then shadow-diff.

queue.py runs as its own process against a local Git origin. Only the network is
replaced: ``gh`` is a stub on PATH and the job description fetch returns a text.
Nothing here imports the legacy files, so SQLite only knows what was mirrored.
"""
import contextlib
from datetime import date
import io
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from test_isolation import isolate  # noqa: E402

isolate()

from jobpipe import cli, db, dual_write, migrate, states  # noqa: E402

URL = "https://jobs.example.com/"
RUNNER = ["--runner-id", "run-1", "--session-ref", "session-1"]
CONFIRMED = ["--date", "2027-01-05", "--sent", "resume and answers",
             "--confirmation-evidence", "Application received page was shown"]

# queue.py as __main__, with a canned job description instead of a page fetch.
LAUNCH = """
import runpy, sys
script = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path.insert(0, script.rsplit("/", 1)[0])
import tailor
tailor.fetch_jd = lambda posting: {"jd_text": "Current internship description. " * 20}
runpy.run_path(script, run_name="__main__")
"""
GH = """#!%s
import json, sys
if sys.argv[1] == "api":
    nodes = json.load(open(%r))
    print(json.dumps({"data": {"repository": {"pullRequests": {
        "nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}))
else:
    print(json.dumps({"files": [{"path": "variants/example-%%s/resume.tex" %% sys.argv[3]}]}))
"""
VERIFIER = """
import json, sys
request = json.load(sys.stdin)
owner = request["owner"]
print(json.dumps(dict({key: owner[key] for key in (
    "pr_number", "attempt_id", "runner_id", "session_ref")},
    schema="job-search-browser-termination-verdict/v1", verified=True,
    challenge=request["challenge"], state="fenced", in_flight_rejected=True,
    verifier_id="synthetic-verifier")))
"""


def merged(number, **extra):
    return dict({
        "number": number, "title": "app(example-%d): Software Engineer Intern" % number,
        "headRefName": "app/example-%d" % number, "headRefOid": "head-%d" % number,
        "mergedAt": "2027-01-01T00:00:%02dZ" % number, "mergeCommit": {"oid": "m-%d" % number},
        "mergedBy": {"login": "example-user"}, "body": "Posting: %s%d" % (URL, number),
        "url": "https://github.com/example-user/resume/pull/%d" % number}, **extra)


class Sandbox:
    """One private set of flat files, resume repo and shadow database."""

    def __init__(self, root, prs, tracker="[]\n"):
        self.root = Path(root)
        self.repo, self.state = self.root / "repo", self.root / "state"
        self.queue = self.state / "queue.yaml"
        self.skipped, self.gates = self.state / "skipped.yaml", self.state / "gates.yaml"
        self.reviews = self.state / "review_state.json"
        self.database = self.state / "jobpipe.sqlite3"
        self.config = self.root / "config.yaml"
        for path in (self.repo / "data", self.state, self.root / "bin", self.root / "home"):
            path.mkdir(parents=True)
        self.skipped.write_text("[]\n")
        self.gates.write_text("[]\n")
        self.reviews.write_text('{"reviewed": {}}')
        self.config.write_text("github:\n  repo: example-user/resume\nrepo_dir: %s\ndata_dir: %s\n"
                               % (self.repo, self.state))
        (self.root / "prs.json").write_text(json.dumps([merged(n) for n in prs]))
        gh = self.root / "bin" / "gh"
        gh.write_text(GH % (sys.executable, str(self.root / "prs.json")))
        gh.chmod(0o755)
        (self.root / "verifier.py").write_text(VERIFIER)
        (self.root / "resume.pdf").write_bytes(b"%PDF-1.4\nsynthetic\n%%EOF\n")
        (self.root / "answers.json").write_text('{"availability": "synthetic term"}\n')
        # Nothing from the caller's own setup may leak into a run.
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("JOBSEARCH_", "JOBPIPE_", "GIT_"))}
        self.env.update({
            "HOME": str(self.root / "home"),
            "PATH": "%s%s%s" % (self.root / "bin", os.pathsep, os.environ["PATH"]),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Synthetic", "GIT_AUTHOR_EMAIL": "synthetic@example.invalid",
            "GIT_COMMITTER_NAME": "Synthetic", "GIT_COMMITTER_EMAIL": "synthetic@example.invalid",
            "GIT_AUTHOR_DATE": "2027-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2027-01-01T00:00:00Z",
            "JOBSEARCH_REPO": str(self.repo), "JOBSEARCH_QUEUE": str(self.queue),
            "JOBSEARCH_SKIPPED": str(self.skipped), "JOBSEARCH_GATES": str(self.gates),
            "JOBSEARCH_REVIEW_STATE": str(self.reviews),
            "JOBSEARCH_SNAPSHOT_ROOT": str(self.state / "snapshots"),
            "JOBSEARCH_INTAKE_DIR": str(self.state / "intake"),
            "JOBSEARCH_GH_REPO": "example-user/resume",
            "JOBSEARCH_BROWSER_OWNERSHIP_VERIFIER": "%s %s" % (
                shlex.quote(sys.executable), shlex.quote(str(self.root / "verifier.py")))})
        today = date.today().isoformat()
        (self.repo / "data" / "postings.json").write_text(json.dumps([
            {"company": "Example %d" % n, "role": "Software Engineer Intern",
             "title": "Software Engineer Intern", "source": "Fixture", "link": URL + str(n),
             "added": today} for n in prs]))
        (self.repo / "data" / "profile.yaml").write_bytes(
            (ROOT / "demo" / "repo" / "data" / "profile.yaml").read_bytes())
        (self.repo / "applications.yaml").write_text(tracker)
        origin = str(self.root / "origin.git")
        self.git("init", "-q", "--bare", "-b", "main", origin)
        self.git("init", "-q", "-b", "main", ".")
        self.git("remote", "add", "origin", origin)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "fixture")
        self.git("push", "-q", "origin", "main")

    def git(self, *args):
        subprocess.run(["git"] + list(args), cwd=str(self.repo), env=self.env, check=True,
                       capture_output=True)

    def script(self, name, *args, shadow=True):
        env = dict(self.env)
        if shadow:
            env["JOBPIPE_SHADOW_DB"] = str(self.database if shadow is True else shadow)
        return subprocess.run(
            [sys.executable, "-c", LAUNCH, str(ROOT / "scripts" / name)] + list(map(str, args)),
            env=env, capture_output=True, text=True)

    def run(self, *args, **kwargs):
        return self.script("queue.py", *args, **kwargs)

    def rows(self):
        out = self.run("list", "--json", shadow=None).stdout
        return {row["pr_number"]: row for row in json.loads(out)}

    def cli(self, *args):
        """Run jobpipe in-process with the ambient shadow override isolated."""
        env = {key: value for key, value in os.environ.items()
               if key != "JOBPIPE_SHADOW_DB"}
        out = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
            code = cli.main(list(args))
        return code, out.getvalue()

    def diff(self, *args):
        return self.cli("shadow-diff", "--config", str(self.config), *args)

    def app(self, number):
        with contextlib.closing(db.connect_readonly(self.database)) as conn:
            return conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                (number,)).fetchone()

    def moves(self, number):
        with contextlib.closing(db.connect_readonly(self.database)) as conn:
            return [row["to_state"] for row in conn.execute(
                "SELECT to_state FROM events WHERE application_id = ? ORDER BY id",
                (self.app(number)["id"],))]


class LifecycleTests(unittest.TestCase):
    """One long run, compared after every command; each test then uses a copy."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.box = box = Sandbox(cls.tmp.name, range(1, 8), tracker=(
            "- company: Example 50\n  role: Intern\n  link: %s50\n  pr_number: 50\n"
            "  status: applied\n  applied_date: 2026-12-01\n" % URL))

        def step(*args, code=0):
            done = box.run(*args)
            context = "%s\n%s%s" % (" ".join(map(str, args)), done.stdout, done.stderr)
            assert done.returncode == code, context
            assert "shadow" not in done.stderr, context
            diff, report = box.diff()
            assert diff == 0, context + report
            return done.stdout

        def claim(number, *extra):
            item = json.loads(step("claim", "--next", "--json", *(RUNNER + list(extra))))
            item = item.get("claim", item)
            assert item["pr_number"] == number, item
            return ["--pr", number, "--attempt-id", item["attempt_id"]]

        def finish(attempt):
            step("finish-attempt", *(attempt + RUNNER + ["--termination-evidence", "{}"]))

        def outcome(status, attempt, observation):
            step("status", "--status", status, "--notes", observation,
                 "--evidence-source", "application form page",
                 "--evidence-observation", observation, *(attempt + RUNNER))
            finish(attempt)

        # An older application, known to the tracker alone, is recorded by name.
        assert box.run("init").returncode == 0
        assert box.diff()[0] == 1
        assert box.script("shadow_mirror.py", "tracker", "--pr", 50).stderr == ""
        step("init")
        step("enqueue")
        # 1: blocked, resumed, then submitted with its tracker row
        first = claim(1)
        outcome("blocked", first, "captcha blocked the form from loading")
        step("resume", *(first + ["--evidence-source", "application captcha",
                                  "--evidence-observation", "captcha was cleared by the owner"]))
        again = claim(1)
        materials = ["--pdf", box.root / "resume.pdf", "--answers", box.root / "answers.json"]
        step("prepare-snapshot", *(again + RUNNER + materials + [
            "--operator-verification", "I checked the selected PDF and answers."]))
        step("verify-snapshot", *(again + RUNNER + materials))
        step("begin-submit", *(again + RUNNER))
        step("status", "--status", "submitted", *(again + RUNNER + CONFIRMED))
        finish(again)
        # 2: closed posting retires; 3: failed on the form; 4: failed before any claim
        outcome("skipped", claim(2), "the posting is closed to applicants")
        outcome("failed", claim(3), "the form returned an error")
        step("status", "--pr", 4, "--status", "failed", "--notes", "wrong variant")
        # 5: outcome unknown, then found not to have been sent; 6 the same, but sent
        for number, result in ((5, "retry"), (6, "submitted")):
            attempt = claim(number)
            step("prepare-snapshot", *(attempt + RUNNER + materials + [
                "--operator-verification", "I checked the selected PDF and answers."]))
            step("verify-snapshot", *(attempt + RUNNER + materials))
            step("begin-submit", *(attempt + RUNNER))
            finish(attempt)
            assert box.app(number)["reason"].startswith(states.OUTCOME_UNKNOWN)
            step("reconcile", "--result", result, "--evidence-source", "employer portal history",
                 "--evidence-observation",
                 "no application is listed" if result == "retry" else
                 "portal shows the application as submitted",
                 *(attempt + (CONFIRMED if result == "submitted" else [])))
            if result == "retry":
                outcome("skipped", claim(5), "the posting is closed to applicants")
        # 7: refused by the owner's permanent gate retires with policy_hold;
        # then the owner applied for by hand.
        box.gates.write_text('- company_aliases: [Example 7]\n  gate_until: "2099-12-31"\n'
                             '  reason: "owner said no"\n')
        done = box.run("claim", "--next", "--defer-unclaimable", "--json", *RUNNER)
        deferred = json.loads(done.stdout)["deferred"][0]
        assert (deferred["status"], deferred["retired_reason"]) == (
            "retired", "policy_hold"), done
        assert box.app(7)["state"] == "retired", done
        box.gates.write_text("[]\n")
        step("status", "--pr", 7, "--status", "submitted", "--manual-override",
             "--notes", "owner applied by hand", *CONFIRMED, code=1)   # 1: no snapshot to finalise

    def setUp(self):
        """Point the shared sandbox's state at a fresh copy for this test."""
        for name in ("state", "repo"):
            copy = Path(self.tmp.name) / (name + ".saved")
            if not copy.exists():
                shutil.copytree(str(getattr(self.box, name)), str(copy))
            shutil.rmtree(str(getattr(self.box, name)))
            shutil.copytree(str(copy), str(getattr(self.box, name)))

    def sql(self, statement, *values):
        with contextlib.closing(sqlite3.connect(str(self.box.database))) as conn, conn:
            conn.execute(statement, values)

    def mismatches(self):
        code, out = self.box.diff("--json")
        report = json.loads(out)
        self.assertEqual(code, 1 if report["mismatches"] else 0)
        return [(m["kind"], m["pr_number"], m["field"], m["legacy"], m["db"])
                for m in report["mismatches"]]

    def test_every_move_is_an_event_and_nothing_was_imported(self):
        self.assertEqual({n: row["status"] for n, row in self.box.rows().items()}, {
            1: "submitted", 2: "retired", 3: "failed", 4: "failed", 5: "retired",
            6: "submitted", 7: "submitted"})
        self.assertEqual({n: self.box.moves(n) for n in range(1, 8)}, {
            1: ["queued", "claimed", "blocked", "queued", "claimed", "submitted"],
            2: ["queued", "claimed", "retired"], 3: ["queued", "claimed", "failed"],
            4: ["queued", "failed"],
            5: ["queued", "claimed", "blocked", "queued", "claimed", "retired"],
            6: ["queued", "claimed", "blocked", "submitted"],
            7: ["queued", "retired", "submitted"]})
        self.assertEqual((self.box.app(2)["state"], self.box.app(2)["reason"]),
                         ("retired", "posting_closed: the posting is closed to applicants"))
        with contextlib.closing(db.connect_readonly(self.box.database)) as conn:
            self.assertIsNone(db.get_meta(conn, "legacy_imported_at"))
            self.assertEqual([row[0] for row in conn.execute("SELECT DISTINCT actor FROM events")],
                             [states.SHADOW_ACTOR])
            copied = [json.loads(row[0]) for row in conn.execute(
                "SELECT evidence_json FROM events WHERE evidence_json LIKE '%copied%'")]
        self.assertEqual([item["pr_number"] for item in copied], [7])   # the manual override
        self.assertEqual(len(json.loads(self.box.app(1)["payload_json"])["tracker"]), 1)
        self.assertEqual(self.mismatches(), [])

    def test_a_corrupt_legacy_row_is_named(self):
        text = self.box.queue.read_text()
        self.box.queue.write_text(text.replace("status: retired", "status: blocked", 1))
        self.assertNotEqual(self.box.queue.read_text(), text)
        found = self.mismatches()
        self.assertIn(("state", 2, "state", "blocked", "retired"), found)
        self.assertEqual({(kind, number) for kind, number, *_ in found},
                         {("state", 2), ("payload", 2)})
        code, out = self.box.diff()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"(?m)^  state: application %d, PR 2, state$"
                         % self.box.app(2)["id"])

    def test_a_corrupt_database_row_is_named_and_not_repaired(self):
        self.sql("UPDATE applications SET state = 'queued' WHERE pr_number = 3")
        for _ in range(2):
            self.assertEqual(self.mismatches(), [("state", 3, "state", "failed", "queued")])
        self.assertRegex(self.box.diff()[1], "state: application [0-9]+, PR 3, state")

    def publish(self, number):
        """Merge one more tailoring PR, with its posting on main."""
        stamp = "2027-01-01T00:01:%02dZ" % (number % 60)
        (self.box.root / "prs.json").write_text(json.dumps([merged(number, mergedAt=stamp)]))
        postings = self.box.repo / "data" / "postings.json"
        rows = json.loads(postings.read_text())
        postings.write_text(json.dumps(rows + [
            dict(rows[0], company="Example %d" % number, link=URL + str(number))]))
        self.box.git("commit", "-q", "-am", "posting")
        self.box.git("push", "-q", "-f", "origin", "main")

    def test_a_write_without_shadow_mode_is_found_until_an_import(self):
        self.publish(98)
        self.assertEqual(self.box.run("enqueue", shadow=None).returncode, 0)
        self.assertEqual(self.mismatches(), [("missing", 98, None, "queued", None)])
        # Mirrored moves are copies, so an import may also correct a wrong state.
        self.sql("UPDATE applications SET state = 'claimed' WHERE pr_number = 4")
        self.assertEqual(self.box.cli("import-legacy", "--config", str(self.box.config))[0], 0)
        self.assertEqual(self.mismatches(), [])
        done = self.box.run("claim", "--next", *RUNNER)
        self.assertEqual((done.returncode, self.mismatches()), (0, []), done.stderr)
        self.assertEqual(self.box.moves(98), ["queued", "claimed"])

    def test_owner_records(self):
        """Files that people or other programs write are recorded one row at a time."""
        def record(*args, **kwargs):
            done = self.box.script("shadow_mirror.py", *args, **kwargs)
            self.assertEqual((done.returncode, done.stdout), (0, ""))
            return done.stderr

        skip = '- company: Example 20\n  role: Intern\n  link: %s20\n  reason: "not a fit"\n' % URL
        self.box.skipped.write_text(skip + skip.replace("20", "21"))
        self.assertEqual(record("skipped", "--link", URL + "20", shadow=None), "")
        self.assertEqual([m[0] for m in self.mismatches()], ["missing", "missing"])
        self.assertEqual(record("skipped", "--link", URL + "20/?utm_source=x"), "")
        self.assertEqual([m[0] for m in self.mismatches()], ["missing"])    # only what was named
        self.assertEqual(record("skipped", "--link", URL + "21"), "")
        self.assertEqual(self.mismatches(), [])
        self.box.skipped.write_text(skip)       # the owner reconsiders 21
        self.assertEqual([m[0] for m in self.mismatches()], ["extra"])
        self.assertEqual(record("skipped", "--link", URL + "21"), "")
        self.assertEqual(self.mismatches(), [])

        entry = {"verdict": "hold", "top": "waiting"}
        self.box.reviews.write_text(json.dumps({"reviewed": {"1": entry, "99": entry}}))
        self.assertEqual([m[0] for m in self.mismatches()], ["missing_review"] * 2)
        self.assertEqual(record("reviews", "--pr", 1) + record("reviews", "--pr", 99), "")
        self.assertEqual(self.mismatches(), [])
        entry["verdict"] = "approve"
        self.box.reviews.write_text(json.dumps({"reviewed": {"1": entry, "99": entry}}))
        self.assertIn("review", [m[0] for m in self.mismatches()])
        self.assertEqual(record("reviews", "--pr", 1) + record("reviews", "--pr", 99), "")
        self.assertEqual(self.mismatches(), [])
        self.assertIn("no review of PR 5", record("reviews", "--pr", 5))

        # 99 is merged after its review: the review follows it to the new application.
        self.publish(99)
        done = self.box.run("enqueue")
        self.assertEqual((done.returncode, self.mismatches()), (0, []), done.stderr)
        self.assertEqual(self.box.app(99)["state"], "queued")


class QueueIdentityTests(unittest.TestCase):
    """Verified requisitions and PR collisions keep one posting per application."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_enqueue_with_requisition_joins_work_application(self):
        box = Sandbox(self.tmp / "box", (1,))
        self.assertEqual(box.run("init").returncode, 0)
        work = box.state / "work"
        work.mkdir()
        (work / "example-1.json").write_text(json.dumps({
            "slug": "example-1", "company": "Example 1",
            "role": "Software Engineer Intern", "link": URL + "1", "status": "ready"}))
        code, out = box.cli("import-legacy", "--config", str(box.config))
        self.assertEqual(code, 0, out)
        with contextlib.closing(db.connect_readonly(box.database)) as conn:
            app = conn.execute("SELECT * FROM applications").fetchone()
        self.assertEqual(app["posting_identity"], "link:" + URL + "1")

        postings = box.repo / "data" / "postings.json"
        rows = json.loads(postings.read_text())
        rows[0].update({"requisition_id": "REQ-1", "requisition_evidence": "employer ATS"})
        postings.write_text(json.dumps(rows))
        box.git("commit", "-q", "-am", "verified requisition")
        box.git("push", "-q", "origin", "main")

        done = box.run("enqueue")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("shadow", done.stderr)
        self.assertEqual(box.rows()[1]["requisition_id"], "REQ-1")
        after = box.app(1)
        self.assertEqual((after["id"], after["posting_identity"]),
                         (app["id"], app["posting_identity"]))
        code, report = box.diff()
        self.assertEqual(code, 0, report)

    def test_queue_row_sharing_only_a_pr_does_not_overwrite_an_application(self):
        box = Sandbox(self.tmp / "collision", (20,))
        self.assertEqual(box.run("init").returncode, 0)
        self.assertEqual(box.run("enqueue").returncode, 0)
        real = box.app(20)
        stray = {"company": "Dup Co", "role": "Swe",
                 "link": "https://fixture.invalid/jobs/dup", "pr_number": 20,
                 "enqueued_at": "2026-10-06T09:00:00Z", "status": "queued"}
        with contextlib.closing(db.connect(box.database)) as conn:
            self.assertEqual(dual_write.mirror_rows(conn, "queue", [], [stray]), [])
            row = conn.execute("SELECT * FROM applications WHERE id = ?",
                               (real["id"],)).fetchone()
            stored = json.loads(row["payload_json"])["queue"]
        self.assertEqual((row["company"], row["link"], row["state"]),
                         ("Example 20", URL + "20", "queued"))
        self.assertEqual([item["link"] for item in stored], [URL + "20"])
        code, out = box.diff("--json")
        report = json.loads(out)
        self.assertEqual(code, 1)
        self.assertEqual(report["counts"], {"extra": 1})


class QueueWriteTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def box(self, name="box", prs=(1, 2)):
        return Sandbox(self.tmp / name, prs)

    def test_unset_and_unusable_databases_never_change_the_queue(self):
        (self.tmp / "file").write_text("")
        readonly = self.tmp / "readonly.sqlite3"
        readonly.write_bytes(b"not a database, and never replaced")
        results = {}
        for name, shadow in (("unset", None), ("blank", " "), ("on", True),
                             ("unwritable", self.tmp / "file" / "sub" / "x.sqlite3"),
                             ("damaged", readonly)):
            box = self.box(name)
            log, runs = "", []
            for args in (["init"], ["enqueue"],
                         ["status", "--pr", 1, "--status", "failed", "--notes", "wrong variant"]):
                done = box.run(*args, shadow=shadow)
                log += done.stderr
                runs.append((done.returncode, re.sub(r'"recorded_at": "[^"]*"', "", done.stdout)
                             .replace(str(box.root), "")))
            self.assertEqual([code for code, _ in runs], [0, 0, 0], log)
            quiet = "".join(line for line in log.splitlines(True) if "shadow" not in line)
            results[name] = (box.queue.read_bytes(), runs, quiet.replace(str(box.root), ""))
            self.assertEqual(box.database.exists(), name == "on")
            # init, one write for each of the two merged PRs, and status
            self.assertEqual(log.count("shadow: warning: not updated"),
                             4 if name in ("unwritable", "damaged") else 0, log)
            self.assertNotIn("Traceback", log)
        for name, result in results.items():
            self.assertEqual(result, results["unset"], name)
        self.assertEqual(readonly.read_bytes(), b"not a database, and never replaced")

    def test_unset_loads_nothing_new(self):
        box = self.box()
        code = ("import sys; sys.path.insert(0, %r); import queue as q; q.init_queue(%r); "
                "assert not [m for m in sys.modules if m.startswith(('jobpipe', 'shadow', "
                "'sqlite3'))]" % (str(ROOT / "scripts"), str(box.queue)))
        subprocess.run([sys.executable, "-c", code], env=box.env, check=True)

    def test_a_locked_database_is_a_gap_the_diff_reports(self):
        box = self.box()
        self.assertEqual(box.run("init").returncode, 0)
        with contextlib.closing(sqlite3.connect(str(box.database), isolation_level=None)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            done = box.run("enqueue", "--limit", 1)
            conn.execute("ROLLBACK")
        self.assertEqual(done.returncode, 0)
        self.assertIn("locked", done.stderr)
        self.assertEqual(box.run("enqueue").returncode, 0)     # the next write mirrors itself only
        code, out = box.diff("--json")
        self.assertEqual(code, 1)
        self.assertEqual([(m["kind"], m["pr_number"]) for m in json.loads(out)["mismatches"]],
                         [("missing", 1)])
        done = box.run("status", "--pr", 1, "--status", "failed", "--notes", "wrong variant")
        self.assertIn("already different", done.stderr)
        self.assertEqual(box.diff()[0], 0)

    def test_a_claim_the_policy_forbids_is_refused_and_reported(self):
        box = self.box()
        box.run("init")
        box.run("enqueue")
        with contextlib.closing(db.connect(box.database)) as conn:
            conn.execute("INSERT INTO policy (match_pattern, action, reason, origin) "
                         "VALUES (?, 'ban', 'x', 'legacy')", (states.company_pattern("Example 1"),))
        done = box.run("claim", "--next", *RUNNER)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("queue row of PR 1 not mirrored: policy ban", done.stderr)
        self.assertEqual(box.rows()[1]["status"], "in_progress")
        code, out = box.diff("--json")
        report = json.loads(out)
        self.assertEqual((code, report["counts"]["state"], report["counts"]["extra_policy"]),
                         (1, 1, 1))
        self.assertIn("extra_policy: company:example 1\n", box.diff()[1])


class DropTests(unittest.TestCase):
    """jobpipe drop resolves shadow_db from config and mirrors the skip."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def box(self, name="box", prs=(1, 2, 3)):
        box = Sandbox(self.tmp / name, prs)
        box.shadow = box.state / "mirror.sqlite3"
        box.config.write_text(box.config.read_text() + "shadow_db: %s\n" % box.shadow)
        return box

    def run_box(self, box, *args):
        return box.run(*args, shadow=box.shadow)

    def app(self, box, number):
        with contextlib.closing(db.connect_readonly(box.shadow)) as conn:
            return conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                (number,)).fetchone()

    def moves(self, box, number):
        with contextlib.closing(db.connect_readonly(box.shadow)) as conn:
            return [row["to_state"] for row in conn.execute(
                "SELECT to_state FROM events WHERE application_id = ? ORDER BY id",
                (self.app(box, number)["id"],))]

    def jobpipe(self, box, *args):
        env = dict(box.env)
        env.pop("JOBPIPE_SHADOW_DB", None)
        env["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "jobpipe", *args, "--config", str(box.config)],
            cwd=str(ROOT), env=env, capture_output=True, text=True)

    def test_drop_queued_blocked_and_unknown_rows_uses_config_shadow_db(self):
        box = self.box()
        self.assertEqual(self.run_box(box, "init").returncode, 0)
        self.assertEqual(self.run_box(box, "enqueue").returncode, 0)
        claimed = json.loads(self.run_box(box, "claim", "--pr", "1", *RUNNER,
                                          "--json").stdout)
        attempt = ["--pr", "1", "--attempt-id", claimed["attempt_id"]]
        done = self.run_box(box, "status", "--status", "blocked", "--notes",
                            "captcha blocked the form from loading",
                            "--evidence-source", "application form page",
                            "--evidence-observation",
                            "captcha blocked the form from loading", *(attempt + RUNNER))
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.run_box(box, "finish-attempt", *(attempt + RUNNER + [
            "--termination-evidence", "{}"]))
        self.assertEqual(done.returncode, 0, done.stderr)

        # Drop the queued row so PR 3 becomes the next FIFO candidate.
        done = self.jobpipe(box, "drop", "--pr", "2", "--note",
                            "owner dropped queued duplicate")
        self.assertEqual(done.returncode, 0, done.stderr)
        row = box.rows()[2]
        self.assertEqual(row["status"], "skipped")
        self.assertEqual(row["skip_note"], "owner dropped queued duplicate")
        self.assertRegex(row["skipped_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertNotIn("attempt_history", row)
        self.assertEqual(json.loads(row["reconciliation_evidence"])["dropped_from"],
                         "queued")
        self.assertEqual(self.app(box, 2)["state"], "skipped")
        self.assertEqual(self.app(box, 2)["reason"], "owner dropped queued duplicate")
        self.assertEqual(self.app(box, 2)["attempts"], 0)

        claimed = json.loads(self.run_box(box, "claim", "--next", *RUNNER,
                                          "--json").stdout)
        self.assertEqual(claimed["pr_number"], 3, claimed)
        attempt = ["--pr", "3", "--attempt-id", claimed["attempt_id"]]
        done = self.run_box(box, "finish-attempt", *(attempt + RUNNER + [
            "--termination-evidence", "{}"]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.app(box, 3)["reason"].startswith(states.OUTCOME_UNKNOWN))

        for number, note in (
                (1, "-captcha cannot be solved for this posting"),
                (3, "owner decided not to apply after closing the tab")):
            with self.subTest(pr=number):
                before = box.rows()[number]["status"]
                done = self.jobpipe(box, "drop", "--pr", str(number),
                                    "--note=" + note)
                self.assertEqual(done.returncode, 0, done.stderr)
                row = box.rows()[number]
                self.assertEqual(row["status"], "skipped")
                self.assertEqual(row["skip_note"], note)
                self.assertEqual(row["attempt_state"], "skipped")
                self.assertRegex(row["skipped_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
                evidence = json.loads(row["reconciliation_evidence"])
                self.assertEqual(evidence["dropped_from"], before)
                self.assertEqual(evidence["observation"], note)
                history = json.loads(row["attempt_history"])
                self.assertEqual(history[-1]["reconciliation"]["kind"], "owner_skip")
                app = self.app(box, number)
                self.assertEqual(app["state"], "skipped")
                self.assertEqual(self.moves(box, number)[-1], "skipped")
        code, report = box.diff()
        self.assertEqual(code, 0, report)

        done = self.jobpipe(box, "drop", "--pr", "1", "--note", "drop it again")
        self.assertEqual(done.returncode, 2)
        self.assertIn("drop applies only", done.stderr)
        self.assertEqual(box.rows()[1]["status"], "skipped")

    def test_drop_refuses_active_terminal_and_missing_rows(self):
        box = self.box(prs=(1, 2, 3, 4))
        self.assertEqual(self.run_box(box, "init").returncode, 0)
        self.assertEqual(self.run_box(box, "enqueue").returncode, 0)
        self.run_box(box, "claim", "--pr", "1", *RUNNER, "--json")
        done = self.run_box(box, "status", "--pr", "2", "--status", "failed",
                            "--notes", "wrong variant")
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.run_box(
            box, "status", "--pr", "3", "--status", "submitted", "--manual-override",
            "--notes", "owner applied by hand", "--date", "2027-01-05",
            "--sent", "resume and answers", "--confirmation-evidence",
            "Application received page was shown", "--no-tracker")
        self.assertIn(done.returncode, (0, 1), done.stderr)
        done = self.jobpipe(box, "drop", "--pr", "4", "--note", "first drop")
        self.assertEqual(done.returncode, 0, done.stderr)
        before = box.rows()
        for number, expected in ((1, "in_progress"), (2, "failed"),
                                 (3, "submitted"), (4, "skipped")):
            with self.subTest(pr=number):
                done = self.jobpipe(box, "drop", "--pr", str(number), "--note", "refused")
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn("drop applies only", done.stderr)
                self.assertEqual(box.rows()[number]["status"], expected)
        done = self.jobpipe(box, "drop", "--pr", "999", "--note", "missing")
        self.assertEqual(done.returncode, 2)
        self.assertIn("PR #999", done.stderr)
        self.assertEqual({n: row["status"] for n, row in box.rows().items()},
                         {n: row["status"] for n, row in before.items()})

    @unittest.skipIf(os.name == "nt", "POSIX file lock test")
    def test_drop_waits_for_the_queue_lock(self):
        box = self.box(prs=(1,))
        self.assertEqual(self.run_box(box, "init").returncode, 0)
        self.assertEqual(self.run_box(box, "enqueue").returncode, 0)
        import fcntl
        lock = open(str(box.queue) + ".lock", "a+b")
        self.addCleanup(lock.close)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        env = dict(box.env)
        env.pop("JOBPIPE_SHADOW_DB", None)
        env["PYTHONPATH"] = str(ROOT)
        proc = subprocess.Popen(
            [sys.executable, "-m", "jobpipe", "drop", "--pr", "1",
             "--note", "owner dropped under lock", "--config", str(box.config)],
            cwd=str(ROOT), env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            with self.assertRaises(subprocess.TimeoutExpired):
                proc.wait(timeout=0.5)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        out, err = proc.communicate(timeout=20)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(box.rows()[1]["status"], "skipped")


class RetireTests(unittest.TestCase):
    """jobpipe retire resolves shadow_db from config and mirrors terminal rows."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def box(self, name="box", prs=(1, 2, 3, 4, 5)):
        box = Sandbox(self.tmp / name, prs)
        box.shadow = box.state / "mirror.sqlite3"
        box.config.write_text(box.config.read_text() + "shadow_db: %s\n" % box.shadow)
        return box

    def run_box(self, box, *args):
        return box.run(*args, shadow=box.shadow)

    def app(self, box, number):
        with contextlib.closing(db.connect_readonly(box.shadow)) as conn:
            return conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                (number,)).fetchone()

    def moves(self, box, number):
        with contextlib.closing(db.connect_readonly(box.shadow)) as conn:
            return [row["to_state"] for row in conn.execute(
                "SELECT to_state FROM events WHERE application_id = ? ORDER BY id",
                (self.app(box, number)["id"],))]

    def jobpipe(self, box, *args):
        env = dict(box.env)
        env.pop("JOBPIPE_SHADOW_DB", None)
        env["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "jobpipe", *args, "--config", str(box.config)],
            cwd=str(ROOT), env=env, capture_output=True, text=True)

    def test_jobpipe_retire_transitions_eligible_rows_and_dual_writes(self):
        box = self.box()
        self.assertEqual(self.run_box(box, "init").returncode, 0)
        self.assertEqual(self.run_box(box, "enqueue").returncode, 0)

        # 1: queued -> retired with reason and note; dual-write reaches retired.
        done = self.jobpipe(box, "retire", "--pr", "1", "--reason", "posting_closed",
                            "--note", "employer closed the posting", "--json")
        self.assertEqual(done.returncode, 0, done.stderr)
        payload = json.loads(done.stdout)
        self.assertEqual(payload["action"], "retire")
        item = payload["item"]
        self.assertEqual((item["status"], item["retired_reason"], item["retired_note"]),
                         ("retired", "posting_closed", "employer closed the posting"))
        self.assertRegex(item["retired_at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(self.app(box, 1)["state"], "retired")
        self.assertEqual(self.moves(box, 1)[-1], "retired")

        # 2: failed -> retired.
        done = self.run_box(box, "status", "--pr", "2", "--status", "failed",
                            "--notes", "wrong variant")
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.jobpipe(box, "retire", "--pr", "2", "--reason", "stale_age")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(box.rows()[2]["status"], "retired")
        self.assertEqual(self.app(box, 2)["state"], "retired")

        # 3: blocked (browser owner released) -> retired.
        claimed = json.loads(self.run_box(box, "claim", "--pr", "3", *RUNNER,
                                          "--json").stdout)
        attempt = ["--pr", "3", "--attempt-id", claimed["attempt_id"]]
        done = self.run_box(box, "status", "--status", "blocked", "--notes",
                            "captcha blocked the form from loading",
                            "--evidence-source", "application form page",
                            "--evidence-observation",
                            "captcha blocked the form from loading", *(attempt + RUNNER))
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.run_box(box, "finish-attempt", *(attempt + RUNNER + [
            "--termination-evidence", "{}"]))
        self.assertEqual(done.returncode, 0, done.stderr)
        done = self.jobpipe(box, "retire", "--pr", "3", "--reason", "bot_gate")
        self.assertEqual(done.returncode, 0, done.stderr)
        item3 = box.rows()[3]
        self.assertEqual(item3["status"], "retired")
        self.assertNotIn("attempt_state", item3)
        history3 = json.loads(item3.get("attempt_history") or "[]")
        self.assertEqual(history3[-1]["attempt_id"], claimed["attempt_id"])
        self.assertEqual(history3[-1]["reconciliation"]["kind"], "owner_retire")
        self.assertEqual(history3[-1]["reconciliation"]["reason"], "bot_gate")

        # 4: an owner gate retires the deferring walk directly; 5 is claimed by
        # the same walk so its live owner can refuse retirement until finish.
        box.gates.write_text('- company_aliases: [Example 4]\n  gate_until: "2099-12-31"\n'
                             '  reason: "owner said no"\n')
        deferred = self.run_box(box, "claim", "--next", "--defer-unclaimable", "--json",
                                *RUNNER)
        self.assertEqual(deferred.returncode, 0, deferred.stderr)
        data = json.loads(deferred.stdout)
        self.assertEqual((data["deferred"][0]["status"],
                          data["deferred"][0]["retired_reason"]),
                         ("retired", "policy_hold"))
        claimed = data["claim"]
        self.assertEqual(claimed["pr_number"], 5)
        box.gates.write_text("[]\n")
        self.assertEqual((box.rows()[4]["status"], box.rows()[4]["retired_reason"]),
                         ("retired", "policy_hold"))

        done = self.jobpipe(box, "retire", "--pr", "5", "--reason", "auth_required")
        self.assertEqual(done.returncode, 2)
        self.assertIn("retire applies only", done.stderr)
        attempt = ["--pr", "5", "--attempt-id", claimed["attempt_id"]]
        done = self.run_box(box, "finish-attempt", *(attempt + RUNNER + [
            "--termination-evidence", "{}"]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(box.rows()[5]["status"], "outcome_unknown")
        done = self.jobpipe(box, "retire", "--pr", "5", "--reason", "auth_required")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(box.rows()[5]["status"], "retired")
        self.assertEqual(self.app(box, 5)["state"], "retired")

        code, report = box.diff()
        self.assertEqual(code, 0, report)

        # Retired is terminal and cannot be retried, claimed or dropped again.
        for args in (["retire", "--pr", "1", "--reason", "duplicate"],
                     ["retry", "--pr", "1"], ["drop", "--pr", "1", "--note", "again"]):
            done = self.jobpipe(box, *args)
            self.assertEqual(done.returncode, 2, args)
        done = self.run_box(box, "claim", "--pr", "1", *RUNNER, "--json")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(box.rows()[1]["status"], "retired")
        # Unknown reason codes are refused.
        done = self.jobpipe(box, "retire", "--pr", "999", "--reason", "posting_closed")
        self.assertEqual(done.returncode, 2)
        self.assertIn("PR #999", done.stderr)

    def test_skipped_history_mirrors_to_retired_without_warning(self):
        box = self.box(prs=(1,))
        self.assertEqual(self.run_box(box, "init").returncode, 0)
        self.assertEqual(self.run_box(box, "enqueue").returncode, 0)
        done = self.run_box(box, "drop", "--pr", "1", "--note", "owner dropped it")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((box.rows()[1]["status"], self.app(box, 1)["state"]),
                         ("skipped", "skipped"))
        box.skipped.write_text(
            "- company: Example 1\n  role: Software Engineer Intern\n"
            "  link: %s1\n  reason: duplicate\n" % URL)
        copied = box.script("shadow_mirror.py", "skipped", "--link", URL + "1",
                            shadow=box.shadow)
        self.assertEqual(copied.returncode, 0, copied.stderr)
        self.assertNotIn("shadow: warning", copied.stderr)
        self.assertEqual(self.app(box, 1)["state"], "skipped")
        done = self.jobpipe(box, "retire", "--pr", "1", "--reason", "posting_closed",
                            "--note", "employer closed the posting")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("not mirrored", done.stderr)
        app = self.app(box, 1)
        self.assertEqual((app["state"], app["reason"]),
                         ("retired", "posting_closed: employer closed the posting"))
        self.assertEqual(self.moves(box, 1)[-1], "retired")
        code, report = box.diff()
        self.assertEqual(code, 0, report)


class ConfigShadowTests(unittest.TestCase):
    """Direct script runs resolve shadow_db from the jobpipe config when the env is unset."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def configured_box(self, name="box", prs=(1, 2), shadow_db=None):
        box = Sandbox(self.tmp / name, prs)
        db_path = shadow_db or box.state / "mirror.sqlite3"
        box.config.write_text(box.config.read_text() + "shadow_db: %s\n" % db_path)
        box.env["JOBPIPE_CONFIG"] = str(box.config)
        self.assertEqual(box.env.get("JOBPIPE_SHADOW_DB"), None)
        return box, Path(str(db_path))

    def test_queue_claim_repair_mirrors_from_config_when_env_is_unset(self):
        box, shadow = self.configured_box()
        for args in (["init"], ["enqueue"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("shadow", done.stderr)
        self.assertTrue(shadow.is_file())
        self.assertEqual(box.rows()[1]["company"], "Example 1")

        # The posting casing changes on main after enqueue; the claim repairs
        # the queued company to the uniquely verified posting and mirrors it.
        postings = box.repo / "data" / "postings.json"
        rows = json.loads(postings.read_text())
        for row in rows:
            if row["link"] == URL + "1":
                row["company"] = "EXAMPLE 1"
        postings.write_text(json.dumps(rows))
        box.git("commit", "-q", "-am", "posting casing")
        box.git("push", "-q", "-f", "origin", "main")

        done = box.run("claim", "--pr", "1", *RUNNER, "--json", shadow=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("shadow", done.stderr)
        item = json.loads(done.stdout)
        self.assertEqual((item["status"], item["company"]), ("in_progress", "EXAMPLE 1"))
        self.assertTrue(json.loads(item["metadata_repair_history"]))

        with contextlib.closing(db.connect_readonly(shadow)) as conn:
            row = conn.execute(
                "SELECT state, company FROM applications WHERE pr_number = 1").fetchone()
        self.assertEqual((row["state"], row["company"]), ("claimed", "EXAMPLE 1"))
        code, report = box.diff()
        self.assertEqual(code, 0, report)

    def test_no_config_and_no_env_is_a_no_op(self):
        box = Sandbox(self.tmp / "plain", (1,))
        for args in (["init"], ["enqueue"],
                     ["status", "--pr", "1", "--status", "failed", "--notes", "wrong variant"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("shadow", done.stderr)
        self.assertFalse(box.database.exists())

        configured = Sandbox(self.tmp / "configured", (1,))
        configured.env["JOBPIPE_CONFIG"] = str(configured.config)
        for args in (["init"], ["enqueue"]):
            done = configured.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertNotIn("shadow", done.stderr)
        self.assertFalse(configured.database.exists())

    def test_unusable_configured_database_warns_and_keeps_the_flat_write(self):
        blocked = self.tmp / "blocked"
        blocked.write_text("")
        box, _ = self.configured_box(shadow_db=blocked / "sub" / "x.sqlite3")
        for args in (["init"], ["enqueue"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("shadow: warning: not updated", done.stderr)
        listed = box.run("list", "--json", shadow=None)
        self.assertEqual(listed.returncode, 0, listed.stderr)
        self.assertEqual([row["pr_number"] for row in json.loads(listed.stdout)], [1, 2])


class RepairMetadataTests(unittest.TestCase):
    """jobpipe repair-metadata aligns item metadata through the shadow mirror."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def configured_box(self, name="box", prs=(1, 2)):
        box = Sandbox(self.tmp / name, prs)
        box.shadow = box.state / "mirror.sqlite3"
        box.config.write_text(box.config.read_text() + "shadow_db: %s\n" % box.shadow)
        box.env["JOBPIPE_CONFIG"] = str(box.config)
        return box

    def publish_postings(self, box, rows):
        (box.repo / "data" / "postings.json").write_text(json.dumps(rows))
        box.git("commit", "-q", "-am", "posting metadata update")
        box.git("push", "-q", "origin", "main")

    def update_posting(self, box, number, **changes):
        path = box.repo / "data" / "postings.json"
        rows = json.loads(path.read_text())
        for row in rows:
            if row["link"] == URL + str(number):
                row.update(changes)
        self.publish_postings(box, rows)

    def jobpipe(self, box, *args):
        env = dict(box.env)
        env.pop("JOBPIPE_SHADOW_DB", None)
        env["PYTHONPATH"] = str(ROOT)
        return subprocess.run(
            [sys.executable, "-m", "jobpipe", *args, "--config", str(box.config)],
            cwd=str(ROOT), env=env, capture_output=True, text=True)

    def app(self, box, number):
        with contextlib.closing(db.connect_readonly(box.shadow)) as conn:
            return conn.execute("SELECT * FROM applications WHERE pr_number = ?",
                                (number,)).fetchone()

    def test_repair_aligns_slug_company_history_and_mirrors(self):
        box = self.configured_box()
        self.update_posting(box, 1, company="Example 1 Software Engineering Intern",
                            role="Software Engineering Intern", source="")
        for args in (["init"], ["enqueue"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        row = box.rows()[1]
        self.assertEqual((row["company"], row["role"], row["source"]),
                         ("Example 1 Software Engineering Intern",
                          "Software Engineering Intern", ""))
        self.assertEqual(self.app(box, 1)["company"],
                         "Example 1 Software Engineering Intern")

        self.update_posting(box, 1, company="Example 1", role="Data Engineering Intern",
                            source="Company ATS")
        before = box.queue.read_bytes()
        done = box.run("repair-metadata", "--pr", "1", "--dry-run", "--json", shadow=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        proposal = json.loads(done.stdout)
        self.assertEqual((proposal["company"], proposal["role"], proposal["source"]),
                         ("Example 1", "Data Engineering Intern", "Company ATS"))
        history = json.loads(proposal["metadata_repair_history"])
        self.assertEqual(history[-1]["reason"],
                         "alignment with uniquely verified posting for claim authorization")
        self.assertEqual(history[-1]["from"]["company"],
                         "Example 1 Software Engineering Intern")
        self.assertEqual(box.queue.read_bytes(), before)
        self.assertEqual(self.app(box, 1)["company"],
                         "Example 1 Software Engineering Intern")

        done = self.jobpipe(box, "repair-metadata", "--pr", "1", "--json")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        repaired = json.loads(done.stdout)
        self.assertEqual((repaired["company"], repaired["role"], repaired["source"]),
                         ("Example 1", "Data Engineering Intern", "Company ATS"))
        row = box.rows()[1]
        self.assertEqual((row["company"], row["role"], row["source"]),
                         ("Example 1", "Data Engineering Intern", "Company ATS"))
        history = json.loads(row["metadata_repair_history"])
        self.assertEqual(history[-1]["to"], {
            "company": "Example 1", "role": "Data Engineering Intern",
            "source": "Company ATS"})
        self.assertRegex(history[-1]["at"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        app = self.app(box, 1)
        self.assertEqual((app["company"], app["role"], app["source"]),
                         ("Example 1", "Data Engineering Intern", "Company ATS"))
        code, report = box.diff()
        self.assertEqual(code, 0, report)

        after = box.queue.read_bytes()
        done = box.run("repair-metadata", "--pr", "1", "--json", shadow=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(box.queue.read_bytes(), after)
        self.assertEqual(len(json.loads(box.rows()[1]["metadata_repair_history"])), 1)

    def test_repair_refuses_ambiguous_and_missing_postings(self):
        box = self.configured_box("ambiguous", prs=(1,))
        for args in (["init"], ["enqueue"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        before = box.queue.read_bytes()
        posting = json.loads((box.repo / "data" / "postings.json").read_text())[0]
        self.publish_postings(box, [posting, dict(posting)])
        done = box.run("repair-metadata", "--pr", "1", "--json", shadow=None)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("exactly one current posting", done.stderr)
        self.assertEqual(box.queue.read_bytes(), before)

        self.publish_postings(box, [dict(posting, link=URL + "9")])
        done = box.run("repair-metadata", "--pr", "1", "--json", shadow=None)
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("exactly one current posting", done.stderr)
        self.assertEqual(box.queue.read_bytes(), before)

    def test_repair_refuses_terminal_and_live_items(self):
        box = self.configured_box("refused", prs=(1, 2, 3))
        for args in (["init"], ["enqueue"]):
            done = box.run(*args, shadow=None)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        done = box.run("status", "--pr", "1", "--status", "submitted", "--manual-override",
                       "--notes", "owner applied by hand", "--date", "2027-01-05",
                       "--sent", "resume and answers", "--confirmation-evidence",
                       "Application received page was shown", "--no-tracker", shadow=None)
        self.assertIn(done.returncode, (0, 1), done.stdout + done.stderr)
        done = box.run("drop", "--pr", "2", "--note", "owner dropped", "--json", shadow=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        claimed = box.run("claim", "--pr", "3", *RUNNER, "--json", shadow=None)
        self.assertEqual(claimed.returncode, 0, claimed.stdout + claimed.stderr)
        attempt = json.loads(claimed.stdout)
        done = box.run("status", "--pr", "3", "--status", "blocked",
                       "--notes", "captcha blocked the form from loading",
                       "--evidence-source", "application form page",
                       "--evidence-observation", "captcha blocked the form from loading",
                       "--attempt-id", attempt["attempt_id"], *RUNNER, shadow=None)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        before = box.queue.read_bytes()
        for number, message in ((1, "repair-metadata applies only"),
                                (2, "repair-metadata applies only"),
                                (3, "live attempt")):
            with self.subTest(pr=number):
                done = box.run("repair-metadata", "--pr", str(number), "--json", shadow=None)
                self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
                self.assertIn(message, done.stderr)
                self.assertEqual(box.queue.read_bytes(), before)


class PolicyDiffTests(unittest.TestCase):
    GATES = ('- company_aliases: [Capped, Capped Labs]\n  host: jobs.capped.example\n'
             '  gate_until: "2027-01-10"\n  reason: "two a year"\n')

    def test_policy_is_compared_with_the_gates_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            box = Sandbox(Path(tmp) / "box", [1])
            box.run("init")
            box.gates.write_text(self.GATES)

            def found(*args):
                code, out = box.diff("--json", *args)
                report = json.loads(out)
                self.assertEqual(code, 0 if report["ok"] else 1)
                return [(m["kind"], m["pattern"], m["field"]) for m in report["mismatches"]]

            names = ["company:capped", "company:capped labs", "host:jobs.capped.example"]
            self.assertEqual(found(), [("missing_policy", name, None) for name in names])
            with contextlib.closing(db.connect(box.database)) as conn:
                migrate.import_policy(conn, [{
                    "company_aliases": ["Capped", "Capped Labs"], "host": "jobs.capped.example",
                    "gate_until": "2027-01-10", "reason": "two a year"}])
                conn.execute("INSERT INTO policy (match_pattern, action) "
                             "VALUES ('company:own rule', 'ban')")
            self.assertEqual(found(), [])
            box.gates.write_text(self.GATES.replace("01-10", "02-10"))
            self.assertEqual(found(), [("policy", name, "hold_until") for name in names])
            other = box.root / "other.yaml"
            other.write_text("[]\n")
            self.assertEqual(found("--gates", str(other)),
                             [("extra_policy", name, None) for name in names])
            self.assertIn("policy: company:capped, hold_until", box.diff()[1])
            other.unlink()
            with contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(box.diff("--gates", str(other))[0], 2)
            self.assertIn("gates file not found", err.getvalue())
            box.gates.unlink()
            self.assertRegex(box.diff()[1], r"(?m)^not found   gates$")


if __name__ == "__main__":
    unittest.main()
