"""The local flow from start to finish on made-up data, offline."""
import contextlib
import json
import os
import shlex
import tempfile
from datetime import date

from jobpipe.adapters import AdapterError

CONFIG = """market: generic
approval: local
agent: manual
notify: stdout
repo_dir: resume
data_dir: state
"""
PROFILE = """name: Sam Example
email: sam@example.com
work_authorisation_country: Portugal
skills: [python, sql]
"""
POSTINGS = [
    {"company": "Example Robotics", "role": "Software Engineer Intern", "location": "Lisbon",
     "link": "https://example.com/jobs/robotics-1", "source": "Careers page",
     "description": "Build and test Python tools for our robots."},
    {"company": "Example Maps", "role": "Data Intern", "location": "Porto",
     "link": "https://example.com/jobs/maps-7", "source": "Careers page",
     "description": "Clean map data with SQL."},
]


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def run(main, folder=None):
    """Drive ``main``, the real command line. Return 0 when every step succeeds."""
    with contextlib.ExitStack() as stack:
        if folder:
            root = os.path.abspath(os.path.expanduser(folder))
            if os.path.lexists(root):
                raise AdapterError("%s already exists; choose a new directory" % root)
            os.makedirs(root, mode=0o700)
        else:
            root = stack.enter_context(tempfile.TemporaryDirectory(prefix="jobpipe-demo-"))
        config = os.path.join(root, "config.yaml")
        postings = os.path.join(root, "postings.json")
        _write(config, CONFIG)
        _write(os.path.join(root, "resume", "master", "resume.tex"), "Sam Example, made-up resume\n")
        _write(os.path.join(root, "resume", "data", "profile.yaml"), PROFILE)
        _write(postings, json.dumps([dict(p, added=date.today().isoformat()) for p in POSTINGS]))
        for command in (
                ["init"], ["doctor"], ["seed", postings],
                ["approve", "1", "--use-master", "--note", "demo"],
                ["claim", "--owner", "demo"],
                ["submit", "1", "--evidence", "demo confirmation 0001"],
                ["export-tracker"], ["export-tracker", "--output", "-"], ["status"]):
            print("\n$ jobpipe " + " ".join(map(shlex.quote, command)), flush=True)
            code = main(command[:1] + ["--config", config] + command[1:])
            if code:
                print("demo: 'jobpipe %s' failed" % command[0])
                return code
        print("\ndemo finished; nothing was sent." + (" Files: %s" % root if folder else ""))
    return 0
