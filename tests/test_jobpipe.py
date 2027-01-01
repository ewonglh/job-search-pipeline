"""Offline tests for the jobpipe command, its config file and its checks."""
import argparse
import contextlib
import http.server
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from jobpipe import cli, config as cfg, doctor, miniyaml, paths  # noqa: E402

# Variables the scripts read that config.yaml deliberately does not cover.
UNMAPPED = {
    "JOBSEARCH_LEAK_DENYLIST": "repository check, not a lane",
    "JOBSEARCH_LEAK_DENYLIST_FILE": "repository check, not a lane",
    "JOBSEARCH_NOTIFY_JOB_ID": "OpenClaw receipt adapter, opt-in",
    "JOBSEARCH_OPENCLAW_BIN": "OpenClaw receipt adapter, opt-in",
}


class MiniYamlTests(unittest.TestCase):
    def test_supported_subset(self):
        text = "\n".join([
            "---", "# comment", "plain: some text # trailing", "hash: a#b",
            "url: http://127.0.0.1:9222/x", "single: 'it''s # fine'",
            'double: "tab\\t: \\u00e9"', "whole: 7", "neg: -2", "dec: 1.5",
            "yes_word: yes", "date: 2027-01-01", "zero_led: 007", "on: true",
            "off: false", "none: null", "tilde: ~", "blank:",
            "flow: [a, 'b, c', 3]", "empty: []",
            "nested:", "  inner:", "      deep: 1", "  after: 2",
            "items:", "  - INBOX", '  - "Sent: Items"',
        ])
        self.assertEqual(miniyaml.parse(text), {
            "plain": "some text", "hash": "a#b", "url": "http://127.0.0.1:9222/x",
            "single": "it's # fine", "double": "tab\t: \u00e9", "whole": 7, "neg": -2,
            "dec": 1.5, "yes_word": "yes", "date": "2027-01-01", "zero_led": "007",
            "on": True, "off": False, "none": None, "tilde": None, "blank": None,
            "flow": ["a", "b, c", 3], "empty": [],
            "nested": {"inner": {"deep": 1}, "after": 2},
            "items": ["INBOX", "Sent: Items"],
        })
        self.assertEqual(miniyaml.parse("# nothing\n"), {})
        self.assertEqual(miniyaml.parse("a: 1\r\nb: 2\r\n"), {"a": 1, "b": 2})

    def test_unsupported_syntax_is_rejected_with_its_line(self):
        for bad in ("a:\n\tb: 1", "k: 1\nk: 2", "k: {a: 1}", "k: |", "k: >-",
                    "k: &x 1", "k: *x", "k: !!str 1", "k: a: b", "k: 'open",
                    'k: "a" b', 'k: "\\q"', "k: [a, b", "k: [a,, b]", "k: ['a' b]",
                    "k: [[a]]", "- a", "  k: 1", "k: 1\n  j: 2", "k:\n    a: 1\n  b: 2",
                    "k:\n  - a: 1", "k:\n- a", "k:\n  - a\n  b: 1", "just text",
                    "a: 1\n---\nb: 2", "k:v"):
            with self.subTest(bad=bad), self.assertRaisesRegex(miniyaml.YamlError, r"^line \d+: "):
                miniyaml.parse(bad)


