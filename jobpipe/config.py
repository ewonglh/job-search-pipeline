"""Load config.yaml and map it onto the variables the scripts already read.

``SETTINGS`` and ``DATA_FILES`` are the whole mapping. Precedence is simple: a
variable produced here replaces the same variable in the caller's environment,
except ``JOBPIPE_SHADOW_DB``: an exported value overrides ``shadow_db`` in the
config. An optional key that is left out takes the value from the ``market`` pack,
if one is named. Without that it produces no variable, so the script default (or
an exported override) still applies.

Relative paths are resolved against the directory that holds config.yaml.
"""
import math
import os
import re
from collections import namedtuple
from urllib.parse import urlsplit

from jobpipe import markets, miniyaml

CONFIG_ENV = "JOBPIPE_CONFIG"
DEFAULT_CONFIG = os.path.join("~", ".config", "jobpipe", "config.yaml")
DEFAULT_DATA_DIR = os.path.join("~", ".local", "state", "job-search-pipeline")
DEFAULT_REPO_DIR = os.path.join("~", ".local", "share", "job-search-pipeline", "resume")
PLACEHOLDER_REPO = "your-user/your-resume-repo"

Setting = namedtuple("Setting", "key kind env default")

CHOICES = {
    "approval": ("github", "local"),
    "agent.runner": ("manual", "omp"),
    "notify.kind": ("stdout", "webhook", "telegram"),
}
# 'agent: manual' is short for 'agent: {runner: manual}'.
SHORTHAND = {"agent": "runner", "notify": "kind"}

# key in config.yaml, value type, variable it sets, default (None = leave unset)
SETTINGS = (
    Setting("market", "market", None, None),
    Setting("approval", "choice", None, "github"),
    # Opt-in gate for 'jobpipe automerge -- --apply'; report-only by default.
    Setting("auto_merge", "bool", "JOBSEARCH_AUTO_MERGE", False),
    Setting("profile", "fixed", None, "data/profile.yaml"),
    Setting("resume_master", "fixed", None, "master/resume.tex"),
    Setting("repo_dir", "path", "JOBSEARCH_REPO", DEFAULT_REPO_DIR),
    Setting("data_dir", "path", None, DEFAULT_DATA_DIR),
    # Optional SQLite mirror of flat-file writes; $JOBPIPE_SHADOW_DB wins.
    Setting("shadow_db", "path", "JOBPIPE_SHADOW_DB", None),
    # Defaults to <data_dir>/gates.yaml and <data_dir>/companies.yaml.
    Setting("gates", "path", "JOBSEARCH_GATES", None),
    Setting("companies", "path", "JOBSEARCH_COMPANIES", None),
    Setting("rubric", "path", "JOBSEARCH_RUBRIC", None),
    Setting("max_posting_age_days", "count", "JOBSEARCH_MAX_AGE_DAYS", 7),
    Setting("timezone", "text", "JOBSEARCH_TIMEZONE", None),
    Setting("contact_url", "url", "JOBSEARCH_CONTACT_URL", None),
    # The form-fill helper predates the JOBSEARCH_ prefix.
    Setting("cdp_url", "url", "NRIC_FILL_CDP_HTTP", None),
    Setting("github.repo", "slug", "JOBSEARCH_GH_REPO", None),
    # Defaults to https://github.com/<github.repo>.git.
    Setting("github.url", "text", "JOBSEARCH_REPO_URL", None),
    Setting("github.doctrine_repo", "slug", "JOBSEARCH_DOCTRINE_REPO", None),
    Setting("discover.boards", "boards", "JOBSEARCH_BOARDS", None),
    Setting("discover.location_regex", "regex", "JOBSEARCH_LOCATION_RE", None),
    Setting("discover.mcf_pages", "count", "JOBSEARCH_MCF_PAGES", None),
    Setting("discover.page_sleep", "seconds", "JOBSEARCH_PAGE_SLEEP", None),
    Setting("tailor.fetch_sleep", "seconds", "JOBSEARCH_TAILOR_SLEEP", None),
    Setting("rank.budget_seconds", "seconds", "JOBSEARCH_RANK_BUDGET", None),
    Setting("drain.browser_verifier", "text",
            "JOBSEARCH_BROWSER_OWNERSHIP_VERIFIER", None),
    Setting("email.address", "text", "JOBSEARCH_EMAIL_ADDRESS", None),
    Setting("email.folders", "names", "JOBSEARCH_EMAIL_FOLDERS", None),
    Setting("agent.runner", "choice", None, "manual"),
    # The command line of the agent. It must be on PATH or an absolute path.
    Setting("agent.cmd", "argv", None, ["omp", "-p", "{prompt}"]),
    Setting("agent.timeout_seconds", "seconds", None, 1800),
    Setting("notify.kind", "choice", None, "stdout"),
    # A URL that holds a secret belongs in JOBPIPE_WEBHOOK_URL instead.
    Setting("notify.url", "url", None, None),
    Setting("notify.chat_id", "text", None, None),
    # Extra hosts/origins for the opt-in dashboard action API. Loopback hosts
    # are always allowed; these extend that allowlist.
    Setting("dashboard.allowed_hosts", "hosts", None, None),
    Setting("dashboard.allowed_origins", "origins", None, None),
)

