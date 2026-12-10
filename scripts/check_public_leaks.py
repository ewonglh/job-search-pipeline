#!/usr/bin/env python3
"""Fail when tracked text files contain private host or personal data (stdlib only).

This repository is public. The check scans every file from ``git ls-files``
and reports:

  * ``home-path``: absolute home directories such as ``/home/<user>/``,
    ``/Users/<user>/`` or ``C:\\Users\\<user>\\``. Placeholder users in
    ``ALLOWED_HOME_USERS`` pass.
  * ``email``: addresses outside the reserved example domains in
    ``ALLOWED_EMAIL_DOMAINS``.
  * ``private-ip``: RFC 1918, carrier-grade NAT (Tailscale) and IPv6 unique
    local addresses.
  * ``denylist``: any term from the private denylist. Terms come from the
    ``JOBSEARCH_LEAK_DENYLIST`` environment variable (comma or newline
    separated), the file named by ``JOBSEARCH_LEAK_DENYLIST_FILE``, and the
    untracked ``.leak-denylist`` file at the repository root. The denylist
    holds private host names and usernames, so it must never be committed;
    the check fails if ``.leak-denylist`` is tracked.

Synthetic values that look private can be allowed per file in the tracked
``.leak-allowlist`` file, one ``<path> <value>`` pair per line. Denylist
matches cannot be allowed.

Reports never echo the matched text, so CI logs do not repeat the leak.

Run from anywhere inside the checkout: python3 check_public_leaks.py
Exit status: 0 clean, 1 findings, 2 usage or configuration error.
"""
from __future__ import annotations

import argparse
import ipaddress
import os
import re
import subprocess
import sys

DENYLIST_ENV = "JOBSEARCH_LEAK_DENYLIST"
DENYLIST_FILE_ENV = "JOBSEARCH_LEAK_DENYLIST_FILE"
DENYLIST_NAME = ".leak-denylist"
ALLOWLIST_NAME = ".leak-allowlist"
MIN_DENY_TERM = 3
BINARY_SNIFF = 8000
MAX_BYTES = 5 * 1024 * 1024

ALLOWED_HOME_USERS = {
    "example", "example-user", "user", "username", "runner", "you",
    "public", "shared", "default",
}

# RFC 2606 / RFC 6761 reserved names plus GitHub's no-reply relay.
ALLOWED_EMAIL_DOMAINS = {
    "example.com", "example.org", "example.net", "users.noreply.github.com",
}
ALLOWED_EMAIL_SUFFIXES = (".example", ".invalid", ".test", ".localhost")

PRIVATE_NETWORKS = [
    ipaddress.ip_network(n) for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10",
        "fc00::/7",
    )
]

_USER = r"([A-Za-z0-9._-]+)"
HOME_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9_.:-])/home/" + _USER + r"(?=/)"),
    re.compile(r"(?<![A-Za-z0-9_.:-])/Users/" + _USER + r"(?=/)"),
    re.compile(r"\b[A-Za-z]:(?:\\\\|\\|/)Users(?:\\\\|\\|/)" + _USER
               + r"(?=\\|/)", re.IGNORECASE),
]
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
    r"\.[A-Za-z]{2,})(?![A-Za-z0-9-])")
IPV4_RE = re.compile(r"(?<![0-9.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![0-9.])")
IPV6_ULA_RE = re.compile(r"(?<![0-9A-Fa-f:])f[cd][0-9A-Fa-f]{2}:[0-9A-Fa-f:]+",
                         re.IGNORECASE)


class Finding:
    __slots__ = ("path", "line", "col", "kind", "value")

    def __init__(self, path, line, col, kind, value):
        self.path, self.line, self.col = path, line, col
        self.kind, self.value = kind, value

    def report(self):
        # The value is deliberately left out of the report.
        return "%s:%d:%d: %s" % (self.path, self.line, self.col, self.kind)


def email_allowed(domain):
    domain = domain.lower()
    return domain in ALLOWED_EMAIL_DOMAINS or domain.endswith(ALLOWED_EMAIL_SUFFIXES)


def private_ip(text):
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return False
    return any(addr in net for net in PRIVATE_NETWORKS)


def parse_terms(text):
    terms = []
    for raw in re.split(r"[,\n]", text or ""):
        term = raw.strip()
        if term and not term.startswith("#"):
            terms.append(term)
    return terms


