#!/usr/bin/env python3
"""Mirror flat-file writes into the SQLite shadow database. Opt-in, fail-open.

The database is JOBPIPE_SHADOW_DB when set, otherwise the shadow_db setting in
the jobpipe config; without either, it does nothing. Any problem is one warning
on stderr: the flat files are the authority, so their writes, exit codes and
stdout never depend on this.

queue.py uses ``mirroring()`` around its writes. Whatever else writes the skip
list, the tracker or the review state runs this after the write, for the one PR
or posting it recorded:

  shadow_mirror.py skipped --link https://jobs.example.com/1
  shadow_mirror.py reviews --pr 12

Paths come from JOBSEARCH_SKIPPED, JOBSEARCH_TRACKER and JOBSEARCH_REVIEW_STATE.
"""
import argparse
import contextlib
import os
import sys

from config import default_repo_dir, default_runtime_path, jobpipe_config_path, path_setting

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCES = ("queue", "tracker", "skipped", "reviews")


def _root():
    """The checkout or wheel root that holds the jobpipe package."""
    parent = os.path.dirname(HERE)
    return os.path.dirname(parent) if os.path.basename(HERE) == "_scripts" else parent


def _config_database():
    """The shadow_db setting from the jobpipe config, or None when there is none."""
    if not os.path.exists(jobpipe_config_path()):
        return None
    root = _root()
    try:
        sys.path.insert(0, root)
        try:
            from jobpipe import config
        finally:
            sys.path.remove(root)
        path = config.config_path()
        if not os.path.exists(path):
            return None
        value = config.load(path)["shadow_db"]
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - the flat-file write must go on
        _warn("not updated: cannot read jobpipe config: %s" % exc)
        return None
    return str(value) if value else None


def database():
    """The shadow database path, or None when shadow mode is off.

    $JOBPIPE_SHADOW_DB wins; when it is unset or blank, shadow_db in the
    jobpipe config is used. A configured database that cannot be resolved is a
    warning, never a silent skip.
    """
    value = os.environ.get("JOBPIPE_SHADOW_DB", "").strip() or _config_database()
    if not value:
        return None
    try:
        return os.path.abspath(os.path.expanduser(value))
    except (OSError, ValueError, RuntimeError) as exc:
        _warn("not updated: invalid shadow database path: %s" % exc)
        return None


def _modules():
    """Import jobpipe from the checkout or wheel that holds this script."""
    root = _root()
    sys.path.insert(0, root)
    try:
        from jobpipe import _legacy, dual_write
    finally:
        sys.path.remove(root)
    return _legacy, dual_write


def _guarded(action):
    """Return (True, result), or (False, None) after a warning."""
    try:
        return True, action()
    except (Exception, SystemExit) as exc:  # noqa: BLE001 - the flat-file write must go on
        _warn("not updated: %s: %s" % (type(exc).__name__, exc))
        return False, None


def _warn(text):
    with contextlib.suppress(Exception):
        print("shadow: warning: " + text, file=sys.stderr)


def _read(source, path):
    legacy, _ = _modules()
    text = legacy._read(path)
    if source == "reviews":
        return {} if text is None else legacy.parse_reviews(text)
    return [] if text is None else legacy.parse(source, text)


def _mirror(source, before, after):
    _, dual_write = _modules()
    apply = dual_write.mirror_reviews if source == "reviews" else (
        lambda conn, old, new: dual_write.mirror_rows(conn, source, old, new))
    with dual_write.connect(database()) as conn:
        for warning in apply(conn, before, after):
            _warn(warning)


@contextlib.contextmanager
def mirroring(source, path):
    """Mirror what the body changes in ``path``. The body must hold the file's lock."""
    if database() is None:
        yield
        return
    known, before = _guarded(lambda: _read(source, path))
    yield   # an exception here is the writer's own: pass it on, mirror nothing
    if known:
        _guarded(lambda: _mirror(source, before, _read(source, path)))


def _record(source, pr_number, link):
    from application_identity import normalize_posting_url
    path = {
        "skipped": lambda: path_setting("JOBSEARCH_SKIPPED", default_runtime_path("skipped.yaml")),
        "reviews": lambda: path_setting("JOBSEARCH_REVIEW_STATE",
                                        default_runtime_path("review_state.json")),
        "tracker": lambda: path_setting("JOBSEARCH_TRACKER", os.path.join(
            path_setting("JOBSEARCH_REPO", default_repo_dir()), "applications.yaml")),
    }[source]()
    rows = _read(source, path)
    if source == "reviews":
        if str(pr_number) not in rows:
            raise ValueError("no review of PR %s in the file" % pr_number)
        _mirror(source, {}, {str(pr_number): rows[str(pr_number)]})
        return
    if link is not None:
        link = normalize_posting_url(link)
        if not link:
            raise ValueError("--link is not a posting URL")
    _, dual_write = _modules()
    with dual_write.connect(database()) as conn:
        for warning in dual_write.record(conn, source, rows, pr_number=pr_number, link=link):
            _warn(warning)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mirror one recorded row into the shadow database. "
                    "Does nothing without JOBPIPE_SHADOW_DB or shadow_db in the "
                    "jobpipe config; always exits 0.")
    parser.add_argument("source", choices=[name for name in SOURCES if name != "queue"])
    chosen = parser.add_mutually_exclusive_group(required=True)
    chosen.add_argument("--pr", type=int, metavar="N", help="pull request number")
    chosen.add_argument("--link", metavar="URL", help="posting link (not for reviews)")
    args = parser.parse_args(argv)
    if args.source == "reviews" and args.pr is None:
        parser.error("reviews needs --pr")
    if database() is not None:
        _guarded(lambda: _record(args.source, args.pr, args.link))
    return 0


if __name__ == "__main__":
    sys.exit(main())
