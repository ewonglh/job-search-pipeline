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

from jobpipe import __version__, config as cfg, db, doctor, migrate, paths, shadow, states

# lane -> (script, arguments always passed, arguments used when none are given, help)
LANES = collections.OrderedDict((
    ("discover", ("discover.py", [], [], "fetch new postings into the resume repo")),
    ("rank", ("rank.py", [], [], "score postings and print a shortlist")),
    ("tailor", ("tailor.py", [], [], "write work items for tailoring")),
    ("review", ("tailor_preflight.py", [], [], "check a tailored resume before PR review")),
    ("automerge", ("automerge.py", [], [], "report which PRs are ready for you to merge")),
    ("enqueue", ("queue.py", ["enqueue"], [], "queue merged application PRs")),
    ("drain", ("queue.py", [], ["next"], "queue commands for a drain runner (default: next)")),
    ("serve", ("dashboard_server.py", [], [], "serve the local dashboard")),
))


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
        _write_new(path, text)
        print("created  %s" % path)
    else:
        print("kept     %s" % path)
    config = cfg.load(path)
    if wanted and config["data_dir"] != wanted:
        print("jobpipe: %s already sets data_dir to %s; edit it there to change it"
              % (path, config["data_dir"]), file=sys.stderr)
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
    if not os.path.isdir(config["repo_dir"]):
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
    return (os.path.abspath(os.path.expanduser(args.db)) if args.db
            else os.path.join(config["data_dir"], cfg.DATABASE))


def _gates(args, config):
    if not args.gates:
        return config["gates"]
    path = os.path.abspath(os.path.expanduser(args.gates))
    if not os.path.isfile(path):
        raise migrate.LegacyError("%s: gates file not found" % path)
    return path


def _pairs(counts):
    return "  ".join("%s=%d" % pair for pair in counts.items()) or "none"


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
        result = shadow.shadow_diff(conn, gates_path=gates, **_legacy_paths(config))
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
            if item["pattern"]:
                print("  %s: %s%s" % (item["kind"], item["pattern"],
                                      ", " + item["field"] if item["field"] else ""))
                continue
            print("  %s: application %s, PR %s%s" % (
                item["kind"], item["application_id"] or "none", item["pr_number"] or "none",
                ", " + item["field"] if item["field"] else ""))
    return 0 if result["ok"] else 1


def _command(script, args):
    return [sys.executable, os.path.join(paths.scripts_dir(), script)] + list(args)


def _environ(config):
    return dict(os.environ, **config.env())


def run_lane(lane, script_args, explicit_config=None):
    """Replace this process with the lane's script, so signals and exit codes are its own."""
    script, fixed, default, _ = LANES[lane]
    config = cfg.load(explicit_config)
    command = _command(script, fixed + (list(script_args) or default))
    sys.stdout.flush()
    os.execve(command[0], command, _environ(config))


def build_parser():
    parser = argparse.ArgumentParser(
        prog="jobpipe", description=__doc__,
        epilog="Lane arguments go after '--', for example: jobpipe rank -- --top 10")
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
    init.set_defaults(run=cmd_init)
    add("doctor", "check the setup; exits 1 when a required check fails").set_defaults(
        run=cmd_doctor)
    add("status", "count queue and state entries").set_defaults(run=cmd_status)
    database = "SQLite file (default: <data_dir>/%s)" % cfg.DATABASE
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
    command.add_argument("--json", action="store_true", help="print the full report")
    command.set_defaults(run=cmd_shadow_diff)
    for lane, (script, _, _, text) in LANES.items():
        command = add(lane, "%s (%s)" % (text, script))
        command.usage = "jobpipe %s [--config PATH] [-- script arguments]" % lane
        command.set_defaults(run=lambda args: run_lane(args.command, args.script_args,
                                                       args.config))
    return parser


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    script_args = []
    if "--" in argv:
        split = argv.index("--")
        argv, script_args = argv[:split], argv[split + 1:]
    parser = build_parser()
    args, extra = parser.parse_known_args(argv)
    if extra:
        hint = "; put script arguments after '--'" if args.command in LANES else ""
        parser.error("unrecognized arguments: %s%s" % (" ".join(extra), hint))
    if script_args and args.command not in LANES:
        parser.error("'%s' takes no script arguments" % args.command)
    args.script_args = script_args
    try:
        return args.run(args)
    except (cfg.ConfigError, db.DatabaseError, migrate.LegacyError, sqlite3.Error,
            OSError) as exc:
        print("jobpipe: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
