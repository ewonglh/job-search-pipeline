"""Keep offline tests away from a user's jobpipe config, state and shadow DB.

Call ``isolate()`` once before importing ``queue`` or any script that resolves
the jobpipe config: it moves HOME and JOBPIPE_CONFIG to throwaway paths, clears
exported state variables, and leaves an absent config file so a default
``~/.config/jobpipe/config.yaml`` can never be read or write through.

Tests that run a subprocess can pass ``clean_env(root)`` instead of rebuilding
the same scrubbed environment by hand.
"""
import atexit
import os
import shutil
import tempfile

_ENV_PREFIXES = ("JOBPIPE_", "JOBSEARCH_", "NRIC_", "ORCA_")
_root = None


def clean_env(root):
    """A copy of os.environ with jobpipe state cleared and HOME under ``root``."""
    env = {name: value for name, value in os.environ.items()
           if not name.startswith(_ENV_PREFIXES)}
    home = os.path.join(root, "home")
    os.makedirs(home, exist_ok=True)
    env.update({
        "HOME": home,
        "USERPROFILE": home,
        "JOBPIPE_CONFIG": os.path.join(root, "config.yaml"),
    })
    return env


def _apply(root):
    env = clean_env(root)
    for name in tuple(os.environ):
        if name not in env:
            del os.environ[name]
    os.environ.update(env)


def isolate():
    """Move this process to throwaway HOME/config paths once; return the root."""
    global _root
    if _root is None:
        root = tempfile.mkdtemp(prefix="jobpipe-test-isolation-")
        atexit.register(shutil.rmtree, root, True)
        _apply(root)
        _root = root
    return _root