# Variable -> location under data_dir. Always set, so no lane can fall back to
# a different state directory.
DATA_FILES = {
    "JOBSEARCH_QUEUE": "queue.yaml",
    "JOBSEARCH_SKIPPED": "skipped.yaml",
    "JOBSEARCH_DEADLINES": "deadlines.yaml",
    "JOBSEARCH_WORK": "work",
    "JOBSEARCH_OUTBOX": "outbox",
    "JOBSEARCH_INTAKE_DIR": "intake",
    "JOBSEARCH_SNAPSHOT_ROOT": "submission-snapshots",
    "JOBSEARCH_RANKINGS": "rankings.json",
    "JOBSEARCH_RANK_CACHE": "rank_cache.json",
    "JOBSEARCH_REVIEW_STATE": "review_state.json",
    "JOBSEARCH_SUMMARY_STATE": "summary_state.json",
    "JOBSEARCH_ACTIONS_STATE": "actions-state.json",
    "JOBSEARCH_ACTIVITY_STATE": "tailoring_activities.json",
    "JOBSEARCH_PREFLIGHT_STATE": "preflight_records.json",
    "JOBSEARCH_COMPANY_CATALOG": "company_catalog.json",
    "JOBSEARCH_RECRUITMENT_LEDGER": "recruitment_events.json",
    "JOBSEARCH_INGEST_STATE": "email_ingest_state.json",
    "JOBSEARCH_NOTIFY_STATE": "notify_state.json",
    "JOBSEARCH_PROJECTION_DB": os.path.join("projection", "index.sqlite3"),
    "JOBSEARCH_DASHBOARD_OUT": os.path.join("dashboard", "index.html"),
    "ORCA_AUTOMERGE_STATE": "automerge-state.json",
}
# The SQLite store, under data_dir. Lanes write to a copy only when
# shadow_db (or JOBPIPE_SHADOW_DB) names one; none reads it.
DATABASE = "jobpipe.sqlite3"
# Local approval keeps the files to be sent here, one directory per application.
PACKETS = "packets"
STATE_DIRS = ("work", "outbox", "intake", "submission-snapshots", "projection")


class ConfigError(ValueError):
    """config.yaml is missing, malformed or holds an unusable value."""