class ConfigTests(unittest.TestCase):
    PATH = "/srv/example/config.yaml"

    def load(self, **extra):
        return cfg.from_dict(dict({"github": {"repo": "example-user/resume"}}, **extra), self.PATH)

    def test_every_key_maps_to_its_variable(self):
        config = self.load(
            repo_dir="clone", data_dir="/data", gates="/p/gates.yaml", companies="own.yaml",
            max_posting_age_days=0, timezone="Europe/London", contact_url="https://example.com/me",
            cdp_url="http://127.0.0.1:9222",
            github={"repo": "example-user/resume", "url": "git@example.com:example-user/resume.git",
                    "doctrine_repo": "example-user/doctrine"},
            discover={"location_regex": r"\blondon\b", "page_sleep": 0.5},
            tailor={"fetch_sleep": 2}, rank={"budget_seconds": 120},
            drain={"browser_verifier": "/opt/verify --strict"},
            email={"address": "someone@example.com", "folders": ["INBOX", "Archive"]})
        expected = {
            "JOBSEARCH_REPO": "/srv/example/clone",
            "JOBSEARCH_TRACKER": "/srv/example/clone/applications.yaml",
            "JOBSEARCH_GATES": "/p/gates.yaml",
            "JOBSEARCH_COMPANIES": "/srv/example/own.yaml",
            "JOBSEARCH_MAX_AGE_DAYS": "0", "JOBSEARCH_TIMEZONE": "Europe/London",
            "JOBSEARCH_CONTACT_URL": "https://example.com/me",
            "NRIC_FILL_CDP_HTTP": "http://127.0.0.1:9222",
            "JOBSEARCH_GH_REPO": "example-user/resume",
            "JOBSEARCH_REPO_URL": "git@example.com:example-user/resume.git",
            "JOBSEARCH_DOCTRINE_REPO": "example-user/doctrine",
            "JOBSEARCH_LOCATION_RE": r"\blondon\b",
            "JOBSEARCH_PAGE_SLEEP": "0.5", "JOBSEARCH_TAILOR_SLEEP": "2",
            "JOBSEARCH_RANK_BUDGET": "120",
            "JOBSEARCH_BROWSER_OWNERSHIP_VERIFIER": "/opt/verify --strict",
            "JOBSEARCH_EMAIL_ADDRESS": "someone@example.com",
            "JOBSEARCH_EMAIL_FOLDERS": "INBOX,Archive",
            "JOBSEARCH_AUTO_MERGE": "false",
        }
        expected.update({k: os.path.join("/data", v) for k, v in cfg.DATA_FILES.items()})
        clean = {k: v for k, v in os.environ.items() if k != "JOBPIPE_SHADOW_DB"}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(config.env(), expected)

    def test_defaults_follow_data_dir_and_optional_keys_set_nothing(self):
        env = self.load(data_dir="/data").env()
        self.assertEqual(env["JOBSEARCH_GATES"], "/data/gates.yaml")
        self.assertEqual(env["JOBSEARCH_COMPANIES"], "/data/companies.yaml")
        self.assertEqual(env["JOBSEARCH_REPO_URL"], "https://github.com/example-user/resume.git")
        self.assertEqual(env["JOBSEARCH_MAX_AGE_DAYS"], "7")
        for name in ("JOBSEARCH_TIMEZONE", "JOBSEARCH_LOCATION_RE", "NRIC_FILL_CDP_HTTP",
                     "JOBSEARCH_RANK_BUDGET"):
            self.assertNotIn(name, env)

    def test_auto_merge_defaults_false_and_accepts_true(self):
        default = self.load(data_dir="/data")
        self.assertIs(default["auto_merge"], False)
        self.assertEqual(default.env()["JOBSEARCH_AUTO_MERGE"], "false")
        enabled = self.load(data_dir="/data", auto_merge=True)
        self.assertIs(enabled["auto_merge"], True)
        self.assertEqual(enabled.env()["JOBSEARCH_AUTO_MERGE"], "true")

    def test_shadow_db_from_config_and_environment_override(self):
        config = self.load(data_dir="/data", shadow_db="mirror/jobpipe.sqlite3")
        clean = {k: v for k, v in os.environ.items() if k != "JOBPIPE_SHADOW_DB"}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(config.env()["JOBPIPE_SHADOW_DB"],
                             "/srv/example/mirror/jobpipe.sqlite3")
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertNotIn("JOBPIPE_SHADOW_DB", self.load(data_dir="/data").env())
        with mock.patch.dict(os.environ, {"JOBPIPE_SHADOW_DB": "  "}):
            self.assertEqual(config.env()["JOBPIPE_SHADOW_DB"],
                             "/srv/example/mirror/jobpipe.sqlite3")
        with mock.patch.dict(os.environ,
                             {"JOBPIPE_SHADOW_DB": " /tmp/override.sqlite3 "}):
            self.assertEqual(config.env()["JOBPIPE_SHADOW_DB"], "/tmp/override.sqlite3")

    def test_database_precedence(self):
        config = self.load(data_dir="/data", shadow_db="mirror/jobpipe.sqlite3")
        args = argparse.Namespace(db=None)
        clean = {k: v for k, v in os.environ.items() if k != "JOBPIPE_SHADOW_DB"}
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(cli._database(args, config),
                             "/srv/example/mirror/jobpipe.sqlite3")
        with mock.patch.dict(os.environ, {"JOBPIPE_SHADOW_DB": "  "}):
            self.assertEqual(cli._database(args, config),
                             "/srv/example/mirror/jobpipe.sqlite3")
        with mock.patch.dict(os.environ,
                             {"JOBPIPE_SHADOW_DB": " /tmp/env.sqlite3 "}):
            self.assertEqual(cli._database(args, config), "/tmp/env.sqlite3")
            self.assertEqual(
                cli._database(argparse.Namespace(db="/tmp/explicit.sqlite3"), config),
                "/tmp/explicit.sqlite3")
        local = self.load(data_dir="/data", shadow_db="mirror/jobpipe.sqlite3",
                          approval="local")
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(cli._database(args, local), "/data/jobpipe.sqlite3")
        with mock.patch.dict(os.environ, {"JOBPIPE_SHADOW_DB": "/tmp/env.sqlite3"}):
            self.assertEqual(cli._database(args, local), "/tmp/env.sqlite3")

    def test_mapping_covers_every_variable_the_scripts_read(self):
        read = set()
        for path in (ROOT / "scripts").glob("*.py"):
            if not path.name.startswith("test_"):
                read.update(re.findall(r"JOBSEARCH_[A-Z_]*[A-Z]", path.read_text("utf-8")))
        mapped = {s.env for s in cfg.SETTINGS if s.env} | set(cfg.DATA_FILES)
        mapped = {n for n in mapped if n.startswith("JOBSEARCH_")} | {"JOBSEARCH_TRACKER"}
        self.assertEqual(read - set(UNMAPPED), mapped)

    def test_bad_values_name_the_key(self):
        cases = {
            "profile": "other.yaml", "resume_master": "cv.tex", "repo_dir": 5, "data_dir": "",
            "max_posting_age_days": -1, "timezone": True, "cdp_url": "ws://localhost:1",
            "contact_url": "https://user:secret@example.com/", "auto_merge": "yes",
        }
        for key, value in cases.items():
            with self.subTest(key=key), self.assertRaisesRegex(cfg.ConfigError, "^%s: " % key):
                self.load(**{key: value})
        for section, key, value in (
                ("github", "repo", "no-slash"), ("discover", "location_regex", "("),
                ("discover", "page_sleep", True), ("rank", "budget_seconds", True),
                ("rank", "budget_seconds", -1),
                ("email", "folders", "INBOX"), ("email", "folders", [])):
            with self.subTest(key=key), self.assertRaisesRegex(
                    cfg.ConfigError, r"^%s\.%s: " % (section, key)):
                self.load(**{section: {key: value}})
        with self.assertRaisesRegex(cfg.ConfigError, "github.url: .*token"):
            self.load(github={"repo": "a/b", "url": "https://token@example.com/a/b.git"})

    def test_unknown_and_missing_keys_are_errors(self):
        with self.assertRaisesRegex(cfg.ConfigError, "unknown key: max_age"):
            self.load(max_age=3)
        with self.assertRaisesRegex(cfg.ConfigError, "unknown key: github.rpeo"):
            self.load(github={"repo": "a/b", "rpeo": "a/b"})
        with self.assertRaisesRegex(cfg.ConfigError, "github: must be a section"):
            self.load(github="a/b")
        with self.assertRaisesRegex(cfg.ConfigError, "github.repo: required"):
            cfg.from_dict({}, self.PATH)

    def test_example_documents_every_key(self):
        text = (ROOT / "examples" / "config.yaml").read_text("utf-8")
        cfg.from_dict(miniyaml.parse(text), self.PATH)
        # Turning on every commented setting must also give a valid file.
        full = re.sub(r"(?m)^( *)# ( *[a-z_]+:(?: .*)?)$", r"\1\2", text)
        tree = miniyaml.parse(full)
        cfg.from_dict(tree, self.PATH)
        self.assertEqual(set(cfg._flatten(tree)), {s.key for s in cfg.SETTINGS})


