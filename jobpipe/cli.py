"""The ``jobpipe`` command: one config.yaml in front of the existing scripts."""
import argparse
import collections
import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys

from jobpipe import (__version__, config as cfg, control, db, demo, doctor, markets, migrate,
                     miniyaml, paths, shadow, states)
from jobpipe.adapters import AdapterError, agent, notify, vcs
from jobpipe.adapters.agent import protocol
from jobpipe.adapters.vcs.protocol import tracker_json, tracker_yaml, write_atomic

# lane -> (script, arguments always passed, arguments used when none are given, help)
LANES = collections.OrderedDict((
    ("discover", ("discover.py", [], [], "fetch new postings into the resume repo")),
    ("rank", ("rank.py", [], [], "score postings and print a shortlist")),
    ("tailor", ("tailor.py", [], [], "write work items for tailoring")),
    ("review", ("tailor_preflight.py", [], [], "check a tailored resume before PR review")),
    ("automerge", ("automerge.py", [], [],
                   "report PRs ready for you to merge; '-- --apply' merges them when "
                   "auto_merge: true")),
    ("enqueue", ("queue.py", ["enqueue"], [], "queue merged application PRs")),
    ("drain", ("queue.py", [], ["next"], "queue commands for a drain runner (default: next)")),
    ("serve", ("dashboard_server.py", [], [], "serve the local dashboard")),
))
# Lanes that 'jobpipe run' may dispatch. 'shadow-diff' is a jobpipe command
# rather than a script lane and is handled separately.
RUN_LANES = ("discover", "rank", "tailor", "automerge", "enqueue", "shadow-diff")
JSON_ERROR_COMMANDS = frozenset(("retry", "retire", "reconcile", "hold", "unhold", "run"))
# Lanes built on pull requests, and what replaces them with 'approval: local'.
GITHUB_LANES = {
    "tailor": "jobpipe agent tailor ID", "review": "jobpipe agent review ID",
    "automerge": "jobpipe approve ID", "enqueue": "jobpipe approve ID",
    "drain": "jobpipe claim",
}


