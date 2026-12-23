"""Approval by merging a pull request. Reads GitHub through ``gh``; never merges."""
import json
import shutil
import subprocess

from jobpipe.adapters import FAIL, PASS, AdapterError
from jobpipe.adapters.vcs.protocol import ApprovalAdapter


def _gh(*args):
    return subprocess.run(["gh"] + list(args), capture_output=True, text=True, timeout=60)


def check_tools():
    out = []
    for name in ("git", "gh"):
        found = shutil.which(name)
        out.append((PASS if found else FAIL, name, "installed" if found else "not on PATH"))
    if not shutil.which("gh"):
        return out
    try:
        signed_in = _gh("auth", "status", "--hostname", "github.com").returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        signed_in = False
    # gh prints account names, so its output is not repeated here.
    out.append((PASS, "gh auth", "signed in to github.com") if signed_in
               else (FAIL, "gh auth", "not signed in or unreachable; run: gh auth login"))
    return out


class GitHubApproval(ApprovalAdapter):
    name = "github"

    def check(self):
        return check_tools()

    def pr_url(self, number):
        return "https://github.com/%s/pull/%d" % (self.config["github.repo"], number)

    def merged(self, number):
        """True when the owner has merged this pull request."""
        try:
            proc = _gh("pr", "view", str(int(number)), "--repo", self.config["github.repo"],
                       "--json", "state")
            if proc.returncode == 0:
                return json.loads(proc.stdout)["state"] == "MERGED"
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
            pass
        raise AdapterError("cannot read pull request %s; check 'gh auth status'" % number)

    def approve(self, conn, app_id, *, note="", use_master=False):
        """Say what is left to do. The merge is the approval, so nothing is recorded."""
        app = conn.execute("SELECT pr_number FROM applications WHERE id = ?", (app_id,)).fetchone()
        if app is None:
            raise AdapterError("application %s does not exist" % app_id)
        if not app["pr_number"]:
            raise AdapterError("application %s has no pull request; with 'approval: github' "
                               "you approve by merging one" % app_id)
        if self.merged(app["pr_number"]):
            raise AdapterError("%s is already merged; run: jobpipe enqueue"
                               % self.pr_url(app["pr_number"]))
        raise AdapterError("approve by merging %s, then run: jobpipe enqueue"
                           % self.pr_url(app["pr_number"]))