def load_denylist(root, environ):
    terms = parse_terms(environ.get(DENYLIST_ENV, ""))
    paths = [os.path.join(root, DENYLIST_NAME)]
    if environ.get(DENYLIST_FILE_ENV):
        paths.append(environ[DENYLIST_FILE_ENV])
    for path in paths:
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as fh:
                terms.extend(parse_terms(fh.read()))
    short = [t for t in terms if len(t) < MIN_DENY_TERM]
    if short:
        raise ValueError("denylist terms must be at least %d characters"
                         % MIN_DENY_TERM)
    return sorted({t.lower() for t in terms})


def load_allowlist(root):
    allowed = set()
    path = os.path.join(root, ALLOWLIST_NAME)
    if not os.path.isfile(path):
        return allowed
    with open(path, encoding="utf-8") as fh:
        for number, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(None, 1)
            if len(parts) != 2:
                raise ValueError("%s:%d: expected '<path> <value>'"
                                 % (ALLOWLIST_NAME, number))
            allowed.add((parts[0], parts[1].strip()))
    return allowed


def scan_text(path, text, denylist, allowlist):
    findings = []
    lowered_path = path.lower()
    for term in denylist:
        if term in lowered_path:
            findings.append(Finding(path, 0, 0, "denylist (file path)", term))
    pattern_checks = path != ALLOWLIST_NAME
    for number, line in enumerate(text.splitlines(), 1):
        lowered = line.lower()
        for term in denylist:
            col = lowered.find(term)
            if col != -1:
                findings.append(Finding(path, number, col + 1, "denylist", term))
        if not pattern_checks:
            continue
        candidates = []
        for pattern in HOME_PATTERNS:
            for m in pattern.finditer(line):
                if m.group(1).lower() not in ALLOWED_HOME_USERS:
                    candidates.append((m, "home-path"))
        for m in EMAIL_RE.finditer(line):
            if not email_allowed(m.group(1)):
                candidates.append((m, "email"))
        for m in IPV4_RE.finditer(line):
            if private_ip(m.group(0)):
                candidates.append((m, "private-ip"))
        for m in IPV6_ULA_RE.finditer(line):
            if private_ip(m.group(0).rstrip(":")):
                candidates.append((m, "private-ip"))
        for m, kind in candidates:
            if (path, m.group(0)) in allowlist:
                continue
            findings.append(Finding(path, number, m.start() + 1, kind, m.group(0)))
    return findings


def read_text(full_path):
    try:
        if os.path.getsize(full_path) > MAX_BYTES:
            return None
        with open(full_path, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    if b"\0" in data[:BINARY_SNIFF]:
        return None
    return data.decode("utf-8", errors="replace")


def scan_paths(root, paths, denylist, allowlist):
    findings = []
    for path in paths:
        text = read_text(os.path.join(root, path))
        if text is None:
            # Binary or unreadable: still check the file name itself.
            text = ""
        findings.extend(scan_text(path, text, denylist, allowlist))
    return findings


def git_root(start):
    out = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=start,
                         capture_output=True, text=True, check=True)
    return out.stdout.strip()


def tracked_files(root):
    out = subprocess.run(["git", "ls-files", "-z"], cwd=root,
                         capture_output=True, check=True)
    return [p.decode("utf-8", errors="replace")
            for p in out.stdout.split(b"\0") if p]


def main(argv=None, environ=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", help="repository root (default: git toplevel)")
    args = parser.parse_args(argv)
    environ = os.environ if environ is None else environ
    try:
        root = args.root or git_root(os.getcwd())
        paths = tracked_files(root)
        if DENYLIST_NAME in paths:
            print("%s is tracked; remove it from Git and keep it local"
                  % DENYLIST_NAME, file=sys.stderr)
            return 2
        denylist = load_denylist(root, environ)
        allowlist = load_allowlist(root)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        print("check_public_leaks: %s" % exc, file=sys.stderr)
        return 2
    findings = scan_paths(root, paths, denylist, allowlist)
    for finding in findings:
        print(finding.report())
    if findings:
        print("%d possible private-data leak(s) in tracked files. Replace them "
              "with placeholders such as /home/example-user/ or "
              "someone@example.com, or cite package@version-relative paths."
              % len(findings), file=sys.stderr)
        return 1
    print("no private paths, emails, IPs or denylisted names in %d tracked files"
          " (%d denylist terms)" % (len(paths), len(denylist)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