def _write_new(path, text):
    """Create ``path``; return False when anything already exists there."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    try:
        with open(path, "x", encoding="utf-8") as fh:
            fh.write(text)
    except FileExistsError:
        return False
    return True


def cmd_init(args):
    path = cfg.config_path(args.config)
    wanted = os.path.abspath(os.path.expanduser(args.data_dir)) if args.data_dir else None
    if not os.path.lexists(path):
        with open(paths.example_config(), encoding="utf-8") as fh:
            text = fh.read()
        if wanted:
            line = "data_dir: " + json.dumps(wanted, ensure_ascii=False)
            text = re.sub(r"(?m)^data_dir:.*$", lambda _: line, text, count=1)
        for key in ("market", "approval"):
            if getattr(args, key):
                line = "%s: %s" % (key, json.dumps(getattr(args, key), ensure_ascii=False))
                text = re.sub(r"(?m)^%s:.*$" % key, lambda _: line, text, count=1)
        cfg.from_dict(miniyaml.parse(text), path)  # do not leave a broken file behind
        _write_new(path, text)
        print("created  %s" % path)
    else:
        print("kept     %s" % path)
    config = cfg.load(path)
    if wanted and config["data_dir"] != wanted:
        print("jobpipe: %s already sets data_dir to %s; edit it there to change it"
              % (path, config["data_dir"]), file=sys.stderr)
        return 1
    for key in ("market", "approval"):
        if getattr(args, key) and config[key] != getattr(args, key):
            print("jobpipe: %s already sets %s to %s; edit it there to change it"
                  % (path, key, config[key]), file=sys.stderr)
            return 1

    data_dir = config["data_dir"]
    os.makedirs(data_dir, mode=0o700, exist_ok=True)
    for name in cfg.STATE_DIRS:
        os.makedirs(os.path.join(data_dir, name), mode=0o700, exist_ok=True)
    env = config.env()
    files = [(env["JOBSEARCH_SKIPPED"], "[]\n"), (env["JOBSEARCH_DEADLINES"], "[]\n")]
    for name in ("gates", "companies"):
        with open(os.path.join(paths.scripts_dir(), name + ".yaml"), encoding="utf-8") as fh:
            files.append((config[name], fh.read()))
    for target, text in files:
        print("%-8s %s" % ("created" if _write_new(target, text) else "kept", target))
    # queue.py owns its file format and never overwrites an existing store.
    code = subprocess.run(_command("queue.py", ["init"]), env=_environ(config)).returncode
    if code:
        return code
    if config.local:
        db.connect(vcs.get(config).database).close()
        if not os.path.isdir(config["repo_dir"]):
            print("\nNext: put your resume and profile at\n%s\n%s\nthen run 'jobpipe doctor'."
                  % tuple(os.path.join(config["repo_dir"], config[key])
                          for key in ("resume_master", "profile")))
    elif not os.path.isdir(config["repo_dir"]):
        print("\nNext: set github.repo in %s, clone that repo to\n%s, then run "
              "'jobpipe doctor'." % (path, config["repo_dir"]))
    return 0


def cmd_doctor(args):
    return doctor.run(args.config)


def _count_entries(path):
    """Count top-level list entries without judging the rest of the file."""
    try:
        with open(path, encoding="utf-8") as fh:
            return sum(line.startswith("- ") for line in fh)
    except OSError:
        return None


def _count_json(path, key=None):
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    data = data.get(key) if key and isinstance(data, dict) else data
    return len(data) if isinstance(data, (dict, list)) else None


def cmd_status(args):
    config = cfg.load(args.config)
    env = config.env()
    print("data_dir  %s" % config["data_dir"])
    if config.local:
        with contextlib.closing(db.connect_readonly(vcs.get(config).database)) as conn:
            counts = collections.OrderedDict(conn.execute(
                "SELECT state, COUNT(*) FROM applications GROUP BY state ORDER BY state"))
            events = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        print("%-9s %d%s" % ("apps", sum(counts.values()),
                             "".join("  %s=%d" % pair for pair in counts.items())))
        print("%-9s %d" % ("events", events))
        print("%-9s %s" % ("tracker", _count_entries(env["JOBSEARCH_TRACKER"]) or 0))
        return 0
    proc = subprocess.run(_command("queue.py", ["list", "--json"]), env=_environ(config),
                          capture_output=True, text=True)
    if proc.returncode:
        print("queue     unavailable")
        sys.stderr.write(proc.stderr)
    else:
        rows = json.loads(proc.stdout)
        counts = collections.Counter(row.get("status", "queued") for row in rows)
        print("queue     %d%s" % (len(rows), "".join(
            "  %s=%d" % pair for pair in sorted(counts.items()))))
    work = env["JOBSEARCH_WORK"]
    items = (sum(name.endswith(".json") for name in os.listdir(work))
             if os.path.isdir(work) else None)
    for label, count in (
            ("work", items),
            ("skipped", _count_entries(env["JOBSEARCH_SKIPPED"])),
            ("tracker", _count_entries(env["JOBSEARCH_TRACKER"])),
            ("postings", _count_json(os.path.join(config["repo_dir"], "data", "postings.json")))):
        print("%-9s %s" % (label, "unavailable" if count is None else count))
    return 1 if proc.returncode else 0


def _legacy_paths(config):
    env = config.env()
    return {"queue_path": env["JOBSEARCH_QUEUE"], "skipped_path": env["JOBSEARCH_SKIPPED"],
            "review_state_path": env["JOBSEARCH_REVIEW_STATE"],
            "applications_path": env["JOBSEARCH_TRACKER"]}


def _database(args, config):
    if args.db:
        return os.path.abspath(os.path.expanduser(args.db))
    override = os.environ.get("JOBPIPE_SHADOW_DB", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    if config["shadow_db"] and not config.local:
        return config["shadow_db"]
    return os.path.join(config["data_dir"], cfg.DATABASE)


def _gates(args, config):
    if not args.gates:
        return config["gates"]
    path = os.path.abspath(os.path.expanduser(args.gates))
    if not os.path.isfile(path):
        raise migrate.LegacyError("%s: gates file not found" % path)
    return path


def _pairs(counts):
    return "  ".join("%s=%d" % pair for pair in counts.items()) or "none"


def _diff_line(item):
    if item["pattern"]:
        return "  %s: %s%s" % (item["kind"], item["pattern"],
                               ", " + item["field"] if item["field"] else "")
    return "  %s: application %s, PR %s%s" % (
        item["kind"], item["application_id"] or "none", item["pr_number"] or "none",
        ", " + item["field"] if item["field"] else "")


def cmd_import_legacy(args):
    config = cfg.load(args.config)
    path = _database(args, config)
    gates = _gates(args, config)
    # A dry run works on a copy in memory, so it cannot create or migrate the file.
    with contextlib.closing(db.memory_copy(path) if args.dry_run else db.connect(path)) as conn:
        result = migrate.import_legacy(conn, work_dir=config.env()["JOBSEARCH_WORK"],
                                       gates_path=gates, dry_run=args.dry_run,
                                       **_legacy_paths(config))
    print("database      %s%s" % (path, " (dry run, not written)" if args.dry_run else ""))
    for name in ("sources", "applications", "states", "reviews"):
        print("%-13s %s" % (name, _pairs(result[name])))
    if result["policy"] is not None:
        print("%-13s %s" % ("policy", _pairs(result["policy"])))
    print("unlinked      %d reviews match no application" % result["unlinked_reviews"])
    if result["missing_sources"]:
        print("not found     %s" % ", ".join(result["missing_sources"]))
    for name in ("duplicates", "disagreements", "skip_list_conflicts"):
        print("%s: %d" % (name.replace("_", " "), len(result[name])))
        for item in result[name]:
            print("  kept %s; not used %s" % (_row(item["kept"]),
                                              ", ".join(map(_row, item["dropped"]))))
    if result["unknown_statuses"]:
        print("unknown statuses: %s" % ", ".join(map(_row, result["unknown_statuses"])))
    return 0


def _row(item):
    return "%s row %d (PR %s, %s)" % (item["source"], item["row"],
                                      item["pr_number"] or "none", item["state"])


def cmd_requeue_due(args):
    path = _database(args, cfg.load(args.config))
    if not os.path.isfile(path):
        raise db.DatabaseError("%s: no database; run 'jobpipe import-legacy' first" % path)
    # As for the import, a dry run works on a copy in memory.
    with contextlib.closing(db.memory_copy(path) if args.dry_run else db.connect(path)) as conn:
        result = states.requeue_due_blocked(conn)
    print("database  %s%s" % (path, " (dry run, not written)" if args.dry_run else ""))
    for name in ("requeued", "refused"):
        print("%-9s %d" % (name, len(result[name])))
        for item in result[name]:
            print("  application %d (PR %s), due %s%s" % (
                item["id"], item["pr_number"] or "none", item["retry_after"],
                ": " + item["error"] if name == "refused" else ""))
    return 0


def cmd_shadow_diff(args):
    config = cfg.load(args.config)
    gates = _gates(args, config)
    with contextlib.closing(db.connect_readonly(_database(args, config))) as conn:
        result = shadow.shadow_diff(conn, gates_path=gates, scope=args.scope,
                                     **_legacy_paths(config))
    if args.json:
        json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
        print()
    else:
        print("checked     %s" % _pairs(result["checked"]))
        print("matched     %d applications; %d are not in the flat files"
              % (result["matched_applications"], result["outside_flat_files"]))
        if result["missing_sources"]:
            print("not found   %s" % ", ".join(result["missing_sources"]))
        print("mismatches  %s" % _pairs(result["counts"]))
        for item in result["mismatches"]:
            print(_diff_line(item))
        if "informational_counts" in result:
            print("informational %s" % _pairs(result["informational_counts"]))
            for item in result["informational_mismatches"]:
                print(_diff_line(item))
    return 0 if result["ok"] else 1


@contextlib.contextmanager
def _local(args):
    """Yield (config, approval adapter, connection) for a command of the local mode."""
    config = cfg.load(args.config)
    if not config.local:
        raise AdapterError("'jobpipe %s' needs 'approval: local' in config.yaml; with GitHub "
                           "approval the flat files and pull requests decide" % args.command)
    approval = vcs.get(config)
    if not os.path.isfile(approval.database):
        raise AdapterError("%s: no database; run: jobpipe init" % approval.database)
    with contextlib.closing(db.connect(approval.database)) as conn:
        yield config, approval, conn


def _title(app):
    return "application %d (%s, %s)" % (app["id"], app["company"], app["role"])


def _notify(config, title, body=""):
    """The change is already saved, so a failed message is only a warning."""
    try:
        notify.get(config).send(title, body)
    except AdapterError as exc:
        print("jobpipe: warning: notification not sent: %s" % exc, file=sys.stderr)


def cmd_drop(args):
    config = cfg.load(args.config)
    if config.local:
        raise AdapterError("'jobpipe drop' works on the pull-request queue; with "
                           "'approval: local' the SQLite record decides")
    script_args = ["drop", "--pr=%d" % args.pr, "--note=%s" % args.note]
    if args.json:
        script_args.append("--json")
    return subprocess.run(_command("queue.py", script_args), env=_environ(config)).returncode


def cmd_repair_metadata(args):
    config = cfg.load(args.config)
    if config.local:
        raise AdapterError("'jobpipe repair-metadata' works on the pull-request queue; with "
                           "'approval: local' the SQLite record decides")
    script_args = ["repair-metadata", "--pr=%d" % args.pr]
    if args.dry_run:
        script_args.append("--dry-run")
    if args.json:
        script_args.append("--json")
    return subprocess.run(_command("queue.py", script_args), env=_environ(config)).returncode


def _print_json(payload):
    json.dump(payload, sys.stdout, ensure_ascii=False, indent=2)
    print()


def cmd_retry(args):
    item = control.retry(cfg.load(args.config), args.pr, args.note)
    if args.json:
        _print_json({"ok": True, "action": "retry", "pr": args.pr, "item": item})
    else:
        print("queued: PR #%s %s" % (args.pr, item.get("company", "")))
    return 0


def cmd_retire(args):
    item = control.retire(cfg.load(args.config), args.pr, args.reason, args.note)
    if args.json:
        _print_json({"ok": True, "action": "retire", "pr": args.pr,
                     "reason": args.reason, "item": item})
    else:
        print("retired: PR #%s %s" % (args.pr, item.get("company", "")))
    return 0


def cmd_reconcile(args):
    item, warnings = control.reconcile(cfg.load(args.config), args.pr, args.outcome, args.note)
    for warning in warnings:
        print("jobpipe: warning: %s" % warning, file=sys.stderr)
    if args.json:
        _print_json({"ok": True, "action": "reconcile", "pr": args.pr,
                     "outcome": args.outcome, "status": item.get("status"),
                     "item": item, "warnings": warnings})
    else:
        print("%s: PR #%s %s" % (item.get("status"), args.pr, item.get("company", "")))
    return 0


def _print_policy(policy):
    for item in policy:
        print("policy: %s (%s)" % (
            item["database"],
            " ".join("%s=%d" % pair for pair in item["counts"].items())))


def _print_warnings(warnings):
    for warning in warnings:
        print("jobpipe: warning: %s" % warning, file=sys.stderr)


def cmd_hold(args):
    result = control.hold(cfg.load(args.config), args.company, until=args.until,
                          reason=args.reason)
    _print_warnings(result["warnings"])
    if args.json:
        _print_json({"ok": True, "action": "hold", "company": result["company"],
                     "until": result["until"], "updated": result["updated"],
                     "entry": result["entry"], "policy": result["policy"],
                     "warnings": result["warnings"]})
    else:
        print("%s: %s%s" % ("updated" if result["updated"] else "held", result["company"],
                            " until " + result["until"] if result["until"] else " (permanent)"))
        _print_policy(result["policy"])
    return 0


def cmd_unhold(args):
    result = control.unhold(cfg.load(args.config), args.company)
    _print_warnings(result["warnings"])
    if args.json:
        _print_json({"ok": True, "action": "unhold", "company": result["company"],
                     "removed": result["removed"], "policy": result["policy"],
                     "warnings": result["warnings"]})
    else:
        print("unheld: %s (%d entr%s removed)" % (
            result["company"], result["removed"], "y" if result["removed"] == 1 else "ies"))
        _print_policy(result["policy"])
    return 0


def cmd_run(args):
    if args.lane not in RUN_LANES:
        raise control.ControlError(
            "unknown_lane",
            "unknown lane '%s'; allowed lanes: %s" % (args.lane, ", ".join(RUN_LANES)))
    config = cfg.load(args.config)
    if args.apply and args.lane != "automerge":
        raise control.ControlError(
            "invalid_argument", "--apply only applies to --lane automerge")
    if args.lane == "shadow-diff":
        command = [sys.executable, "-m", "jobpipe", "shadow-diff", "--config", config.path]
        env = dict(os.environ, **config.env())
    else:
        script_args = ["--apply"] if args.apply else []
        _lane_guard(config, args.lane, script_args, prefix="jobpipe run --lane",
                    apply_usage="jobpipe run --lane automerge --apply")
        script, fixed, default, _ = LANES[args.lane]
        command = _command(script, fixed + (script_args or default))
        env = _environ(config)
    if not args.json:
        sys.stdout.flush()
        os.execve(command[0], command, env)
        return 0
    proc = subprocess.run(command, env=env, capture_output=True, text=True)
    _print_json({"ok": proc.returncode == 0, "action": "run", "lane": args.lane,
                 "apply": bool(args.apply), "returncode": proc.returncode,
                 "stdout": proc.stdout, "stderr": proc.stderr})
    return proc.returncode


def cmd_seed(args):
    try:
        if args.file == "-":
            postings = json.load(sys.stdin)
        else:
            with open(args.file, encoding="utf-8") as fh:
                postings = json.load(fh)
    except ValueError as exc:
        raise AdapterError("%s: not valid JSON: %s" % (args.file, exc)) from None
    with _local(args) as (_, approval, conn):
        result = approval.seed(conn, postings)
        for app_id in result["added"]:
            app = conn.execute("SELECT * FROM applications WHERE id = ?", (app_id,)).fetchone()
            print("%s\n  packet %s" % (_title(app), approval.packet(app)))
    print("added %d, already known %d, outside the market %d, hostile text %d" % (
        len(result["added"]), result["known"], result["location"], result["hostile"]))
    return 0


def cmd_approve(args):
    config = cfg.load(args.config)
    if not config.local:
        path = _database(argparse.Namespace(db=None), config)
        with contextlib.closing(db.connect_readonly(path)) as conn:
            vcs.get(config).approve(conn, args.id)  # always raises: the merge is the approval
        return 1
    with _local(args) as (config, approval, conn):
        app = approval.approve(conn, args.id, note=args.note, use_master=args.use_master)
        print("approved %s\n  to send: %s" % (_title(app), ", ".join(approval.artifacts(app))))
        _notify(config, "Approved " + _title(app), args.note)
    return 0


def cmd_claim(args):
    with _local(args) as (_, approval, conn):
        app, parked = approval.claim(conn, claim_owner=args.owner)
        for row in parked:
            print("blocked %s: %s" % (_title(row), row["reason"]), file=sys.stderr)
        if args.json:
            print(json.dumps(None if app is None else {
                "id": app["id"], "company": app["company"], "role": app["role"],
                "link": app["link"], "packet": approval.packet(app),
                "files": approval.artifacts(app)}, ensure_ascii=False))
        elif app is None:
            print("nothing to claim")
        else:
            print("claimed %s\n  link   %s\n  packet %s" % (
                _title(app), app["link"] or "none", approval.packet(app)))
    return 0


def cmd_submit(args):
    with _local(args) as (config, approval, conn):
        app = approval.submit(conn, args.id, args.evidence)
        print("submitted " + _title(app))
        _notify(config, "Submitted " + _title(app))
    return 0


def cmd_release(args):
    with _local(args) as (_, approval, conn):
        print("queued again: " + _title(approval.release(conn, args.id, args.reason)))
    return 0


def cmd_agent(args):
    with _local(args) as (config, approval, conn):
        return _run_agent(args, config, approval, conn)


def _run_agent(args, config, approval, conn):
    """Hand one step to the configured agent and record what it reports."""
    step, runner = args.step, agent.get(config)
    actor = "agent:" + runner.name
    if step == "submit":
        app = approval.recheck(conn, args.id)
    else:
        with db.transaction(conn):
            app = approval.application(conn, args.id)
            approval.posting(app)
            if step == "tailor":
                app = approval.advance(conn, args.id, states.State.TAILORING, actor=actor,
                                       reason="handed over")
            elif app["state"] != states.State.IN_REVIEW.value:
                raise AdapterError("application %d is %s; tailor it first"
                                   % (args.id, app["state"]))
        reviewed = approval.hashes(app) if step == "review" else None
    packet = approval.packet(app)
    task = protocol.Task(
        step, app["id"], app["company"], app["role"], app["link"], packet,
        os.path.join(packet, "posting.json"),
        os.path.join(config["repo_dir"], config["resume_master"]),
        os.path.join(config["repo_dir"], config["profile"]))
    result = getattr(runner, step)(task)

    if result.status == protocol.PENDING:
        follow = {"tailor": "jobpipe approve %d", "review": "jobpipe approve %d",
                  "submit": "jobpipe submit %d --evidence TEXT"}[step] % args.id
        print("Not finished yet. When it is, run: " + follow)
        return 0
    if step == "submit":
        if result.status == protocol.DONE:
            app = approval.submit(conn, args.id, result.confirmation, actor=actor)
            print("submitted " + _title(app))
            _notify(config, "Submitted " + _title(app))
            return 0
        # Anything unclear may have been sent, so it must never be claimed again by itself.
        reason = result.summary or "no details"
        if result.status != protocol.NOT_SENT:
            reason = "%s: %s" % (states.OUTCOME_UNKNOWN, reason)
        app = states.park_blocked(conn, args.id, actor=actor, reason=reason)
        _notify(config, "Needs you: " + _title(app), reason)
        raise AdapterError("application %d is blocked: %s" % (args.id, reason))
    if result.status != protocol.DONE:
        raise AdapterError("%s of application %d did not finish: %s"
                           % (step, args.id, result.summary or "no details"))
    if step == "tailor":
        approval.hashes(app)  # refuses an empty packet
        states.transition(conn, args.id, states.State.IN_REVIEW, actor=actor,
                          reason=result.summary)
        print("ready for review: %s\n  packet %s" % (_title(app), packet))
        return 0
    if approval.hashes(app) != reviewed:
        raise AdapterError("the files changed during the review of application %d; review it "
                           "again" % args.id)
    with db.transaction(conn):
        # Not 'approve': only the owner's review opens the queue.
        states.record_review(conn, args.id, "agent_" + result.verdict, reviewer=actor,
                             summary=result.summary, **reviewed)
        if result.verdict == "changes":
            states.transition(conn, args.id, states.State.TAILORING, actor=actor,
                              reason=result.summary or "changes requested")
    print("review of %s: %s%s" % (_title(app), result.verdict,
                                  "\n  " + result.summary if result.summary else ""))
    return 0


def cmd_export_tracker(args):
    config = cfg.load(args.config)
    tracker = config.env()["JOBSEARCH_TRACKER"]
    output = args.output and (args.output if args.output == "-"
                              else os.path.abspath(os.path.expanduser(args.output)))
    if not config.local and (not output or output != "-"
                             and os.path.realpath(output) == os.path.realpath(tracker)):
        raise AdapterError("with 'approval: github' the resume repo's applications.yaml is the "
                           "record; pass --output with another file, or - to print")
    with contextlib.closing(db.connect_readonly(_database(args, config))) as conn:
        rows = vcs.get(config).tracker_rows(conn)
    text = tracker_json(rows) if args.format == "json" else tracker_yaml(rows)
    if output == "-":
        sys.stdout.write(text)
        return 0
    output = output or os.path.splitext(tracker)[0] + "." + args.format
    write_atomic(output, text)
    print("exported  %d applications to %s" % (len(rows), output))
    return 0


def cmd_notify(args):
    notify.get(cfg.load(args.config)).send(args.title, args.body)
    return 0


def cmd_demo(args):
    return demo.run(main, args.dir)


def _command(script, args):
    return [sys.executable, os.path.join(paths.scripts_dir(), script)] + list(args)


def _environ(config):
    return dict(os.environ, **config.env())


def _lane_guard(config, lane, script_args, prefix="jobpipe", apply_usage=None):
    """Apply the local-approval and auto_merge guards shared by lanes and 'run'."""
    if config.local and not {"-h", "--help"} & set(script_args):
        if lane in GITHUB_LANES:
            raise AdapterError("'%s %s' works on pull requests; with 'approval: local' use: "
                               "%s" % (prefix, lane, GITHUB_LANES[lane]))
        if lane == "discover" and "--dry-run" not in script_args:
            raise AdapterError("without GitHub there is no repo to push to; run: jobpipe discover "
                               "-- --dry-run --json > new.json && jobpipe seed new.json")
    if (lane == "automerge" and "--apply" in script_args
            and not {"-h", "--help"} & set(script_args)
            and not config["auto_merge"]):
        usage = apply_usage or ("%s %s -- --apply" % (prefix, lane))
        raise AdapterError("'%s' requires 'auto_merge: true' in config.yaml; "
                           "the default reports readiness only" % usage)


def run_lane(lane, script_args, explicit_config=None):
    """Replace this process with the lane's script, so signals and exit codes are its own."""
    script, fixed, default, _ = LANES[lane]
    config = cfg.load(explicit_config)
    _lane_guard(config, lane, script_args)
    command = _command(script, fixed + (list(script_args) or default))
    env = _environ(config)
    if lane == "serve":
        env[cfg.CONFIG_ENV] = config.path
    sys.stdout.flush()
    os.execve(command[0], command, env)