class Sandbox(unittest.TestCase):
    """A temporary home, a stubbed gh and a synthetic resume repo."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="jobpipe-")
        self.addCleanup(temp.cleanup)
        self.root = Path(os.path.realpath(temp.name))
        self.home, self.bin = self.root / "home", self.root / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        self.stub("gh", "exit 0")
        self.stub("git", "exit 0")
        self.repo, self.data = self.root / "resume", self.root / "state"
        self.config = self.root / "config.yaml"
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("JOBSEARCH_", "JOBPIPE_", "NRIC_", "ORCA_"))}
        env.update(HOME=str(self.home), PATH=str(self.bin))
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n%s\n" % body)
        path.chmod(0o755)

    def ready(self, extra=""):
        shutil.copytree(ROOT / "demo" / "repo", self.repo)
        (self.repo / "master").mkdir()
        (self.repo / "master" / "resume.tex").write_text("synthetic\n")
        (self.repo / ".git").mkdir()
        self.config.write_text("github:\n  repo: example-user/resume\nrepo_dir: resume\n"
                               "data_dir: state\n" + extra)
        self.assertEqual(self.main("init")[0], 0)

    def main(self, command, *args):
        """Run the real CLI in a subprocess; return (code, stdout, stderr)."""
        argv = [sys.executable, "-m", "jobpipe", command, "--config", str(self.config), *args]
        proc = subprocess.run(argv, cwd=str(self.root), capture_output=True, text=True, timeout=60,
                              env=dict(os.environ, PYTHONPATH=str(ROOT)))
        return proc.returncode, proc.stdout, proc.stderr


class InitTests(Sandbox):
    def test_fresh_init_then_rerun_keeps_everything(self):
        code, out, err = self.main("init", "--data-dir", str(self.data))
        self.assertEqual(code, 0, err)
        self.assertEqual(cfg.load(str(self.config))["data_dir"], str(self.data))
        self.assertIn("jobpipe doctor", out)
        for name in cfg.STATE_DIRS:
            self.assertTrue((self.data / name).is_dir(), name)
        self.assertEqual((self.data / "projection").stat().st_mode & 0o077, 0)
        files = [self.config] + [self.data / n for n in (
            "queue.yaml", "skipped.yaml", "deadlines.yaml", "gates.yaml", "companies.yaml")]
        for path in files:
            path.write_text(path.read_text() + "# mine\n")
        before = [p.read_bytes() for p in files]
        code, out, err = self.main("init", "--data-dir", str(self.data))
        self.assertEqual(code, 0, err)
        self.assertNotIn("created", out)
        self.assertEqual([p.read_bytes() for p in files], before)

    def test_conflicting_data_dir_changes_nothing(self):
        self.main("init", "--data-dir", str(self.data))
        before = self.config.read_bytes()
        code, _, err = self.main("init", "--data-dir", str(self.root / "other"))
        self.assertEqual(code, 1)
        self.assertIn("already sets data_dir", err)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertFalse((self.root / "other").exists())

    def test_awkward_data_dir_survives_quoting(self):
        path = self.root / "it's: a # \\1 dir"
        self.assertEqual(self.main("init", "--data-dir", str(path))[0], 0)
        self.assertEqual(cfg.load(str(self.config))["data_dir"], str(path))

    def test_broken_config_is_left_alone(self):
        self.config.write_text("github: [\n")
        code, _, err = self.main("init")
        self.assertEqual(code, 2)
        self.assertIn("line 1", err)
        self.assertEqual(self.config.read_text(), "github: [\n")


class DoctorTests(Sandbox):
    def doctor(self):
        out = io.StringIO()
        return doctor.run(str(self.config), out), out.getvalue()

    def test_complete_setup_passes(self):
        self.ready()
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertIn("ready: 0 failed, 0 warning(s)", out)

    def test_unfinished_setup_fails(self):
        self.main("init", "--data-dir", str(self.data))
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("still the placeholder", out)
        self.assertIn("gh repo clone", out)

    def test_missing_config_fails(self):
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("jobpipe init", out)

    def test_each_required_problem_fails(self):
        self.ready()
        master = self.repo / "master" / "resume.tex"
        cases = {
            self.repo / "data" / "postings.json": "{}",
            self.repo / "data" / "profile.yaml": "# empty\n",
            self.repo / "applications.yaml": "not a list\n",
            self.data / "queue.yaml": "- broken\n",
            self.data / "companies.yaml": "- name: Example\n",
            master: None,
            self.data / "gates.yaml": None,
        }
        for path, text in cases.items():
            with self.subTest(path=path.name):
                saved = path.read_text()
                if text is None:
                    path.unlink()
                else:
                    path.write_text(text)
                code, out = self.doctor()
                self.assertEqual(code, 1, out)
                self.assertRegex(out, r"(?m)^FAIL .*%s" % re.escape(path.name))
                self.assertIn("not ready: 1 failed", out)
                path.write_text(saved)
        self.assertEqual(self.doctor()[0], 0)

    def test_gates_are_checked_as_the_lanes_read_them(self):
        self.ready()
        gates = self.data / "gates.yaml"
        good = ("- company_aliases: [Example Corp, Example Labs]\n  host: jobs.example.com\n"
                '  gate_until: "2027-01-01"\n  reason: >-\n    Two per window: wait.\n')
        gates.write_text(good)
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        for bad in (good.replace("2027-01-01", "next year"),
                    "- company_aliases:\n    - Example Corp\n", "- reason: no target\n"):
            with self.subTest(bad=bad):
                gates.write_text(bad)
                code, out = self.doctor()
                self.assertEqual(code, 1)
                self.assertRegex(out, r"(?m)^FAIL  gates ")

    def test_tools_and_sign_in(self):
        self.ready()
        self.stub("gh", "echo private-account; exit 1")
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("gh auth login", out)
        self.assertNotIn("private-account", out)
        (self.bin / "gh").unlink()
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"FAIL  gh +not on PATH")

    def test_old_python_fails(self):
        self.assertEqual(doctor.check_python((3, 8, 18))[0], doctor.FAIL)
        self.assertEqual(doctor.check_python((3, 9, 0))[0], doctor.PASS)

    def test_collect_returns_structured_checks_and_keeps_cli_text(self):
        self.ready()
        raw = doctor._collect_raw(str(self.config))
        items = doctor.collect(str(self.config))
        self.assertEqual(len(items), len(raw))
        self.assertEqual(len({item["id"] for item in items}), len(items))
        for item, (status, _name, detail) in zip(items, raw):
            self.assertEqual(
                set(item),
                {"id", "title", "status", "summary", "hint", "technical",
                 "group"})
            self.assertEqual(item["technical"], str(detail or ""))
            self.assertEqual(
                item["status"],
                {"pass": "pass", "warn": "warn", "fail": "fail"}[status.lower()])
            self.assertTrue(item["id"])
            self.assertTrue(item["title"])
            self.assertTrue(item["summary"])
            self.assertTrue(item["group"])
        code, out = self.doctor()
        lines = out.splitlines()
        self.assertEqual(
            lines[:len(raw)],
            ["%-4s  %-12s %s" % row for row in raw])
        self.assertEqual(
            lines[-1],
            "ready: 0 failed, 0 warning(s), %d passed" % len(raw))
        self.assertEqual(code, 0)

    def test_collect_labels_missing_tracker_and_resume_repo_distinctly(self):
        self.ready()
        tracker = self.repo / "applications.yaml"
        self.assertTrue(tracker.is_file())
        tracker.unlink()
        items = doctor.collect(str(self.config))
        tracker_items = [
            item for item in items
            if "applications.yaml" in item["technical"]]
        self.assertEqual(len(tracker_items), 1)
        self.assertEqual(tracker_items[0]["id"], "tracker")
        self.assertEqual(tracker_items[0]["title"], "Application tracker")
        self.assertIn("application tracker file", tracker_items[0]["summary"])
        self.assertNotIn("master resume", tracker_items[0]["title"].lower())
        self.assertNotIn("master resume", tracker_items[0]["summary"].lower())

        shutil.rmtree(self.repo)
        items = doctor.collect(str(self.config))
        repo_items = [
            item for item in items
            if "is missing; run: gh repo clone" in item["technical"]]
        self.assertTrue(repo_items, items)
        self.assertEqual(repo_items[0]["id"], "resume_repo")
        self.assertEqual(repo_items[0]["title"], "Resume repository")
        self.assertNotIn("master resume", repo_items[0]["title"].lower())
        self.assertNotIn("master resume", repo_items[0]["summary"].lower())

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory permissions")
    def test_unwritable_data_dir_fails(self):
        self.ready()
        self.data.chmod(0o500)
        self.addCleanup(self.data.chmod, 0o700)
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertIn("is not writable", out)

    def test_data_dir_inside_resume_repo_fails(self):
        self.ready()
        self.config.write_text(self.config.read_text().replace(
            "data_dir: state", "data_dir: resume/state"))
        self.main("init")
        code, out = self.doctor()
        self.assertEqual(code, 1)
        self.assertRegex(out, r"FAIL  snapshots .*outside Git checkouts")

    def test_replaced_environment_is_a_warning(self):
        self.ready()
        with mock.patch.dict(os.environ, JOBSEARCH_QUEUE="/elsewhere/queue.yaml"):
            code, out = self.doctor()
        self.assertEqual(code, 0)
        self.assertRegex(out, r"warn  environment .*JOBSEARCH_QUEUE")

    def test_cdp_endpoint_is_optional(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200 if self.path == "/json/version" else 404)
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.ready("cdp_url: http://127.0.0.1:%d\n" % server.server_port)
        code, out = self.doctor()
        self.assertEqual(code, 0)
        self.assertIn("CDP endpoint answers", out)
        server.shutdown()
        server.server_close()
        code, out = self.doctor()
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"warn  browser ")


class LaneTests(Sandbox):
    def dispatch(self, *argv):
        with mock.patch.object(cli.os, "execve") as execve:
            cli.main(list(argv))
        program, command, env = execve.call_args[0]
        self.assertEqual(program, sys.executable)
        self.assertEqual(os.path.dirname(command[1]), paths.scripts_dir())
        return [os.path.basename(command[1])] + command[2:], env

    def test_each_lane_runs_its_script_with_the_mapped_environment(self):
        self.ready()
        config = ["--config", str(self.config)]
        cases = {
            "discover": ["discover.py", "--x"], "rank": ["rank.py", "--x"],
            "tailor": ["tailor.py", "--x"], "review": ["tailor_preflight.py", "--x"],
            "automerge": ["automerge.py", "--x"], "enqueue": ["queue.py", "enqueue", "--x"],
            "drain": ["queue.py", "--x"], "serve": ["dashboard_server.py", "--x"],
        }
        self.assertEqual(set(cases), set(cli.LANES))
        with mock.patch.dict(os.environ, JOBSEARCH_QUEUE="/stale", KEEP_ME="1"):
            for lane, expected in cases.items():
                with self.subTest(lane=lane):
                    command, env = self.dispatch(lane, *config, "--", "--x")
                    self.assertEqual(command, expected)
                    self.assertEqual(env["JOBSEARCH_QUEUE"], str(self.data / "queue.yaml"))
                    self.assertEqual(env["KEEP_ME"], "1")
        self.assertEqual(self.dispatch("drain", *config)[0], ["queue.py", "next"])
        self.assertEqual(self.dispatch("enqueue", *config)[0], ["queue.py", "enqueue"])
        # Only the first -- belongs to jobpipe.
        self.assertEqual(self.dispatch("rank", *config, "--", "a", "--", "b")[0],
                         ["rank.py", "a", "--", "b"])

    def test_automerge_apply_contract(self):
        self.ready()
        config = ["--config", str(self.config)]
        command, env = self.dispatch("automerge", *config)
        self.assertEqual(command, ["automerge.py"])
        self.assertEqual(env["JOBSEARCH_AUTO_MERGE"], "false")
        err = io.StringIO()
        with contextlib.redirect_stderr(err), \
                mock.patch.object(cli.os, "execve") as execve:
            code = cli.main(["automerge", *config, "--", "--apply"])
        self.assertEqual(code, 2)
        execve.assert_not_called()
        self.assertIn("auto_merge: true", err.getvalue())
        self.config.write_text(self.config.read_text() + "auto_merge: true\n")
        command, env = self.dispatch("automerge", *config, "--", "--apply")
        self.assertEqual(command, ["automerge.py", "--apply"])
        self.assertEqual(env["JOBSEARCH_AUTO_MERGE"], "true")

    def test_shadow_db_setting_reaches_lane_environment(self):
        self.ready("shadow_db: mirror/jobpipe.sqlite3\n")
        clean = {k: v for k, v in os.environ.items() if k != "JOBPIPE_SHADOW_DB"}
        with mock.patch.dict(os.environ, clean, clear=True):
            _, env = self.dispatch("enqueue", "--config", str(self.config))
        self.assertEqual(env["JOBPIPE_SHADOW_DB"],
                         str(self.root / "mirror" / "jobpipe.sqlite3"))
        with mock.patch.dict(os.environ, {"JOBPIPE_SHADOW_DB": "/override.sqlite3"}):
            _, env = self.dispatch("drain", "--config", str(self.config))
        self.assertEqual(env["JOBPIPE_SHADOW_DB"], "/override.sqlite3")

    def test_config_from_environment(self):
        self.ready()
        with mock.patch.dict(os.environ, JOBPIPE_CONFIG=str(self.config)):
            _, env = self.dispatch("rank")
        self.assertEqual(env["JOBSEARCH_GH_REPO"], "example-user/resume")

    def test_misplaced_arguments_are_rejected(self):
        for argv, message in ((["rank", "--top", "5"], "after '--'"),
                              (["status", "--", "x"], "takes no script arguments")):
            err = io.StringIO()
            with self.subTest(argv=argv), contextlib.redirect_stderr(err), \
                    self.assertRaises(SystemExit) as caught:
                cli.main(argv)
            self.assertEqual(caught.exception.code, 2)
            self.assertIn(message, err.getvalue())

    def test_missing_config_never_starts_a_script(self):
        with mock.patch.object(cli.os, "execve") as execve, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["rank", "--config", str(self.config)]), 2)
        execve.assert_not_called()

    def test_real_scripts_read_configured_state(self):
        self.ready()
        code, out, err = self.main("tailor", "--", "--list", "--json", "--force")
        self.assertEqual(code, 0, err)
        self.assertIsInstance(json.loads(out), list)
        shutil.copy(ROOT / "demo" / "queue.yaml", self.data / "queue.yaml")
        code, out, _ = self.main("drain", "--", "list", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out))
        # The script's own exit code comes back unchanged.
        (self.data / "queue.yaml").unlink()
        self.assertNotEqual(self.main("drain", "--", "list")[0], 0)

    def test_rank_paths_follow_data_dir(self):
        self.ready()
        code = "import rank; print(rank.DEFAULT_CACHE); print(rank.DEFAULT_RANKINGS)"
        proc = subprocess.run([sys.executable, "-c", code], cwd=paths.scripts_dir(),
                              capture_output=True, text=True,
                              env=dict(os.environ, **cfg.load(str(self.config)).env()))
        self.assertEqual(proc.stdout.split(), [
            str(self.data / "rank_cache.json"), str(self.data / "rankings.json")], proc.stderr)


class StatusTests(Sandbox):
    def test_counts(self):
        self.ready()
        shutil.copy(ROOT / "demo" / "queue.yaml", self.data / "queue.yaml")
        shutil.copy(ROOT / "demo" / "skipped.yaml", self.data / "skipped.yaml")
        (self.data / "work" / "a.json").write_text("{}")
        code, out, err = self.main("status")
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"queue +\d+ .*queued=1")
        self.assertRegex(out, r"work +1\n")
        self.assertRegex(out, r"skipped +1\n")
        self.assertRegex(out, r"postings +\d+\n")

    def test_missing_queue_is_reported(self):
        self.ready()
        (self.data / "queue.yaml").unlink()
        code, out, err = self.main("status")
        self.assertEqual(code, 1)
        self.assertRegex(out, r"queue +unavailable")
        self.assertIn("init", err)


if __name__ == "__main__":
    unittest.main()
