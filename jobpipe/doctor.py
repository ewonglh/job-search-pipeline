"""Setup checks behind ``jobpipe doctor``. Read-only apart from one temp file.

``collect()`` returns the same checks as structured items for the dashboard;
``run()`` keeps the original text output.
"""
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


GROUPS = (
    ("installation", "Python and installation"),
    ("config", "Config file and state folder"),
    ("resume", "Resume repository and master resume"),
    ("files", "Queue, gates, companies, snapshots"),
    ("market", "Profile and market"),
    ("approval", "Approval mode"),
    ("agent", "Agent runner"),
    ("notify", "Notifications"),
    ("browser", "Browser"),
)
GROUP_LABELS = dict(GROUPS)


def _plain_status(status):
    if status == FAIL:
        return "fail"
    if status == WARN:
        return "warn"
    return "pass"


def _sentence(text):
    text = " ".join(str(text or "").split())
    if not text:
        return ""
    return text if text.endswith((".", "!", "?")) else text + "."


def _describe_check(status, name, detail, index):
    """Return plain copy for one raw doctor line.

    Returns ``(base_id, group, title, summary, hint)``. ``technical`` keeps the
    original detail separately so the CLI text stays unchanged.
    """
    raw = " ".join(str(detail or "").split())
    lower = raw.casefold()
    group = "config"
    title = name
    hint = None
    if name == "python":
        group, title = "installation", "Python"
        if status == FAIL:
            summary = raw.replace("; ", ". ")
            hint = "Install Python 3.9 or newer."
        else:
            summary = "%s is installed." % raw
        base_id = "python"
    elif name == "environment":
        group, title = "config", "Environment overrides"
        summary = ("Some exported environment variables differ from the config file "
                   "and are ignored.")
        hint = ("Unset the old exported variables or remove the duplicate settings "
                "from the config.")
        base_id = "environment"
    elif name == "config":
        group, title = "config", "Config file"
        if status == PASS:
            summary = "The config file is loaded."
        elif "not found" in lower:
            summary = "No config file exists yet."
            hint = "Run: jobpipe init"
        else:
            summary = "The config file could not be loaded."
        base_id = "config"
    elif name == "data_dir":
        group, title = "config", "State folder"
        if status == PASS:
            summary = "The state folder exists and is writable."
        else:
            summary = "The state folder is missing or not writable."
            hint = "Run: jobpipe init, or fix the folder permissions."
        base_id = "data_dir"
    elif name == "market":
        group = "market"
        if "work_authorisation_country" in lower:
            title = "Profile work authorisation"
            summary = ("The profile's work authorisation country is not in the "
                       "selected market.")
            hint = ("Update work_authorisation_country in the profile or choose "
                    "another market.")
            base_id = "market_profile"
        else:
            title = "Market pack"
            market_name = raw.split(",", 1)[0].strip() or "unnamed"
            summary = "Market pack is %s." % market_name
            base_id = "market"
    elif name == "resume repo":
        if "postings.json" in lower:
            group, title = "files", "Postings data"
            summary = ("The postings data file is valid." if status == PASS
                       else "The postings data file is missing or invalid.")
            hint = None if status == PASS else (
                "Restore data/postings.json in the resume repository or run discovery.")
            base_id = "postings"
        elif "profile.yaml" in lower:
            group, title = "market", "Profile file"
            summary = ("The profile file is valid." if status == PASS
                       else "The profile file is missing or invalid.")
            hint = None if status == PASS else (
                "Add data/profile.yaml to the resume repository.")
            base_id = "profile"
        elif "applications.yaml" in lower:
            group, title = "files", "Application tracker"
            summary = ("The application tracker file is valid." if status == PASS
                       else "The application tracker file is missing or invalid.")
            hint = None if status == PASS else "Run: jobpipe init."
            base_id = "tracker"
        elif "not a git clone" in lower:
            group, title = "resume", "Resume repository"
            summary = "The resume folder is not a git clone."
            hint = "Use git clone or gh repo clone for the resume repository."
            base_id = "resume_repo_git"
        elif "is missing; run: gh repo clone" in lower:
            group, title = "resume", "Resume repository"
            summary = "The resume repository folder is missing."
            hint = "Clone the resume repository or run: jobpipe init."
            base_id = "resume_repo"
        else:
            group, title = "resume", "Master resume"
            summary = ("The master resume exists." if status == PASS
                       else "The master resume is missing.")
            hint = None if status == PASS else (
                "Add master/resume.tex to the resume repository.")
            base_id = "resume_master"
    elif name == "resume":
        group, title = "resume", "Master resume"
        summary = ("The master resume exists." if status == PASS
                   else "The master resume is missing.")
        hint = None if status == PASS else (
            "Add master/resume.tex to the resume repository.")
        base_id = "resume_master"
    elif name == "github.repo":
        group, title = "resume", "GitHub repository"
        summary = ("The GitHub repository is still a placeholder."
                   if "placeholder" in lower else "The GitHub repository is not set.")
        hint = "Set github.repo in config.yaml."
        base_id = "github_repo"
    elif name in ("tracker", "queue", "gates", "companies", "snapshots"):
        group = "files"
        titles = {
            "tracker": ("Application tracker", "application tracker file"),
            "queue": ("Queue file", "queue file"),
            "gates": ("Company holds file", "company holds file"),
            "companies": ("Companies file", "companies file"),
            "snapshots": ("Submission snapshots folder", "submission snapshots folder"),
        }
        title, noun = titles[name]
        if name == "snapshots" and "outside git checkouts" in lower:
            summary = "The submission snapshots folder is inside the resume repository."
            hint = "Move the state folder outside the resume repository."
        else:
            summary = ("The %s is ready." % noun if status == PASS
                       else "The %s is missing or invalid." % noun)
            hint = None if status == PASS else "Run: jobpipe init."
        base_id = name
    elif name in ("git", "gh"):
        group = "approval"
        title = "Git" if name == "git" else "GitHub CLI (gh)"
        summary = ("%s is installed." % title if status == PASS
                   else "%s was not found on PATH." % title)
        hint = None if status == PASS else (
            "Install %s and make sure it is on PATH." % title)
        base_id = name
    elif name == "gh auth":
        group, title = "approval", "GitHub sign-in"
        summary = ("Signed in to GitHub." if status == PASS
                   else "Not signed in to GitHub, or GitHub is unreachable.")
        hint = None if status == PASS else "Run: gh auth login"
        base_id = "gh_auth"
    elif name == "files":
        group, title = "files", "File checks"
        summary = (raw if status == FAIL and raw
                   else "File checks could not run.")
        hint = None if status == PASS else "Run: jobpipe doctor"
        base_id = "files"
    elif name == "approval":
        group, title = "approval", "Approval mode"
        if status == PASS:
            summary = ("Local approval is ready and GitHub is not used."
                       if lower.startswith("local") else "GitHub approval is ready.")
        else:
            summary = ("Local approval is not ready."
                       if lower.startswith("local") else "GitHub approval is not ready.")
            hint = ("Run: jobpipe init" if "jobpipe init" in lower
                    else "Check the approval configuration.")
        base_id = "approval"
    elif name == "agent":
        group, title = "agent", "Agent runner"
        if status == PASS and "manual" in lower:
            summary = ("Agent runner is set to manual; you do the tailoring, review "
                       "and form filling.")
        elif status == PASS and lower.startswith("command:"):
            summary = "Agent command is available: %s." % raw.split(":", 1)[1].strip()
        elif status == PASS:
            summary = "Agent runner is ready."
        else:
            summary = "The agent command is missing or not executable."
            hint = "Install the agent command or change agent.cmd in config.yaml."
        base_id = "agent"
    elif name == "notify":
        group, title = "notify", "Notifications"
        if status == PASS:
            if lower.startswith("stdout"):
                summary = "Notifications print to the terminal."
            elif "webhook" in lower:
                summary = "A webhook URL is set; it was not contacted."
            elif "telegram" in lower:
                summary = "A Telegram token and chat are set; they were not contacted."
            else:
                summary = "The notification channel is ready."
        else:
            if "webhook" in lower:
                summary = "The notification webhook is not configured correctly."
                hint = "Set JOBPIPE_WEBHOOK_URL in the environment."
            elif "telegram" in lower:
                summary = "Telegram notification settings are incomplete."
                hint = ("Set JOBPIPE_TELEGRAM_TOKEN and notify.chat_id in the "
                        "environment and config.")
            else:
                summary = "The notification channel is not configured."
        base_id = "notify"
    elif name == "browser":
        group, title = "browser", "Browser connection"
        if status == PASS:
            summary = "The browser endpoint answers."
        else:
            summary = ("No browser endpoint answers; only form filling needs it.")
            hint = "Start the browser or update cdp_url in config.yaml."
        base_id = "browser"
    else:
        group, title = "installation", name
        summary = _sentence(raw) or ("%s passed." % name if status == PASS
                                     else "%s needs attention." % name)
        base_id = "check"
    return base_id, group, title, _sentence(summary), hint