class _ArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that emits structured JSON errors when --json was given."""

    json_errors = False

    def error(self, message):
        if self.json_errors:
            _print_json({"ok": False, "error": {
                "code": "invalid_arguments", "message": message}})
            print("jobpipe: %s" % message, file=sys.stderr)
            raise SystemExit(2)
        super().error(message)


def build_parser(json_errors=False):
    parser = _ArgumentParser(
        prog="jobpipe", description=__doc__,
        epilog="Lane arguments go after '--', for example: jobpipe rank -- --top 10. "
               "For a value starting with '-', write --note=<value> or --reason=<value>.")
    parser.add_argument("--version", action="version", version="jobpipe " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="command", required=True)

    def add(name, text):
        command = sub.add_parser(name, help=text, description=text)
        command.add_argument("--config", metavar="PATH",
                             help="config file (default: $%s, then %s)"
                             % (cfg.CONFIG_ENV, cfg.DEFAULT_CONFIG))
        return command

    init = add("init", "create config.yaml and the state directories; never overwrites")
    init.add_argument("--data-dir", metavar="PATH", help="state directory for a new config")
    init.add_argument("--market", metavar="NAME", help="market pack for a new config: %s, or "
                                                       "a path" % ", ".join(markets.names()))
    init.add_argument("--approval", choices=cfg.CHOICES["approval"],
                      help="how you approve, for a new config")
    init.set_defaults(run=cmd_init)
    add("doctor", "check the setup; exits 1 when a required check fails").set_defaults(
        run=cmd_doctor)
    add("status", "count queue and state entries").set_defaults(run=cmd_status)
    command = add("drop", "mark a queued, blocked or unresolved queue item skipped")
    command.add_argument("--pr", type=int, required=True, help="PR number of the item")
    command.add_argument("--note", required=True, metavar="TEXT",
                         help="owner reason recorded with the skip (use --note=<TEXT> "
                              "when it starts with '-')")
    command.add_argument("--json", action="store_true", help="print the updated item as JSON")
    command.set_defaults(run=cmd_drop)
    command = add("retry", "requeue a blocked, failed or retry_later queue item")
    command.add_argument("--pr", type=int, required=True, metavar="N", help="PR number of the item")
    command.add_argument("--note", default="", metavar="TEXT",
                         help="owner note recorded with the retry (use --note=<TEXT> "
                              "when it starts with '-')")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.set_defaults(run=cmd_retry)
    command = add("retire", "terminally retire a non-terminal queue item")
    command.add_argument("--pr", type=int, required=True, metavar="N", help="PR number of the item")
    command.add_argument("--reason", required=True, metavar="CODE",
                         help="why it is retired: " + ", ".join(control.RETIRED_REASONS))
    command.add_argument("--note", default="", metavar="TEXT",
                         help="optional note recorded with the retirement "
                              "(use --note=<TEXT> when it starts with '-')")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.set_defaults(run=cmd_retire)
    command = add("repair-metadata",
                  "align one non-terminal queue item's company, role and source with its "
                  "verified posting")
    command.add_argument("--pr", type=int, required=True, metavar="N", help="PR number of the item")
    command.add_argument("--dry-run", action="store_true",
                         help="print the proposed change without writing")
    command.add_argument("--json", action="store_true", help="print the updated item as JSON")
    command.set_defaults(run=cmd_repair_metadata)
    command = add("reconcile", "resolve an outcome_unknown queue item from owner evidence")
    command.add_argument("--pr", type=int, required=True, metavar="N", help="PR number of the item")
    command.add_argument("--outcome", required=True, metavar="{sent,not_sent}",
                         help="what the owner observed: sent or not_sent")
    command.add_argument("--note", default="", metavar="TEXT",
                         help="owner evidence note recorded with the reconciliation "
                              "(use --note=<TEXT> when it starts with '-')")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.set_defaults(run=cmd_reconcile)
    command = add("hold", "hold a company in gates.yaml and sync the shadow policy")
    command.add_argument("--company", required=True, metavar="NAME", help="company name")
    command.add_argument("--until", metavar="YYYY-MM-DD",
                         help="last active day (inclusive); omit for a permanent hold")
    command.add_argument("--reason", metavar="TEXT",
                         help="why the hold exists (use --reason=<TEXT> when it starts "
                              "with '-')")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.set_defaults(run=cmd_hold)
    command = add("unhold", "remove a company hold from gates.yaml and sync the shadow policy")
    command.add_argument("--company", required=True, metavar="NAME", help="company name")
    command.add_argument("--json", action="store_true", help="print the result as JSON")
    command.set_defaults(run=cmd_unhold)
    command = add("run", "run one pipeline lane with a structured result")
    command.add_argument("--lane", required=True,
                         metavar="{%s}" % ",".join(RUN_LANES),
                         help="lane to run: %s" % ", ".join(RUN_LANES))
    command.add_argument("--apply", action="store_true",
                         help="for automerge: merge ready PRs (requires auto_merge: true)")
    command.add_argument("--json", action="store_true",
                         help="run to completion and print a JSON result")
    command.set_defaults(run=cmd_run)
    database = ("SQLite file (--db wins; default: $JOBPIPE_SHADOW_DB, then shadow_db "
                "in config.yaml with approval: github, then <data_dir>/%s)" % cfg.DATABASE)
    command = add("import-legacy", "copy the queue, skip list, reviews, tracker, work items "
                                   "and employer gates into SQLite; changes no flat file")
    command.add_argument("--db", metavar="PATH", help=database)
    command.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    command.add_argument("--gates", metavar="PATH",
                         help="employer gates file (default: gates in the config)")
    command.set_defaults(run=cmd_import_legacy)
    command = add("requeue-due", "queue blocked SQLite rows whose retry_after has passed")
    command.add_argument("--db", metavar="PATH", help=database)
    command.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    command.set_defaults(run=cmd_requeue_due)
    command = add("shadow-diff", "compare SQLite with the flat files as they are, importing "
                                 "nothing; exits 1 on a mismatch")
    command.add_argument("--db", metavar="PATH", help=database)
    command.add_argument("--gates", metavar="PATH",
                         help="employer gates file (default: gates in the config)")
    command.add_argument("--scope", choices=shadow.SCOPES, default="all",
                         help="which mismatches exit 1: all (default), or queue "
                              "(only the queue rows queue.py dual-writes; tracker, "
                              "skipped, reviews and policy are reported as informational)")
    command.add_argument("--json", action="store_true", help="print the full report")
    command.set_defaults(run=cmd_shadow_diff)
    command = add("seed", "add postings from a JSON list (local approval)")
    command.add_argument("file", help="file as in data/postings.json, or - for stdin")
    command.set_defaults(run=cmd_seed)
    command = add("agent", "hand one application to the configured agent (local approval)")
    command.add_argument("step", choices=protocol.STEPS)
    command.add_argument("id", type=int)
    command.set_defaults(run=cmd_agent)
    command = add("approve", "approve the packet of one application and queue it")
    command.add_argument("id", type=int)
    command.add_argument("--note", default="", help="kept with the approval")
    command.add_argument("--use-master", action="store_true",
                         help="send the master resume as it is")
    command.set_defaults(run=cmd_approve)
    command = add("claim", "take the next approved application (local approval)")
    command.add_argument("--owner", help="who is going to submit it")
    command.add_argument("--json", action="store_true", help="print the claim as JSON, or null")
    command.set_defaults(run=cmd_claim)
    command = add("submit", "record that you sent a claimed application; sends nothing itself")
    command.add_argument("id", type=int)
    command.add_argument("--evidence", required=True, metavar="TEXT",
                         help="what confirms it, such as the confirmation number")
    command.set_defaults(run=cmd_submit)
    command = add("release", "queue a claimed application again because it was not sent")
    command.add_argument("id", type=int)
    command.add_argument("--reason", required=True, metavar="TEXT")
    command.set_defaults(run=cmd_release)
    command = add("export-tracker", "write the applications that were sent as a tracker file")
    command.add_argument("--db", metavar="PATH", help=database)
    command.add_argument("--format", choices=("yaml", "json"), default="yaml")
    command.add_argument("--output", metavar="PATH",
                         help="default with local approval: applications.<format> in data_dir")
    command.set_defaults(run=cmd_export_tracker)
    command = add("notify", "send one message through the configured notifier")
    command.add_argument("title")
    command.add_argument("body", nargs="?", default="")
    command.set_defaults(run=cmd_notify)
    text = "run the whole local flow on made-up data; needs no network, account or agent"
    command = sub.add_parser("demo", help=text, description=text)
    command.add_argument("--dir", metavar="PATH", help="keep the files in this new directory")
    command.set_defaults(run=cmd_demo)
    for lane, (script, _, _, text) in LANES.items():
        command = add(lane, "%s (%s)" % (text, script))
        command.usage = "jobpipe %s [--config PATH] [-- script arguments]" % lane
        if lane == "serve":
            command.add_argument(
                "--enable-actions", action="store_true",
                help="enable opt-in CSRF-protected dashboard POST actions")
            command.set_defaults(
                run=lambda args: run_lane(
                    args.command,
                    (["--enable-actions"] if args.enable_actions else [])
                    + list(args.script_args),
                    args.config))
        else:
            command.set_defaults(run=lambda args: run_lane(
                args.command, args.script_args, args.config))
    if json_errors:
        pending, seen = [parser], set()
        while pending:
            current = pending.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            current.json_errors = True
            for action in current._actions:
                if isinstance(action, argparse._SubParsersAction):
                    pending.extend(action.choices.values())
    return parser


def _error_code(exc):
    if isinstance(exc, control.ControlError):
        return exc.code
    if isinstance(exc, cfg.ConfigError):
        return "config_error"
    if isinstance(exc, (db.DatabaseError, sqlite3.Error)):
        return "database_error"
    if isinstance(exc, migrate.LegacyError):
        return "legacy_error"
    if isinstance(exc, states.TransitionError):
        return "invalid_transition"
    if isinstance(exc, AdapterError):
        text = str(exc)
        if "auto_merge: true" in text:
            return "auto_merge_disabled"
        if "approval: local" in text or "without GitHub" in text:
            return "approval_mode_local"
        return "adapter_error"
    if isinstance(exc, OSError):
        return "io_error"
    return "error"


def _fail(args, code, message, hint=None):
    if getattr(args, "json", False) and getattr(args, "command", None) in JSON_ERROR_COMMANDS:
        error = {"code": code, "message": message}
        if hint:
            error["hint"] = hint
        _print_json({"ok": False, "error": error})
    print("jobpipe: %s" % message, file=sys.stderr)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    script_args = []
    if "--" in argv:
        split = argv.index("--")
        argv, script_args = argv[:split], argv[split + 1:]
    parser = build_parser(json_errors="--json" in argv)
    args, extra = parser.parse_known_args(argv)
    if extra:
        hint = "; put script arguments after '--'" if args.command in LANES else ""
        parser.error("unrecognized arguments: %s%s" % (" ".join(extra), hint))
    if script_args and args.command not in LANES:
        parser.error("'%s' takes no script arguments" % args.command)
    args.script_args = script_args
    try:
        return args.run(args)
    except control.ControlError as exc:
        _fail(args, exc.code, str(exc), exc.hint)
        return 2
    except (cfg.ConfigError, db.DatabaseError, migrate.LegacyError, AdapterError,
            states.TransitionError, sqlite3.Error, OSError) as exc:
        _fail(args, _error_code(exc), str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
