"""Guard that offline tests cannot reach a default jobpipe config or shadow DB."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"

PROBE = """
import json, os, sys
sys.path.insert(0, sys.argv[1])
import shadow_mirror
before = shadow_mirror.database()
from test_isolation import isolate
root = isolate()
import config
import queue
after = shadow_mirror.database()
queue_path = os.path.join(root, "state", "queue.yaml")
queue.write_queue(queue_path, [])
print(json.dumps({
    "before": before,
    "after": after,
    "config_path": config.jobpipe_config_path(),
    "root": root,
    "queue_written": os.path.isfile(queue_path),
}))
"""


class DefaultConfigIsolationTests(unittest.TestCase):
    def test_isolated_test_run_ignores_default_config_shadow_db(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            default_dir = home / ".config" / "jobpipe"
            default_dir.mkdir(parents=True)
            sentinel = root / "sentinel.sqlite3"
            (default_dir / "config.yaml").write_text(
                "github:\n  repo: example-user/resume\n"
                "data_dir: %s\nshadow_db: %s\n" % (root / "state", sentinel),
                encoding="utf-8")
            env = {key: value for key, value in os.environ.items()
                   if not key.startswith(("JOBPIPE_", "JOBSEARCH_", "NRIC_", "ORCA_"))}
            env.update({"HOME": str(home), "USERPROFILE": str(home)})
            done = subprocess.run(
                [sys.executable, "-c", PROBE, str(SCRIPTS)],
                cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 0, done.stderr)
            result = json.loads(done.stdout)
            self.assertEqual(result["before"], str(sentinel))
            self.assertIsNone(result["after"])
            self.assertEqual(result["config_path"],
                             os.path.join(result["root"], "config.yaml"))
            self.assertTrue(result["queue_written"])
            self.assertFalse(sentinel.exists())