def collect(explicit_config=None):
    """Return structured setup checks for read models.

    Each item has ``id``, ``title``, ``status`` (pass/warn/fail), plain
    ``summary``, optional ``hint``, ``technical`` raw detail and ``group``.
    """
    results = _collect_raw(explicit_config)
    seen = {}
    items = []
    for index, (status, name, detail) in enumerate(results):
        base_id, group, title, summary, hint = _describe_check(
            status, name, detail, index)
        count = seen.get(base_id, 0) + 1
        seen[base_id] = count
        item_id = base_id if count == 1 else "%s_%d" % (base_id, count)
        items.append({
            "id": item_id,
            "title": title,
            "status": _plain_status(status),
            "summary": summary,
            "hint": hint,
            "technical": str(detail or ""),
            "group": group,
        })
    return items


def _collect_raw(explicit_config=None):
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
    return results


def run(explicit_config=None, out=None):
    """Print one line per check. Return 0 when nothing required failed."""
    out = out or sys.stdout
    results = _collect_raw(explicit_config)
    for status, name, detail in results:
        print("%-4s  %-12s %s" % (status, name, detail), file=out)
    failed = sum(r[0] == FAIL for r in results)
    warned = sum(r[0] == WARN for r in results)
    print("%s: %d failed, %d warning(s), %d passed"
          % ("not ready" if failed else "ready", failed, warned,
             len(results) - failed - warned), file=out)
    return 1 if failed else 0
