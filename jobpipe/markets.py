"""Market packs: named defaults for one job market.

A pack only fills in settings that config.yaml leaves out. ``market`` names a
pack shipped in ``markets/``, or gives the path of your own file, relative to
config.yaml.
"""
import os
import re

from jobpipe import miniyaml, paths

# Sources built into the scripts: the InternSG pages and the ATS adapters.
BOARDS = ("internsg", "ats")
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]*")
# key in the pack -> key in config.yaml
KEYS = {
    "boards": "discover.boards",
    "rubric": "rubric",
    "max_posting_age_days": "max_posting_age_days",
    "timezone": "timezone",
}
ELIGIBILITY = ("location_regex", "work_countries")
SCRIPTS = "scripts/"


class MarketError(ValueError):
    """The pack is missing or malformed."""


class Market:
    def __init__(self, name, path, description, defaults, work_countries):
        self.name = name
        self.path = path
        self.description = description
        self.defaults = defaults              # {key in config.yaml: value}
        self.work_countries = work_countries  # empty: no country is assumed


def names():
    return sorted(entry[:-5] for entry in os.listdir(paths.markets_dir())
                  if entry.endswith(".yaml") and not entry.endswith("-rubric.yaml"))


def _path(value, base):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise MarketError("must be the name or path of a market pack")
    value = value.strip()
    if NAME_RE.fullmatch(value):
        if value not in names():
            raise MarketError("unknown pack '%s'; shipped packs: %s" % (value, ", ".join(names())))
        return os.path.join(paths.markets_dir(), value + ".yaml")
    return os.path.abspath(os.path.join(base, os.path.expanduser(value)))


def load(value, base="."):
    """Return the named pack. Settings are checked later, like those in config.yaml."""
    path = _path(value, base)
    try:
        with open(path, encoding="utf-8") as fh:
            tree = miniyaml.parse(fh.read())
    except (OSError, UnicodeDecodeError) as exc:
        raise MarketError("%s: cannot read: %s" % (path, exc)) from None
    except miniyaml.YamlError as exc:
        raise MarketError("%s: %s" % (path, exc)) from None
    eligibility = tree.get("eligibility") or {}
    if not isinstance(eligibility, dict):
        raise MarketError("%s: eligibility must be a section with indented keys" % path)
    unknown = sorted(set(tree) - set(KEYS) - {"name", "description", "eligibility"})
    unknown += ["eligibility." + key for key in sorted(set(eligibility) - set(ELIGIBILITY))]
    if unknown:
        raise MarketError("%s: unknown key: %s" % (path, ", ".join(unknown)))
    if not isinstance(tree.get("name"), str):
        raise MarketError("%s: name is required" % path)
    countries = eligibility.get("work_countries") or []
    if not isinstance(countries, list) or not all(isinstance(c, str) for c in countries):
        raise MarketError("%s: eligibility.work_countries must be a list of countries" % path)

    defaults = {key: tree[name] for name, key in KEYS.items() if tree.get(name) is not None}
    if eligibility.get("location_regex") is not None:
        defaults["discover.location_regex"] = eligibility["location_regex"]
    if isinstance(defaults.get("rubric"), str):
        rubric = defaults["rubric"]
        root = paths.scripts_dir() if rubric.startswith(SCRIPTS) else os.path.dirname(path)
        if rubric.startswith(SCRIPTS):
            rubric = rubric[len(SCRIPTS):]
        defaults["rubric"] = os.path.abspath(os.path.join(root, os.path.expanduser(rubric)))
        if not os.path.isfile(defaults["rubric"]):
            raise MarketError("%s: rubric not found: %s" % (path, defaults["rubric"]))
    return Market(tree["name"], path, str(tree.get("description") or ""), defaults, countries)
