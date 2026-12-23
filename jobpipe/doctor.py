"""Setup checks behind ``jobpipe doctor``. Read-only apart from one temp file."""
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request

from jobpipe import config as cfg
from jobpipe import paths
from jobpipe.adapters import FAIL, PASS, WARN, agent, notify, vcs
from jobpipe.adapters.vcs import github

MIN_PYTHON = (3, 9)


def _run(command, **kwargs):
    return subprocess.run(command, capture_output=True, text=True, timeout=60, **kwargs)


def check_python(version=None):
    version = tuple(version or sys.version_info[:3])
    text = "Python " + ".".join(map(str, version))
    if version[:2] < MIN_PYTHON:
        return FAIL, "python", "%s; 3.9 or newer is required" % text
    return PASS, "python", text


def check_overrides(config):
    changed = sorted(name for name, value in config.env().items()
                     if os.environ.get(name) not in (None, value))
    if not changed:
        return []
    return [(WARN, "environment", "config.yaml replaces exported %s" % ", ".join(changed))]


def check_data_dir(config):
    path = config["data_dir"]
    if not os.path.isdir(path):
        return FAIL, "data_dir", "%s is missing; run: jobpipe init" % path
    try:
        with tempfile.TemporaryFile(dir=path):
            pass
    except OSError as exc:
        return FAIL, "data_dir", "%s is not writable: %s" % (path, exc.strerror)
    return PASS, "data_dir", path


def check_files(config):
    """Validate every file the lanes read, using the lanes' own parsers."""
    repo = config["repo_dir"]
    env = config.env()
    request = {
        "gates": config["gates"], "companies": config["companies"],
        "postings": os.path.join(repo, "data", "postings.json"),
        "profile": os.path.join(repo, config["profile"]),
        "tracker": env["JOBSEARCH_TRACKER"], "queue": env["JOBSEARCH_QUEUE"],
        "snapshots": env["JOBSEARCH_SNAPSHOT_ROOT"], "repo_dir": repo,
    }
    if config.local:
        # Only discovery and the reports read these two; neither is needed to approve.
        for name in ("postings", "tracker"):
            if not os.path.exists(request[name]):
                request[name] = None
    probe = os.path.join(paths.PACKAGE, "_probe.py")
    try:
        proc = _run([sys.executable, "-B", probe, paths.scripts_dir()],
                    input=json.dumps(request), env=dict(os.environ, **env))
        problems = json.loads(proc.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return [(FAIL, "files", "could not run the file checks: %s" % type(exc).__name__)]
    hints = {"gates": "; run: jobpipe init", "companies": "; run: jobpipe init",
             "queue": "; run: jobpipe init"}
    labels = {"postings": "resume repo", "profile": "resume repo", "tracker": "resume repo",
              "queue": "queue", "gates": "gates", "companies": "companies",
              "snapshots": "snapshots"}
    out = []
    for name, problem in problems.items():
        if request[name] is None:
            continue
        if problem == "not found":
            problem += hints.get(name, "")
        out.append((FAIL if problem else PASS, labels[name],
                    "%s%s" % (request[name], ": " + problem if problem else "")))
    return out


def check_repo(config):
    repo, slug = config["repo_dir"], config["github.repo"]
    out = []
    if config.local:
        master = os.path.join(repo, config["resume_master"])
        found = os.path.isfile(master)
        return [(PASS if found else FAIL, "resume", master + ("" if found else ": not found"))]
    if slug == cfg.PLACEHOLDER_REPO:
        out.append((FAIL, "github.repo", "still the placeholder; set it in config.yaml"))
    if not os.path.isdir(repo):
        out.append((FAIL, "resume repo", "%s is missing; run: gh repo clone %s '%s'"
                    % (repo, slug, repo)))
        return out
    master = os.path.join(repo, config["resume_master"])
    found = os.path.isfile(master)
    out.append((PASS if found else FAIL, "resume repo", master + ("" if found else ": not found")))
    if not os.path.exists(os.path.join(repo, ".git")):
        out.append((WARN, "resume repo", "not a git clone; enqueue and drain need one"))
    return out


def check_market(config):
    """Name the pack, and compare it with the profile's work authorisation."""
    market = config.market
    if market is None:
        return []
    out = [(PASS, "market", "%s, %s" % (market.name, market.path))]
    try:
        with open(os.path.join(config["repo_dir"], config["profile"]), encoding="utf-8") as fh:
            found = re.search(r"(?m)^work_authorisation_country:[ \t]*[\"']?([^\"'#\n]+)", fh.read())
    except (OSError, UnicodeDecodeError):
        return out  # check_files reports it
    country = found.group(1).strip() if found else ""
    if country and market.work_countries \
            and country.casefold() not in {c.casefold() for c in market.work_countries}:
        out.append((WARN, "market", "the profile's work_authorisation_country is not in this "
                                    "market: %s" % ", ".join(market.work_countries)))
    return out


def check_cdp(config):
    url = config["cdp_url"]
    if not url:
        return []
    # A local endpoint must not go through a configured HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url.rstrip("/") + "/json/version", timeout=3) as response:
            json.loads(response.read(65536).decode("utf-8"))
    except (OSError, ValueError):
        return [(WARN, "browser", "no CDP endpoint at cdp_url; only form filling needs it")]
    return [(PASS, "browser", "CDP endpoint answers")]


def run(explicit_config=None, out=None):
    """Print one line per check. Return 0 when nothing required failed."""
    out = out or sys.stdout
    results = [check_python()]
    try:
        config = cfg.load(explicit_config)
    except cfg.ConfigError as exc:
        # The default approval needs GitHub, so report its tools as well.
        results += github.check_tools()
        results.append((FAIL, "config", str(exc)))
    else:
        results += vcs.get(config).check()
        results.append((PASS, "config", config.path))
        results += check_overrides(config)
        results += check_market(config)
        results.append(check_data_dir(config))
        results += check_repo(config)
        results += check_files(config)
        results += agent.get(config).check()
        results += notify.get(config).check()
        results += check_cdp(config)
    for status, name, detail in results:
        print("%-4s  %-12s %s" % (status, name, detail), file=out)
    failed = sum(r[0] == FAIL for r in results)
    warned = sum(r[0] == WARN for r in results)
    print("%s: %d failed, %d warning(s), %d passed"
          % ("not ready" if failed else "ready", failed, warned,
             len(results) - failed - warned), file=out)
    return 1 if failed else 0