class Config:
    """Validated settings. ``values`` is keyed by the dotted names in SETTINGS."""

    def __init__(self, path, values, market=None):
        self.path = path
        self.values = values
        self.market = market

    def __getitem__(self, key):
        return self.values[key]

    @property
    def local(self):
        """True when the owner approves here instead of by merging a pull request."""
        return self["approval"] == "local"

    def env(self):
        """The variables this config sets, and nothing else."""
        out = {}
        for setting in SETTINGS:
            value = self.values[setting.key]
            if setting.key == "shadow_db":
                # An exported JOBPIPE_SHADOW_DB is the highest-precedence override.
                override = os.environ.get(setting.env, "").strip()
                if override:
                    out[setting.env] = override
                elif value is not None:
                    out[setting.env] = str(value)
                continue
            if setting.env and value is not None:
                # Only 'boards' may be empty; the scripts reject an empty variable.
                if isinstance(value, bool):
                    out[setting.env] = "true" if value else "false"
                else:
                    out[setting.env] = (",".join(value) or "none") \
                        if isinstance(value, list) else str(value)
        for name, relative in DATA_FILES.items():
            out[name] = os.path.join(self["data_dir"], relative)
        # With local approval the tracker is an export, so it stays out of the resume repo.
        out["JOBSEARCH_TRACKER"] = os.path.join(
            self["data_dir" if self.local else "repo_dir"], "applications.yaml")
        return out


def config_path(explicit=None):
    """--config, then $JOBPIPE_CONFIG, then the per-user default."""
    chosen = explicit or os.environ.get(CONFIG_ENV) or DEFAULT_CONFIG
    return os.path.abspath(os.path.expanduser(chosen))


def _check(setting, value, base):
    """Return the normalised value or raise ValueError with the reason."""
    kind = setting.kind
    if kind == "bool":
        if not isinstance(value, bool):
            raise ValueError("must be true or false")
        return value
    if kind in ("count", "seconds"):
        allowed = int if kind == "count" else (int, float)
        if isinstance(value, bool) or not isinstance(value, allowed) \
                or not math.isfinite(value) or value < 0:
            raise ValueError("must be a %s of zero or more"
                             % ("whole number" if kind == "count" else "number"))
        return value
    if kind == "boards":
        if not isinstance(value, list) or any(v not in markets.BOARDS for v in value):
            raise ValueError("must be a list of: %s" % ", ".join(markets.BOARDS))
        return value
    if kind == "argv":
        if not isinstance(value, list) or not value or any(
                not isinstance(v, str) or "\0" in v for v in value) or not value[0].strip():
            raise ValueError("must be a list of words, starting with the program")
        return value
    if kind == "names":
        if not isinstance(value, list) or not value or any(
                not isinstance(v, str) or not v.strip() or "," in v for v in value):
            raise ValueError("must be a list of names without commas")
        return value
    if kind in ("hosts", "origins"):
        if not isinstance(value, list) or any(
                not isinstance(v, str) or not v.strip() or "\0" in v
                for v in value):
            raise ValueError("must be a list of %s" % kind)
        cleaned = []
        for item in value:
            text = item.strip()
            if kind == "hosts":
                if (text.endswith(":")
                        or any(ch in text for ch in "/?#@\\ \t\r\n,;%\"'()<>")):
                    raise ValueError("host entries must be host or host:port")
                candidate = text
                if not candidate.startswith("[") and candidate.count(":") > 1:
                    candidate = "[" + candidate + "]"
                try:
                    parsed = urlsplit("//" + candidate)
                    port = parsed.port
                except ValueError:
                    raise ValueError("host entries must be host or host:port") from None
                if (not parsed.hostname or parsed.username is not None
                        or parsed.password is not None or parsed.path != ""
                        or parsed.query or parsed.fragment
                        or (port is not None and not 1 <= port <= 65535)):
                    raise ValueError("host entries must be host or host:port")
                cleaned.append(text)
            else:
                if (text.endswith(":")
                        or any(ord(ch) < 32 or ord(ch) == 127 for ch in text)):
                    raise ValueError("origin entries must be http(s) origins")
                try:
                    parsed = urlsplit(text)
                    port = parsed.port
                except ValueError:
                    raise ValueError(
                        "origin entries must be http(s) origins") from None
                if (parsed.scheme not in ("http", "https") or not parsed.hostname
                        or parsed.username is not None
                        or parsed.password is not None
                        or parsed.path not in ("", "/") or parsed.query
                        or parsed.fragment
                        or (port is not None and not 1 <= port <= 65535)):
                    raise ValueError("origin entries must be http(s) origins")
                cleaned.append(text)
        return cleaned
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("must be non-empty text (quote it if it looks like a number)")
    value = value.strip()
    if kind == "fixed" and value != setting.default:
        raise ValueError("must be %s: the scripts read that path inside the resume "
                         "repo and cannot be pointed elsewhere yet" % setting.default)
    if kind == "choice" and value not in CHOICES[setting.key]:
        raise ValueError("must be one of: %s" % ", ".join(CHOICES[setting.key]))
    if kind == "path":
        return os.path.abspath(os.path.join(base, os.path.expanduser(value)))
    if kind == "slug" and not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
        raise ValueError("must be owner/repository")
    if kind == "url":
        url = urlsplit(value)
        if url.scheme not in ("http", "https") or not url.hostname:
            raise ValueError("must be an http(s) URL")
    if kind == "regex":
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError("is not a valid regular expression: %s" % exc) from None
    if value.startswith(("http://", "https://")) and "@" in urlsplit(value).netloc:
        raise ValueError("must not contain a username, password or token")
    return value


