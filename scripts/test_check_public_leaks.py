#!/usr/bin/env python3
"""Offline self-check for check_public_leaks.py.

Fake private values are assembled at runtime so this file never trips the
check it tests. No network. Run: python3 test_check_public_leaks.py
"""
import os
import subprocess
import sys
import tempfile

import check_public_leaks as c

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "check_public_leaks.py")

FAKE_USER = "jdoe" + "-fake"
FAKE_HOST = "quietbox" + "-fake"
FAKE_EMAIL = "jane.fake" + "@" + "mail-provider.com"
HOME_LINUX = "/ho" + "me/" + FAKE_USER + "/.npm-global/lib/x.mjs"
HOME_MAC = "/Us" + "ers/" + FAKE_USER + "/code/x.py"
HOME_WIN = "C:" + "\\Users\\" + FAKE_USER + "\\code\\x.py"
HOME_WIN_ESCAPED = "C:" + "\\\\Users\\\\" + FAKE_USER + "\\\\code"
HOME_WIN_SLASH = "C:" + "/Users/" + FAKE_USER + "/code"
LAN_IP = "192.168." + "7.20"
TAILNET_IP = "100.101." + "2.3"
ULA_IP = "fd7a:115c:" + "a1e0::1"


def kinds(text, path="docs/x.md", denylist=(), allowlist=frozenset()):
    return [f.kind for f in c.scan_text(path, text, list(denylist), set(allowlist))]


# Home directories: real-looking users fail, placeholders pass.
for planted in (HOME_LINUX, HOME_MAC, HOME_WIN, HOME_WIN_ESCAPED, HOME_WIN_SLASH):
    assert kinds("see `%s`" % planted) == ["home-path"], planted
for placeholder in ("/home/example-user/.config", "/home/runner/work/x",
                    "/home/<user>/x", "/home/$USER/x", "~/x",
                    "C:\\Users\\example-user\\x", "/Users/Shared/x"):
    assert kinds(placeholder) == [], placeholder
assert kinds("/opt/home/" + FAKE_USER) == []  # no trailing slash, no match

# Emails: reserved example domains pass, everything else fails.
assert kinds("mail " + FAKE_EMAIL) == ["email"]
for ok in ("someone@example.com", "synthetic@example.invalid",
           "a@atlas.example", "bot@users.noreply.github.com"):
    assert kinds(ok) == [], ok
for not_email in ("openclaw@2026.10.1", "react@18.3.1", "@types/node"):
    assert kinds(not_email) == [], not_email

# Private IPs fail; loopback, public and version strings pass.
for ip in (LAN_IP, "10.0." + "0.5", "172.20." + "1.1", TAILNET_IP, ULA_IP):
    assert kinds("host " + ip) == ["private-ip"], ip
for ok in ("127.0.0.1", "0.0.0.0", "8.8.8.8", "2026.10.1", "1.2.3.4.5",
           "999.1.1.1", "dead:beef"):
    assert kinds(ok) == [], ok

# Denylist: case-insensitive, applies to file paths, cannot be allowlisted.
assert kinds("runs on " + FAKE_HOST.upper(), denylist=[FAKE_HOST]) == ["denylist"]
assert kinds("", path="notes/" + FAKE_HOST + ".md", denylist=[FAKE_HOST]) == \
    ["denylist (file path)"]
assert kinds(FAKE_HOST, denylist=[FAKE_HOST],
             allowlist={("docs/x.md", FAKE_HOST)}) == ["denylist"]

# Allowlist is exact and scoped to one path.
allow = {("docs/x.md", LAN_IP)}
assert kinds("host " + LAN_IP, allowlist=allow) == []
assert kinds("host " + LAN_IP, path="docs/y.md", allowlist=allow) == ["private-ip"]

# Reports never echo the matched value.
report = c.scan_text("docs/x.md", HOME_LINUX + " " + FAKE_HOST, [FAKE_HOST],
                     set())
assert report and all(FAKE_HOST not in f.report() and FAKE_USER not in f.report()
                      for f in report)

# Denylist sources.
with tempfile.TemporaryDirectory() as root:
    with open(os.path.join(root, c.DENYLIST_NAME), "w", encoding="utf-8") as fh:
        fh.write("# private names\n" + FAKE_HOST + "\n")
    extra = os.path.join(root, "extra.txt")
    with open(extra, "w", encoding="utf-8") as fh:
        fh.write(FAKE_USER + "\n")
    terms = c.load_denylist(root, {c.DENYLIST_ENV: "Alpha-Box, beta-box",
                                   c.DENYLIST_FILE_ENV: extra})
    assert terms == sorted(["alpha-box", "beta-box", FAKE_HOST, FAKE_USER]), terms
    try:
        c.load_denylist(root, {c.DENYLIST_ENV: "ab"})
    except ValueError:
        pass
    else:
        raise AssertionError("short denylist term accepted")


# End to end against a throwaway Git repository.
def write(root, rel, text):
    full = os.path.join(root, rel)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w", encoding="utf-8") as fh:
        fh.write(text)


def run(root, **env_extra):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("JOBSEARCH_LEAK_")}
    env.update(env_extra)
    return subprocess.run([sys.executable, SCRIPT, "--root", root],
                          capture_output=True, text=True, env=env)


with tempfile.TemporaryDirectory() as root:
    subprocess.run(["git", "init", "-q", root], check=True)
    write(root, "docs/clean.md", "Cite `openclaw@2026.10.1: dist/x.mjs:1-2`.\n")
    write(root, "img.bin", "\0" + HOME_LINUX)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    proc = run(root)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # A planted fake path fails the check.
    write(root, "docs/leak.md", "Installed at `%s`.\n" % HOME_LINUX)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    proc = run(root)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "docs/leak.md:1:15: home-path" in proc.stdout, proc.stdout
    assert FAKE_USER not in proc.stdout + proc.stderr

    # Untracked files are ignored; denylisted names are caught via env.
    os.remove(os.path.join(root, "docs/leak.md"))
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    write(root, "scratch.md", HOME_LINUX)
    assert run(root).returncode == 0
    write(root, "docs/host.md", "Deployed on " + FAKE_HOST + ".\n")
    subprocess.run(["git", "add", "docs/host.md"], cwd=root, check=True)
    proc = run(root, JOBSEARCH_LEAK_DENYLIST=FAKE_HOST)
    assert proc.returncode == 1 and "docs/host.md:1:13: denylist" in proc.stdout
    assert FAKE_HOST not in proc.stdout + proc.stderr

    # Committing the denylist itself is a configuration error.
    write(root, c.DENYLIST_NAME, FAKE_HOST + "\n")
    subprocess.run(["git", "add", "-f", c.DENYLIST_NAME], cwd=root, check=True)
    assert run(root).returncode == 2

print("all assertions passed")