def _flatten(tree):
    """{'github': {'repo': x}} -> {'github.repo': x}, rejecting unknown keys."""
    known = {s.key for s in SETTINGS}
    sections = {key.split(".")[0] for key in known if "." in key}
    flat = {}
    for key, value in tree.items():
        if key in sections:
            if value is None:
                continue
            if key in SHORTHAND and isinstance(value, str):
                value = {SHORTHAND[key]: value}
            if not isinstance(value, dict):
                raise ConfigError("%s: must be a section with indented keys" % key)
            flat.update(("%s.%s" % (key, sub), v) for sub, v in value.items())
        else:
            flat[key] = value
    unknown = sorted(set(flat) - known)
    if unknown:
        raise ConfigError("unknown key: %s" % ", ".join(unknown))
    return flat


def from_dict(tree, path):
    """Validate a parsed mapping. ``path`` anchors relative paths and messages."""
    flat = _flatten(tree)
    base = os.path.dirname(os.path.abspath(path))
    values, market = {}, None
    if flat.get("market") is not None:
        try:
            market = markets.load(flat["market"], base)
        except ValueError as exc:
            raise ConfigError("market: %s" % exc) from None
    for setting in SETTINGS:
        value = flat.get(setting.key)
        if value is None and market:
            value = market.defaults.get(setting.key)
        if value is None:
            value = setting.default
        if value is not None:
            try:
                value = _check(setting, value, base)
            except ValueError as exc:
                raise ConfigError("%s: %s" % (setting.key, exc)) from None
        values[setting.key] = value
    if values["github.repo"] is None and values["approval"] == "github":
        raise ConfigError("github.repo: required, as owner/repository")
    if values["github.url"] is None and values["github.repo"]:
        values["github.url"] = "https://github.com/%s.git" % values["github.repo"]
    for name in ("gates", "companies"):
        if values[name] is None:
            values[name] = os.path.join(values["data_dir"], name + ".yaml")
    return Config(path, values, market)


def load(explicit=None):
    path = config_path(explicit)
    try:
        with open(path, encoding="utf-8") as fh:
            tree = miniyaml.parse(fh.read())
        return from_dict(tree, path)
    except FileNotFoundError:
        raise ConfigError("%s: not found; create it with 'jobpipe init'" % path) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError("%s: cannot read: %s" % (path, exc)) from None
    except ValueError as exc:  # YamlError and ConfigError
        raise ConfigError("%s: %s" % (path, exc)) from None
