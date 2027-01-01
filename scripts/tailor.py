#!/usr/bin/env python3
"""Tailoring lane: turn new postings into agent work items (stdlib only).

This is the *mechanical* half of the resume-tailoring lane. It reads the
posting store (``data/postings.json``) and the application tracker
(``applications.yaml``) from a clone of your resume repo, selects postings
that are not yet in the tracker, fetches each job description over plain HTTP,
resolves the company's own apply URL when the page exposes it, and writes one
JSON *work item* per posting under ``JOBSEARCH_WORK`` (default
``~/.local/state/job-search-pipeline/work``).

The judgement half — selecting, rewriting and compressing resume evidence — is
an agent turn, not code. See README.md for the exact per-work-item procedure
and the tailoring doctrine repo (``JOBSEARCH_DOCTRINE_REPO``, optional).

Postings whose job description cannot be fetched are marked ``needs_jd`` and
skipped; the lane never guesses a description. LinkedIn pages are fetched over
plain HTTP first (the public job page embeds the description); if that yields
nothing usable the posting is marked ``needs_jd`` rather than driven through a
browser here. MyCareersFuture and Workday pages are JS shells, so their
description comes from the public jobs API detail endpoint instead; Workday's
cxs API is cookie-primed by the board adapter's listing POST.

Stdlib only (urllib, re, json, subprocess, datetime...). No secrets, no model
calls, no cron jobs created by this code.

Usage:
  tailor.py [--list] [--limit N] [--dry-run] [--json]
            [--repo DIR] [--work DIR]
"""
import argparse
import hashlib
import html as html_mod
import http.cookiejar
import ipaddress
import intake_reporting
import json
import os
from posting_guard import guard_text
import re
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from config import (default_repo_dir, default_runtime_path, float_setting,
                    github_repo_setting, path_setting, value_setting)
import eligibility as eligibility_mod

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = path_setting("JOBSEARCH_REPO", default_repo_dir())
WORK_DIR = path_setting("JOBSEARCH_WORK", default_runtime_path("work"))
GH_REPO = github_repo_setting("JOBSEARCH_GH_REPO", "your-user/your-resume-repo")
DOCTRINE_REPO = value_setting("JOBSEARCH_DOCTRINE_REPO",
                              "your-user/your-resume-tailor-doctrine")
BRANCH_PREFIX = "app/"
# One authoritative all-states PR index (see pr_index). Posting links that
# already shipped in a MERGED PR are in flight just like open ones; the
# open-only guard could not see them and re-tailored the same posting.
PR_INDEX_CACHE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "pr_index_cache.json")
PR_INDEX_TTL = 900
POSTINGS_PATH = "data/postings.json"
PROFILE_PATH = "data/profile.yaml"
TRACKER_PATH = "applications.yaml"
# Owner's deliberate skips (fit / eligibility), kept outside the resume repo
# because a skip is not a submission. Entries are shaped like tracker entries
# so the same key normalisation applies; see skipped.yaml for the fields.
SKIPPED_PATH = "skipped.yaml"
SKIPPED_FILE = path_setting("JOBSEARCH_SKIPPED", default_runtime_path("skipped.yaml"))
# Temporary posting gates (per-company caps with a known reset window).
GATE_FILE = path_setting("JOBSEARCH_GATES", os.path.join(HERE, "gates.yaml"))
QUEUE_FILE = path_setting("JOBSEARCH_QUEUE", default_runtime_path("queue.yaml"))
MASTER_PATH = "master/resume.tex"
CONTACT_URL = value_setting("JOBSEARCH_CONTACT_URL", "https://example.invalid/")
USER_AGENT = "job-search-tailor/1.0 (+%s)" % CONTACT_URL
SGT = timezone(timedelta(hours=8))
FETCH_SLEEP = float_setting("JOBSEARCH_TAILOR_SLEEP", 0.5)
FETCH_TIMEOUT = 30
RETRY_AFTER_CAP = 60.0
RETRYABLE_HTTP = (429, 500, 502, 503, 504)
MIN_JD_LEN = 200  # shorter extractions are treated as a failed fetch

# Company domains that are never the "apply" target (social / sharing / boards).
APPLY_HOST_SKIP_RE = re.compile(
    r"(internsg\.com|linkedin\.com|facebook\.com|twitter\.com|x\.com|"
    r"instagram\.com|whatsapp\.com|discord\.com|discord\.gg|reddit\.com|"
    r"line\.me|telegram\.me|t\.me|google\.com/maps|wa\.me|bit\.ly|"
    r"youtube\.com|tiktok\.com|licdn\.com|licdn\.cn|static\.)",
    re.I,
)
# Signals that an external link is the company's own application route.
APPLY_HINT_RE = re.compile(r"(career|apply|job|recruit|join|hiring|greenhouse|lever|workday|smartrecruiters|ashby)", re.I)
COVER_LETTER_RE = re.compile(r"\bcover(?:ing)?\s+letter\b", re.I)
CLOSED_POSTING_RES = (
    re.compile(r"\bno longer accepting (?:job )?applications\b", re.I),
    re.compile(r"\b(?:this|the) (?:job|position|role|posting|vacancy) "
               r"is no longer accepting applications\b", re.I),
    re.compile(r"\bapplications? (?:are|is) no longer being accepted\b", re.I),
    re.compile(r"\b(?:this|the) (?:job|position|role|posting|vacancy) "
               r"(?:is|has been|was|has now been) (?:closed|filled|cancelled|canceled)\b", re.I),
    re.compile(r"\b(?:this|the) (?:job|position|role|posting|vacancy) is no longer available\b", re.I),
    re.compile(r"\bapplications? for (?:this|the) (?:job|position|role) are closed\b", re.I),
)


# ---------------------------------------------------------------- yaml subset
def _strip_comment(line):
    out, quote = [], None
    for ch in line:
        if ch in "\"'":
            quote = None if quote == ch else (ch if quote is None else quote)
        if ch == "#" and quote is None:
            break
        out.append(ch)
    return "".join(out)


def _unq(v):
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    return v


def _scalar(v):
    v = v.strip()
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        return [] if not inner else [_unq(x.strip()) for x in inner.split(",")]
    if v.lower() in ("true", "false"):
        return v.lower() == "true"
    if v.lower() in ("null", "~", ""):
        return None
    return _unq(v)


def parse_yaml_map(text):
    """Minimal YAML subset: a top-level mapping of scalars (profile.yaml)."""
    out = {}
    for raw in text.splitlines():
        s = _strip_comment(raw).strip()
        if not s or s in ("---", "..."):
            continue
        if ":" in s:
            k, _, v = s.partition(":")
            out[k.strip()] = _scalar(v)
    return out


def parse_yaml_list(text):
    """Minimal YAML subset: a top-level list of mappings (applications.yaml).

    Supports ``- key: value`` list items, continuation ``key: value`` lines, and
    a bare ``[]`` empty list. Nested structures are not needed by the tracker.
    """
    items, cur = [], None
    for raw in text.splitlines():
        line = _strip_comment(raw)
        s = line.strip()
        if not s or s in ("---", "...", "[]"):
            continue
        if s.startswith("- "):
            cur = {}
            items.append(cur)
            s = s[2:].strip()
            if s:
                k, _, v = s.partition(":")
                cur[k.strip()] = _scalar(v)
        elif cur is not None and ":" in s:
            k, _, v = s.partition(":")
            cur[k.strip()] = _scalar(v)
    return items


# ---------------------------------------------------------------- helpers
def slugify(text, maxlen=60):
    text = html_mod.unescape(str(text or "")).lower()
    text = re.sub(r"[^a-z0-9]+", "-", text).strip("-")
    text = re.sub(r"-{2,}", "-", text)
    return (text[:maxlen].rstrip("-")) or "item"


def norm_text(s):
    return re.sub(r"\s+", " ", html_mod.unescape(s or "")).strip()


def is_explicitly_closed(text):
    """Only guarded, direct closure wording establishes a closed posting."""
    return bool(closed_posting_evidence(text))


def closed_posting_evidence(text):
    """Return the guarded closure phrase, or an empty string when unknown."""
    clean = guard_text(str(text or ""))["clean_text"]
    for pattern in CLOSED_POSTING_RES:
        match = pattern.search(clean)
        if match:
            return match.group(0)
    return ""


def guard_posting_metadata(posting):
    """Guard displayed posting metadata before it reaches a work item."""
    clean = {}
    findings = []
    verdicts = []
    for field in ("company", "role", "title", "location", "source"):
        result = guard_text(str(posting.get(field) or ""))
        clean[field] = result["clean_text"]
        findings.extend(result["findings"])
        verdicts.append(result["verdict"])
    verdict = "hostile" if "hostile" in verdicts else (
        "flagged" if "flagged" in verdicts else "clean")
    return clean, verdict, findings


def _public_ip(address):
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (ip.is_global and not ip.is_private and not ip.is_loopback
            and not ip.is_link_local and not ip.is_multicast
            and not ip.is_reserved and not ip.is_unspecified)


def _host_is_blocked(host):
    host = str(host or "").strip().strip("[]").rstrip(".").lower()
    if not host:
        return True
    if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return not _public_ip(host)


def validate_url(url):
    raw = str(url or "").strip()
    if not raw:
        raise ValueError("empty URL")
    if any(ch.isspace() for ch in raw):
        raise ValueError("URL contains whitespace")
    try:
        parts = urllib.parse.urlsplit(raw)
    except ValueError as exc:
        raise ValueError("malformed URL") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("unsupported URL scheme: %s" % (parts.scheme or "none"))
    if parts.username or parts.password:
        raise ValueError("URL credentials are not allowed")
    if not parts.hostname:
        raise ValueError("URL has no host")
    if _host_is_blocked(parts.hostname):
        raise ValueError("URL target host is not public")
    try:
        parts.port
    except ValueError as exc:
        raise ValueError("URL has an invalid port") from exc
    return raw


def validate_fetch_url(url):
    raw = validate_url(url)
    parts = urllib.parse.urlsplit(raw)
    host = parts.hostname
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
        return raw
    except ValueError:
        pass
    port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError("URL host cannot be resolved: %s" % host) from exc
    if not infos:
        raise ValueError("URL host resolved to no addresses: %s" % host)
    for info in infos:
        address = info[4][0]
        if not _public_ip(address):
            raise ValueError("URL host resolves to a non-public address")
    return raw


def normalize_url(url):
    from application_identity import normalize_posting_url
    normalized = normalize_posting_url(url)
    if not normalized:
        return ""
    try:
        validate_url(normalized)
    except ValueError:
        return ""
    return normalized


def _ssl_context():
    cafile = os.environ.get("SSL_CERT_FILE") or None
    try:
        return ssl.create_default_context(cafile=cafile)
    except Exception:
        return ssl.create_default_context()


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        validate_fetch_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch(url, timeout=30):
    url = validate_fetch_url(url)
    opener = urllib.request.build_opener(
        urllib.request.HTTPSHandler(context=_ssl_context()),
        _SafeRedirectHandler())
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener.open(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _retry_after(exc, default):
    try:
        ra = exc.headers.get("Retry-After")
    except Exception:
        return default
    try:
        return max(0.0, min(float(ra), RETRY_AFTER_CAP))
    except (TypeError, ValueError):
        return default


def fetch_jd_html(url, attempts=3, log=lambda *a: None, deadline=None, meta=None):
    """GET with bounded retries/backoff; honours Retry-After (capped at 60s).

    ``deadline`` is an absolute ``time.monotonic()`` timestamp. When given, an
    attempt's socket timeout is clamped to the remaining time and a retry wait
    that would reach the deadline stops the fetch instead of sleeping through
    it. ``meta`` (a dict, when given) receives ``http_status`` and ``error``.
    """
    def note(status=None, error=None):
        if not isinstance(meta, dict):
            return
        if status is not None:
            meta["http_status"] = status
        if error is not None:
            meta["error"] = error

    def remaining():
        return None if deadline is None else deadline - time.monotonic()

    def pause(wait):
        rem = remaining()
        if rem is not None and (rem <= 0 or wait >= rem):
            return False
        if wait > 0:
            time.sleep(wait)
        return True

    def attempt_timeout():
        rem = remaining()
        if rem is None:
            return FETCH_TIMEOUT
        return min(float(FETCH_TIMEOUT), rem)

    try:
        url = validate_url(url)
    except ValueError as exc:
        log(f"tailor: refusing unsafe URL {url}: {exc}")
        note(error="unsafe-url")
        return None
    last = None
    for i in range(attempts):
        rem = remaining()
        if rem is not None and rem <= 0:
            log(f"tailor: fetch budget exhausted for {url}")
            note(error="budget-exhausted")
            return None
        try:
            html = fetch(url, timeout=attempt_timeout())
            note(status=200)
            return html
        except ValueError as exc:
            log(f"tailor: refusing unsafe URL {url}: {exc}")
            note(error="unsafe-url")
            return None
        except urllib.error.HTTPError as exc:
            last = exc
            note(status=exc.code, error="HTTP %s" % exc.code)
            retryable = exc.code in RETRYABLE_HTTP
            wait = _retry_after(exc, 2.0 * (i + 1)) if retryable else 0
            if i < attempts - 1 and retryable:
                if not pause(wait):
                    log(f"tailor: fetch {exc.code} {url}; budget exhausted before retry")
                    note(error="budget-exhausted")
                    return None
                log(f"tailor: fetch {exc.code} {url}; retrying in {wait:.0f}s")
                continue
            log(f"tailor: fetch failed {url}: HTTP {exc.code}")
            return None
        except Exception as exc:  # noqa: BLE001 - network/parse failures are expected
            last = exc
            note(error=str(exc))
            if i < attempts - 1:
                if not pause(1.5 * (i + 1)):
                    log(f"tailor: fetch budget exhausted for {url}")
                    note(error="budget-exhausted")
                    return None
                continue
    log(f"tailor: fetch failed {url}: {last}")
    note(error=str(last))
    return None


def html_to_text(fragment):
    """Turn an HTML fragment into readable plain text, keeping list items."""
    s = fragment[0] if isinstance(fragment, tuple) else fragment
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<li\b[^>]*>", "\n- ", s, flags=re.I)
    s = re.sub(r"<br\b[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"</(p|div|h[1-6]|ul|ol|tr|dd|dt|section)\s*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html_mod.unescape(s)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.splitlines()]
    out, blank = [], False
    for ln in lines:
        if not ln:
            if not blank and out:
                out.append("")
            blank = True
            continue
        out.append(ln)
        blank = False
    return "\n".join(out).strip()


# ---------------------------------------------------------------- JD fetch
def _internsg_jd(html_text):
    """Return (jd_text, raw_block) for an InternSG job page."""
    m = re.search(
        r'class="inter-job-details-main-panel[^"]*"[^>]*>(.*?)'
        r'<div class="inter-job-details-main-panel-bottom',
        html_text, re.S)
    if not m:
        return None
    return html_to_text(m.group(1)), m.group(1)


def _linkedin_jd(html_text):
    """Return (jd_text, raw_block) for a public LinkedIn job page."""
    for cls in ("show-more-less-html__markup", "description__text",
                "jobs-description__content"):
        m = re.search(r'class="[^"]*' + re.escape(cls) + r'[^"]*"[^>]*>(.*?)</div>',
                      html_text, re.S)
        if m:
            text = html_to_text(m.group(1))
            if text:
                return text, m.group(1)
    return None


def _generic_jd(html_text):
    m = re.search(r"<body\b[^>]*>(.*)</body>", html_text, re.S | re.I)
    body = m.group(1) if m else html_text
    return html_to_text(body), body


def _extract_apply_url(html_text, posting_link, source):
    """Best-effort: the company's own apply/careers URL, if the page exposes it."""
    base_host = urllib.parse.urlsplit(posting_link).netloc.lower()
    candidates = []
    for m in re.finditer(r'<a\b([^>]*)>(.*?)</a>', html_text, re.S | re.I):
        href = re.search(r'href\s*=\s*"([^"]+)"', m.group(1))
        if not href:
            continue
        url = html_mod.unescape(href.group(1)).strip()
        if not url.startswith(("http://", "https://")):
            continue
        host = urllib.parse.urlsplit(url).netloc.lower()
        if host == base_host or APPLY_HOST_SKIP_RE.search(host):
            continue
        text = norm_text(m.group(2))
        score = 0
        if APPLY_HINT_RE.search(url):
            score += 2
        if APPLY_HINT_RE.search(text):
            score += 2
        if score:
            candidates.append((score, url, text))
    if not candidates:
        return None, None
    candidates.sort(key=lambda c: (-c[0], len(c[1])))
    _, url, text = candidates[0]
    src = "jds-link" if text else "jds-url"
    return normalize_url(url), src


WORKDAY_CXS_LIMIT = 5
WORKDAY_CXS_TIMEOUT = 25


def _workday_target(url):
    """Parse a canonical Workday posting link into its cxs API endpoints."""
    parts = urllib.parse.urlsplit(url or "")
    host = parts.netloc.lower()
    m = re.match(r"^([^.]+)\.(wd\d+)\.myworkdayjobs\.com$", host)
    path_m = re.match(r"^/([^/]+)/([^/]+)(/job/.+)$", parts.path)
    if not m or not path_m:
        return None
    tenant = m.group(1)
    _locale, site, job_path = path_m.group(1), path_m.group(2), path_m.group(3)
    base = f"https://{host}/wday/cxs/{tenant}/{site}"
    return {
        "tenant": tenant,
        "host": host,
        "site": site,
        "listing_url": base + "/jobs",
        "detail_url": base + job_path,
    }


def _workday_opener():
    """Opener whose cookie jar carries the listing POST's cookies to the GET."""
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
        urllib.request.HTTPSHandler(context=_ssl_context()),
        _SafeRedirectHandler())


def _workday_request(opener, url, data=None, timeout=WORKDAY_CXS_TIMEOUT,
                     log=lambda *a: None):
    """One normal cxs JSON call. A challenge, error or non-200 is a miss."""
    try:
        url = validate_fetch_url(url)
    except ValueError as exc:
        log(f"tailor: refusing unsafe URL {url}: {exc}")
        return None
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers)
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            text = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        log(f"tailor: Workday cxs HTTP {exc.code} {url}")
        return None
    except Exception as exc:  # noqa: BLE001 - network failures are expected
        log(f"tailor: Workday cxs fetch failed {url}: {exc}")
        return None
    if status != 200:
        log(f"tailor: Workday cxs unavailable {url} (HTTP {status})")
        return None
    if intake_reporting.is_challenge_response(text):
        # A challenge page is HTML, not JSON. Keep a real JSON answer even when
        # job prose happens to mention words like "captcha" or "access denied".
        try:
            json.loads(text)
        except ValueError:
            log(f"tailor: Workday cxs challenge response {url}")
            return None
    return text


def _workday_jd(url, log=lambda *a: None):
    """Return (jd_text, raw_block) for a Workday job posting.

    A Workday posting page is a JS shell: the HTML carries no description, so
    the generic extractor yields nothing and the posting dead-ends at
    needs_jd (measured 2026-10-31: Razer and CapitaLand rows, 16 KB of empty
    shell). The description lives behind the same cxs API the listing adapter
    uses: ``https://<tenant>.<wdN>.myworkdayjobs.com/wday/cxs/<tenant>/<site>
    /<externalPath>`` -> ``jobPostingInfo.jobDescription``. That endpoint
    answers a plain GET with a Cloudflare 429 challenge, so the session is
    first primed by the board adapter's small listing POST (cookies from its
    normal 200 response carry into the detail GET). A challenge or error on
    either call returns None; nothing is retried or worked around.
    """
    target = _workday_target(url)
    if not target:
        return None
    opener = _workday_opener()
    primed = _workday_request(
        opener, target["listing_url"],
        data={"appliedFacets": {}, "limit": WORKDAY_CXS_LIMIT,
              "offset": 0, "searchText": "intern"},
        log=log)
    if primed is None:
        return None
    body = _workday_request(opener, target["detail_url"], log=log)
    if body is None:
        return None
    try:
        data = json.loads(body)
    except Exception:  # noqa: BLE001 - a bad answer must fall through, not raise
        return None
    info = data.get("jobPostingInfo") if isinstance(data, dict) else None
    jd = (info or {}).get("jobDescription") or ""
    if not jd:
        return None
    text = html_to_text(jd)
    if not text:
        return None
    # The API answer is the description block itself: use it as the scope so
    # apply-link resolution cannot pick up page chrome (there is none).
    return text, jd


def _mcf_jd(url):
    """Return (jd_text, raw_block) for a MyCareersFuture posting.

    MyCareersFuture posting pages are JS single-page apps whose HTML carries no
    description. The public jobs API holds the authoritative HTML description
    keyed by the posting UUID, which is the suffix of the canonical job URL:
    ``https://api.mycareersfuture.gov.sg/v2/jobs/<uuid>`` -> ``description``.
    """
    parts = urllib.parse.urlsplit(url or "")
    host = parts.netloc.lower()
    if host not in ("www.mycareersfuture.gov.sg", "mycareersfuture.gov.sg"):
        return None
    m = re.search(r"([0-9a-f]{32})(?:[/?#]|$)", parts.path, re.I)
    if not m:
        return None
    uuid = m.group(1).lower()
    api = "https://api.mycareersfuture.gov.sg/v2/jobs/" + uuid
    try:
        data = json.loads(fetch(api, timeout=25))
    except Exception:  # noqa: BLE001 - a bad guess must fall through, not raise
        return None
    raw = data.get("description") if isinstance(data, dict) else None
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = html_to_text(raw)
    if not text:
        return None
    return text, raw


def _extract_jd(html_text, source, link=""):
    """Return (jd_text, scope_html) using the source-specific extractor first."""
    if source == "InternSG":
        got = _internsg_jd(html_text)
    elif source == "LinkedIn":
        got = _linkedin_jd(html_text)
    elif source == "MyCareersFuture":
        got = _mcf_jd(link)
    else:
        got = None
    if got and got[0] and (len(got[0]) >= MIN_JD_LEN or is_explicitly_closed(got[0])):
        return got
    if got is None and link:
        # Workday/other JS-shell posting pages: ask the ATS API instead of
        # accepting the empty shell the generic extractor would return.
        wd = _workday_jd(link)
        if wd and (len(wd[0]) >= MIN_JD_LEN or is_explicitly_closed(wd[0])):
            return wd
    generic = _generic_jd(html_text)
    if generic and generic[0] and (len(generic[0]) >= MIN_JD_LEN or is_explicitly_closed(generic[0])):
        return generic
    return got  # may be (short text, block) or None


def fetch_jd(posting):
    """Return dict(jd_text, apply_url, apply_url_source) or None on failure."""
    link = posting.get("link", "")
    source = posting.get("source", "")
    if source == "MyCareersFuture":
        # The page is a JS shell with no description; the API is the only
        # useful source, so do not spend a request (or retries) on the shell.
        html_text = ""
    elif source == "Workday" or _workday_target(link) is not None:
        # Same for Workday: the shell is behind Cloudflare and carries no
        # description, so go straight to the cookie-primed cxs API.
        html_text = ""
    else:
        html_text = fetch_jd_html(link)
        if html_text is None:
            return None
    got = _extract_jd(html_text, source, link=link)
    if not got:
        return None
    jd, scope_html = got
    if not jd or (len(jd) < MIN_JD_LEN and not is_explicitly_closed(jd)):
        return None
    # Resolve the company apply URL from the description block only, so page
    # chrome (share buttons, footer, Discord invites) is not mistaken for it.
    apply_url, apply_src = _extract_apply_url(scope_html, link, source)
    return {"jd_text": jd, "apply_url": apply_url, "apply_url_source": apply_src}


# ---------------------------------------------------------------- selection
def load_repo(repo_dir):
    postings_path = os.path.join(repo_dir, POSTINGS_PATH)
    profile_path = os.path.join(repo_dir, PROFILE_PATH)
    tracker_path = os.path.join(repo_dir, TRACKER_PATH)
    with open(postings_path, encoding="utf-8") as fh:
        postings = json.load(fh)
    profile = {}
    if os.path.isfile(profile_path):
        with open(profile_path, encoding="utf-8") as fh:
            profile = parse_yaml_map(fh.read())
    apps = []
    if os.path.isfile(tracker_path):
        with open(tracker_path, encoding="utf-8") as fh:
            import tracker_compat
            apps = tracker_compat.parse_application_tracker(
                fh.read(), allow_comment_only=True)
    return postings, profile, apps


def load_repo_inputs(repo_dir):
    """Load tailoring data with the exact profile/master source bytes."""
    postings_path = os.path.join(repo_dir, POSTINGS_PATH)
    profile_path = os.path.join(repo_dir, PROFILE_PATH)
    tracker_path = os.path.join(repo_dir, TRACKER_PATH)
    with open(postings_path, encoding="utf-8") as fh:
        postings = json.load(fh)
    profile = {}
    profile_source = None
    master_path = os.path.join(repo_dir, MASTER_PATH)
    master_source = None
    errors = {}
    try:
        with open(profile_path, "rb") as fh:
            profile_source = fh.read()
        profile = parse_yaml_map(profile_source.decode("utf-8"))
    except FileNotFoundError:
        errors["profile"] = "profile_unavailable"
    except (OSError, UnicodeDecodeError) as exc:
        errors["profile"] = "profile_read_failed"
    try:
        with open(master_path, "rb") as fh:
            master_source = fh.read()
    except FileNotFoundError:
        errors["master"] = "master_unavailable"
    except OSError:
        errors["master"] = "master_read_failed"
    if master_source is not None and not master_source.strip():
        errors["master"] = "master_empty"
    elif master_source is not None:
        try:
            master_source.decode("utf-8")
        except UnicodeDecodeError:
            errors["master"] = "master_decode_failed"
    apps = []
    if os.path.isfile(tracker_path):
        with open(tracker_path, encoding="utf-8") as fh:
            import tracker_compat
            apps = tracker_compat.parse_application_tracker(
                fh.read(), allow_comment_only=True)
    return postings, profile, apps, profile_source, master_source, errors


def tracker_keys(apps):
    """Prefer posting identity and keep name matching for unkeyed legacy rows."""
    links, names = set(), set()
    for a in apps:
        if not isinstance(a, dict):
            continue
        keys = _posting_lookup_keys(a)
        if keys:
            links.update(keys)
            continue
        names.update(_posting_names(a))
    return links, names


def _posting_lookup_keys(posting):
    from application_identity import internsg_link_key, posting_keys
    keys = {key.removeprefix("link:") for key in posting_keys(posting)}
    for link in list(keys):
        base = internsg_link_key(link)
        if base:
            keys.add(base)
    return keys


def _posting_names(posting):
    from application_identity import company_role_key
    names = set()
    key = company_role_key(posting)
    if key:
        names.add(key)
    company = norm_text(posting.get("company", "")).lower()
    role = norm_text(posting.get("role", "")).lower()
    if company or role:
        names.add(f"{company}|{role}")
    return names


def is_tracked(posting, links, names):
    if _posting_lookup_keys(posting) & links:
        return True
    return bool(_posting_names(posting) & names)


def load_skipped(path):
    """Parse skipped.yaml, or [] when absent/unreadable."""
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            entries = parse_yaml_list(fh.read())
    except Exception:
        return []
    return [e for e in entries if isinstance(e, dict)]


def load_queue_entries(path):
    """Parse the application queue store, or [] when absent/unreadable."""
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            entries = parse_yaml_list(fh.read())
    except Exception:
        return []
    return [e for e in entries if isinstance(e, dict) and e.get("pr_number")]


def is_generic_posting(posting):
    """True when the link is a search/listing page rather than a real posting.

    LinkedIn rows captured without their per-posting URL all normalise to the
    same ``/jobs/search`` link: it cannot be joined to an in-flight PR and its
    page text is search boilerplate, so tailoring it would mean inventing
    requirements. Such postings are routed to ``needs_jd`` instead.
    """

    parts = urllib.parse.urlsplit(str(posting.get("link") or ""))
    path = parts.path.lower()
    return parts.netloc.lower().endswith("linkedin.com") and (
        path.startswith("/jobs/search") or path.startswith("/jobs/browse"))


def load_ready_work_items(work_dir):
    """Ready work items already written to the work directory."""
    items = []
    if not work_dir or not os.path.isdir(work_dir):
        return items
    for name in sorted(os.listdir(work_dir)):
        if not name.endswith(".json") or name.startswith("_"):
            continue
        try:
            with open(os.path.join(work_dir, name), encoding="utf-8") as fh:
                item = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(item, dict) and item.get("status") == "ready":
            items.append(item)
    return items


def canonical_rank(posting):
    """Deterministic preference: non-generic, verified, earliest, clean link."""
    from application_identity import (internsg_link_key, normalize_posting_url,
                                      requisition_key)
    link = normalize_posting_url(posting.get("link"))
    added = str(posting.get("added") or "")
    return (is_generic_posting(posting), not requisition_key(posting),
            added == "", added, bool(internsg_link_key(link)), len(link), link)


def _same_duplicate_identity(left, right):
    """Same normalised employer+role, respecting verified requisitions."""
    from application_identity import company_role_key, requisition_key
    left_req, right_req = requisition_key(left), requisition_key(right)
    if left_req or right_req:
        return bool(left_req and right_req and left_req == right_req)
    left_key, right_key = company_role_key(left), company_role_key(right)
    return bool(left_key and left_key == right_key)


def _duplicate_clusters(indexed_postings):
    from application_identity import company_role_key, requisition_key
    verified = {}
    unverified = {}
    for index, posting in indexed_postings:
        req = requisition_key(posting)
        if req:
            # A verified requisition identifies the posting even when boards
            # render the role text differently.
            verified.setdefault(req, []).append((index, posting))
            continue
        key = company_role_key(posting)
        if key:
            unverified.setdefault(key, []).append((index, posting))
    clusters = [verified[req] for req in sorted(verified)]
    bucket_verified = {}
    for position, cluster in enumerate(clusters):
        for _index, posting in cluster:
            key = company_role_key(posting)
            if key:
                bucket_verified.setdefault(key, set()).add(position)
    for key in sorted(unverified):
        rows = unverified[key]
        targets = bucket_verified.get(key) or set()
        if len(targets) == 1:
            # An unverified row joins a verified requisition only when the
            # employer+role bucket holds exactly one verified requisition.
            clusters[next(iter(targets))].extend(rows)
        else:
            clusters.append(rows)
    return clusters


def partition_duplicates(postings, existing=()):
    """Split postings into canonical postings and duplicate pairs.

    Duplicate means the same normalised employer and role, except two
    verified requisition IDs never merge. ``existing`` holds ready work items;
    a different link for one of them is a duplicate, while the same link is
    kept so the item can be refreshed. Same-link postings with changed
    requisition evidence are skipped rather than creating a second ready item,
    and duplicate rows that would share a canonical work-item slug are skipped
    so a hold can never replace a ready item.
    """
    from application_identity import normalize_posting_url, requisition_key
    existing_rows = [row for row in existing if isinstance(row, dict)]
    suppressed = set()
    for index, posting in enumerate(postings):
        link = normalize_posting_url(posting.get("link"))
        if not link:
            continue
        prior = next((row for row in existing_rows
                      if normalize_posting_url(row.get("link")) == link), None)
        if prior is not None and not _same_duplicate_identity(posting, prior):
            # Newly verified requisition evidence may refresh an existing
            # unverified ready item with the same link.
            if not (requisition_key(posting) and not requisition_key(prior)):
                suppressed.add(index)
    active = [(index, posting) for index, posting in enumerate(postings)
              if index not in suppressed]
    duplicate_of = {}
    for cluster in _duplicate_clusters(active):
        cluster_reqs = {requisition_key(posting)
                        for _, posting in cluster} - {""}
        if cluster_reqs:
            req = next(iter(cluster_reqs))
            verified_links = {
                normalize_posting_url(posting.get("link"))
                for _, posting in cluster if requisition_key(posting)} - {""}
            prior = next((row for row in existing_rows
                          if requisition_key(row) == req), None)
            if prior is None:
                prior = next(
                    (row for row in existing_rows
                     if not requisition_key(row) and
                     normalize_posting_url(row.get("link")) in verified_links),
                    None)
        else:
            prior = next(
                (row for row in existing_rows
                 if not requisition_key(row) and
                 any(_same_duplicate_identity(posting, row)
                     for _, posting in cluster)), None)
        if prior is not None:
            prior_link = normalize_posting_url(prior.get("link"))
            same_link = [(index, posting) for index, posting in cluster
                         if normalize_posting_url(posting.get("link")) == prior_link]
            if not same_link:
                for index, _posting in cluster:
                    duplicate_of[index] = prior
                continue
            canonical_index, canonical_same = min(
                same_link, key=lambda pair: canonical_rank(pair[1]))
            same_indexes = {index for index, _posting in same_link}
            prior_verified = bool(requisition_key(prior))
            for index, _posting in cluster:
                if index == canonical_index:
                    continue
                if index in same_indexes or not prior_verified:
                    duplicate_of[index] = canonical_same
                else:
                    duplicate_of[index] = prior
            continue
        canonical_index, canonical_posting = min(
            cluster, key=lambda pair: canonical_rank(pair[1]))
        for index, _posting in cluster:
            if index != canonical_index:
                duplicate_of[index] = canonical_posting
    for index in list(duplicate_of):
        canonical = duplicate_of[index]
        duplicate_slug = work_slug(postings[index])
        canonical_slug = canonical.get("slug") if isinstance(canonical, dict) else ""
        if duplicate_slug == work_slug(canonical) or (
                canonical_slug and duplicate_slug == canonical_slug):
            suppressed.add(index)
            del duplicate_of[index]
    kept = [posting for index, posting in enumerate(postings)
            if index not in duplicate_of and index not in suppressed]
    duplicates = [(posting, duplicate_of[index])
                  for index, posting in enumerate(postings)
                  if index in duplicate_of]
    return kept, duplicates


def reuse_ready_slugs(selected, ready_items):
    """Keep an unverified ready item's slug when verified evidence arrives."""
    from application_identity import normalize_posting_url, requisition_key
    prior_by_link = {}
    for item in ready_items:
        if not isinstance(item, dict) or requisition_key(item):
            continue
        link = normalize_posting_url(item.get("link"))
        slug = str(item.get("slug") or "").strip()
        if link and slug and "/" not in slug and "\\" not in slug:
            prior_by_link.setdefault(link, slug)
    candidates = {}
    for index, (posting, slug) in enumerate(selected):
        link = normalize_posting_url(posting.get("link"))
        if requisition_key(posting) and link in prior_by_link:
            candidates.setdefault(link, []).append((index, posting, slug))
    remapped = {}
    for link in sorted(candidates):
        winner = min(candidates[link],
                     key=lambda item: (canonical_rank(item[1]), item[2]))
        remapped[winner[0]] = prior_by_link[link]
    mapped = []
    used = set()
    for index, (posting, slug) in enumerate(selected):
        target = remapped.get(index, slug)
        if target in used:
            target = slug
        if target in used:
            suffix = 2
            while "%s-%d" % (target, suffix) in used:
                suffix += 1
            target = "%s-%d" % (target, suffix)
        used.add(target)
        mapped.append((posting, target))
    return mapped


def duplicate_hold(posting, canonical):
    guarded, _verdict, _findings = guard_posting_metadata(posting)
    canonical = canonical if isinstance(canonical, dict) else {}
    canonical_guarded, _canonical_verdict, _canonical_findings = \
        guard_posting_metadata(canonical)
    return {
        "company": guarded.get("company", ""),
        "role": guarded.get("role", ""),
        "link": posting.get("link", ""),
        "slug": work_slug(posting),
        "status": "hold",
        "category": "duplicate",
        "reason": "duplicate_posting",
        "code": "duplicate_posting",
        "duplicate_of": normalize_url(canonical.get("link", "")),
        "duplicate_of_company": canonical_guarded.get("company", ""),
        "duplicate_of_role": canonical_guarded.get("role", ""),
        "eligibility_status": "not_checked",
    }


def select_postings(postings, apps, skipped=None, queue_items=None):
    """Postings that are neither already tracked nor owner-skipped.

    ``queue_items`` (queue.yaml entries) exclude postings already in the
    application pipeline: queued/in-progress items are pending submissions,
    and failed/skipped ones were already handled by the drain. Without this,
    a merged-and-queued posting re-emits as a "new" candidate every tailor
    run until its submission lands in the tracker (the apply-then-tailor
    timing leak, seen 2026-10-13..15).
    """
    links, names = tracker_keys(apps)
    if queue_items:
        q_links, q_names = tracker_keys(queue_items)
        links |= q_links
        names |= q_names
    selected = [p for p in postings if not is_tracked(p, links, names)]
    if skipped:
        s_links, s_names = tracker_keys(skipped)
        selected = [p for p in selected if not is_tracked(p, s_links, s_names)]
    return [p for p in selected if not gate_hold(p)]


def gate_hold(posting):
    """True when a company is under a temporary posting gate.

    Reads GATE_FILE (gates.yaml): entries shaped like tracker entries plus
    ``gate_until`` (ISO date). A posting whose company matches (or whose link
    host matches a listed host) is excluded from selection until that date.
    Used for per-company caps with a known reset (e.g. ByteDance/TikTok
    project application cap); delete the entry when the cap lifts.
    """
    gates = load_gates()
    if not gates:
        return False
    host = urllib.parse.urlsplit(str(posting.get("link") or "")).netloc.lower()
    for g in gates:
        until = str(g.get("gate_until") or "")
        if until and until < datetime.now().strftime("%Y-%m-%d"):
            continue
        g_host = str(g.get("host") or "").lower()
        g_names = g.get("company_aliases") or []
        if g_names:
            comp = norm_text(posting.get("company", "")).lower()
            if any(norm_text(a).lower() == comp for a in g_names):
                return True
        if g_host and (host == g_host or host.endswith("." + g_host)):
            return True
    return False


def load_gates(path=None):
    """Parse gates.yaml, or [] when absent/unreadable."""
    path = path or GATE_FILE
    if not os.path.isfile(path):
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            return [e for e in parse_yaml_list(fh.read()) if isinstance(e, dict)]
    except Exception:
        return []


# ---------------------------------------------------------------- in-flight
# "In flight" means the posting already has an **open PR** in the resume repo.
# A bare ``app/*`` branch with no open PR is deliberately NOT in flight: it must
# be completed (its PR opened) rather than skipped, or it would be stuck
# forever. The tracker entry ships inside each PR, so ``applications.yaml`` on
# ``main`` is empty until merge; we therefore read the tracker entry from each
# open-PR head branch (one posting per branch) and match postings by link or
# company|role. Matching on the branch *content* rather than the branch *name*
# avoids skipping a brand-new role at a company that already has a PR.
def company_slug(posting):
    return slugify(posting.get("company", ""))


def branch_matches_company(branch, slug):
    """True for ``app/<slug>`` or ``app/<slug>-<descriptor>``.

    The trailing ``-`` delimiter keeps ``app/sea`` from matching
    ``app/seattle-x`` while still catching role-suffixed branches such as
    ``app/one-tech-stop-pte-ltd-data-scientist-2``. Used only as a fallback for
    a branch whose tracker entry could not be read.
    """
    base = BRANCH_PREFIX + slug
    return bool(slug) and (branch == base or branch.startswith(base + "-"))


def is_app_branch(branch):
    """True for any ``app/*`` branch (parity with ``queue.is_app_branch``)."""
    return str(branch or "").startswith(BRANCH_PREFIX)


def _git(repo, *args, timeout=30):
    return subprocess.run(
        ["git", "-C", repo, "-c", "credential.helper=!gh auth git-credential", *args],
        capture_output=True, text=True, timeout=timeout)


def remote_app_branches(repo_dir, log=lambda *a: None):
    """Remote ``app/*`` branch names, or ``None`` when the check is unavailable."""
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        log(f"tailor: no clone at {repo_dir}; skipping branch check")
        return None
    try:
        proc = _git(repo_dir, "ls-remote", "--heads", "origin", "refs/heads/app/*")
    except Exception as exc:  # noqa: BLE001 - network/subprocess failures are expected
        log(f"tailor: branch check failed: {exc}")
        return None
    if proc.returncode != 0:
        log(f"tailor: branch check failed: {proc.stderr.strip() or proc.returncode}")
        return None
    names = set()
    for line in proc.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            names.add(parts[1][len("refs/heads/"):])
    return names


def open_pr_heads(log=lambda *a: None):
    """Head branch names of open PRs, or ``None`` when the check is unavailable."""
    try:
        proc = subprocess.run(
            ["gh", "pr", "list", "--repo", GH_REPO, "--state", "open",
             "--json", "headRefName,url", "--limit", "1000"],
            capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        log(f"tailor: PR check failed: {exc}")
        return None
    if proc.returncode != 0:
        log(f"tailor: PR check failed: {proc.stderr.strip() or proc.returncode}")
        return None
    try:
        return {p.get("headRefName", "") for p in json.loads(proc.stdout or "[]")}
    except ValueError:
        log("tailor: PR check returned invalid JSON")
        return None


def _body_links(body):
    """Normalised non-github posting URLs in a PR body (lowercased).

    Collect *every* posting URL, not just the first: a repost that a PR body
    lists as an alias ("same role re-listed at <url>") must count as in flight,
    otherwise each repost resurfaces as new work every run.
    """
    links = set()
    for m in re.finditer(r"https?://[^\s)\]<>{\"']+", str(body or "")):
        url = m.group(0)
        if "github.com" not in url:
            links.add(normalize_url(url))
    return links


def _read_pr_cache():
    try:
        with open(PR_INDEX_CACHE, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("items"), list) else None


def _write_pr_cache(fetched_at, items):
    """Atomic cache write: a temp file in the same dir, then ``os.replace``."""
    tmp = PR_INDEX_CACHE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"fetched_at": fetched_at, "items": items}, fh,
                      ensure_ascii=False)
            fh.write("\n")
        os.replace(tmp, PR_INDEX_CACHE)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _pr_index_from(items, stale, fetched_at):
    """Shape the guard view from raw PR rows.

    ``open_heads`` / ``open_links`` keep the old open-only semantics;
    ``merged_links`` and ``closed_links`` map a normalised posting link to the
    number of the PR that already carried it, which is what makes a shipped
    posting count as in flight.
    """
    open_heads, open_links, merged, closed = set(), set(), {}, {}
    for p in items:
        if not isinstance(p, dict) or not is_app_branch(p.get("headRefName", "")):
            continue
        state = str(p.get("state") or "").upper()
        number = int(p.get("number") or 0)
        if state == "OPEN":
            open_heads.add(p.get("headRefName", ""))
        bucket = None
        if state == "MERGED":
            bucket = merged
        elif state == "CLOSED":
            bucket = closed
        for link in _body_links(p.get("body")):
            if state == "OPEN":
                open_links.add(link)
            if bucket is not None:
                bucket.setdefault(link, number)
    return {"open_heads": open_heads, "open_links": open_links,
            "merged_links": merged, "closed_links": closed,
            "stale": bool(stale), "fetched_at": fetched_at}


def pr_index(log=lambda *a: None, refresh=False):
    """One cached, authoritative view of the repo's PRs in every state.

    Returns a dict with ``open_heads``, ``open_links``, ``merged_links``,
    ``closed_links``, ``stale`` and ``fetched_at``, or ``None`` when GitHub
    cannot be reached and no cache exists (callers then warn and proceed, as
    before). Read-through cache at ``PR_INDEX_CACHE`` with ``PR_INDEX_TTL``;
    ``refresh=True`` bypasses it. On failure the cached value is returned with
    ``stale=True`` so a transient gh outage cannot resurrect shipped postings.
    """
    cached = None if refresh else _read_pr_cache()
    if cached is not None:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(
                str(cached.get("fetched_at")).replace("Z", "+00:00"))).total_seconds()
        except ValueError:
            age = PR_INDEX_TTL + 1
        if age < PR_INDEX_TTL:
            return _pr_index_from(cached["items"], False, cached.get("fetched_at"))
    try:
        proc = subprocess.run(
            ["gh", "pr", "list", "--repo", GH_REPO, "--state", "all",
             "--json", "number,state,headRefName,body,mergedAt,url",
             "--limit", "1000"],
            capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"gh exit {proc.returncode}")
        items = json.loads(proc.stdout or "[]")
        if not isinstance(items, list):
            raise RuntimeError("gh returned non-list JSON")
    except Exception as exc:  # noqa: BLE001 - gh/network failures are expected
        cached = _read_pr_cache()
        if cached is None:
            log(f"tailor: PR check failed: {exc}")
            return None
        log(f"tailor: WARNING PR index unavailable ({exc}); using cached index "
            f"from {cached.get('fetched_at')}")
        return _pr_index_from(cached["items"], True, cached.get("fetched_at"))
    fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    _write_pr_cache(fetched_at, items)
    return _pr_index_from(items, False, fetched_at)


def open_pr_body_links(log=lambda *a: None):
    """Normalised posting links from open-PR bodies, or ``None`` when down.

    Since 2026-10-08 tailor PRs carry the posting link in the body (first bare
    URL, per TAILOR_BRIEF.md) and never edit ``applications.yaml`` — so the
    body is the primary in-flight key; branch trackers remain a legacy
    fallback.
    """
    try:
        proc = subprocess.run(
            ["gh", "pr", "list", "--repo", GH_REPO, "--state", "open",
             "--json", "headRefName,body", "--limit", "1000"],
            capture_output=True, text=True, timeout=60)
    except Exception as exc:  # noqa: BLE001
        log(f"tailor: PR check failed: {exc}")
        return None
    if proc.returncode != 0:
        log(f"tailor: PR check failed: {proc.stderr.strip() or proc.returncode}")
        return None
    try:
        prs = json.loads(proc.stdout or "[]")
    except ValueError:
        log("tailor: PR check returned invalid JSON")
        return None
    links = set()
    for p in prs:
        if not isinstance(p, dict) or not is_app_branch(p.get("headRefName", "")):
            continue
        links |= _body_links(p.get("body"))
    return links


def ensure_app_refs(repo_dir, log=lambda *a: None):
    """Fetch remote ``app/*`` branches into ``refs/remotes/origin/app/*``.

    Best-effort: existing refs are still usable if the fetch fails.
    """
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        return False
    try:
        proc = _git(repo_dir, "fetch", "--quiet", "--no-tags", "origin",
                    f"+refs/heads/{BRANCH_PREFIX}*:refs/remotes/origin/{BRANCH_PREFIX}*")
    except Exception as exc:  # noqa: BLE001
        log(f"tailor: fetch of app/* failed: {exc}")
        return False
    if proc.returncode != 0:
        log(f"tailor: fetch of app/* failed: {proc.stderr.strip() or proc.returncode}")
        return False
    return True


def branch_tracker_entries(repo_dir, branch, log=lambda *a: None):
    """Parsed ``applications.yaml`` entries on a remote-tracking branch, or None."""
    proc = _git(repo_dir, "show", f"origin/{branch}:{TRACKER_PATH}")
    if proc.returncode != 0:
        return None
    try:
        import tracker_compat
        return tracker_compat.parse_application_tracker(
            proc.stdout, allow_comment_only=True)
    except Exception:  # noqa: BLE001
        return None


def in_flight_tracker(repo_dir, open_heads, log=lambda *a: None):
    """Collect tracker keys from open-PR head branches.

    Returns ``(links, names, unreadable)`` where ``unreadable`` lists branches
    whose tracker entry could not be read (matched conservatively by company).
    """
    links, names, unreadable = set(), set(), []
    for b in sorted(open_heads):
        entries = branch_tracker_entries(repo_dir, b, log)
        if entries is None:
            unreadable.append(b)
            continue
        branch_links, branch_names = tracker_keys(entries)
        links.update(branch_links)
        names.update(branch_names)
    return links, names, unreadable


def posting_in_flight(posting, links, names, unreadable):
    """True when the posting already has an open PR."""
    if _posting_lookup_keys(posting) & links:
        return True
    if _posting_names(posting) & names:
        return True
    return any(branch_matches_company(b, company_slug(posting)) for b in unreadable)


def partition_inflight(selected, links, names, unreadable=()):
    """Split ``[(posting, slug)]`` into (ready, skipped) by open PRs."""
    ready, skipped = [], []
    for posting, slug in selected:
        target = skipped if posting_in_flight(posting, links, names, unreadable) else ready
        target.append((posting, slug))
    return ready, skipped


def bare_app_branches(repo_dir, open_heads, log=lambda *a: None):
    """``app/*`` branches with no open PR: they need a PR, not a skip."""
    branches = remote_app_branches(repo_dir, log)
    if branches is None:
        return None
    return sorted(b for b in branches if b not in open_heads)


def work_slug(posting):
    """Derive a work filename and branch slug from its requisition."""
    from application_identity import application_id
    base = f"{slugify(posting.get('company', ''))}-{slugify(posting.get('role', ''))}"
    return f"{base}-{_digest_bytes(application_id(posting).encode('utf-8'))[:12]}"


def assign_slugs(selected):
    """Derive filenames that remain stable across independent runs."""
    return [(posting, work_slug(posting)) for posting in selected]


# ---------------------------------------------------------------- work items
def _digest_bytes(value):
    return hashlib.sha256(value).hexdigest()


def build_work_item(posting, slug, jd, profile, profile_source,
                    master_source, eligibility_result, guarded_posting):
    from application_identity import identity_evidence
    eligibility_provenance = eligibility_result.get("provenance", {})
    return {
        **identity_evidence(posting),
        "slug": slug,
        "company": guarded_posting.get("company", posting.get("company", "")),
        "role": guarded_posting.get("role", posting.get("role", "")),
        "title": guarded_posting.get("title", posting.get("title", "")),
        "link": posting.get("link", ""),
        "source": guarded_posting.get("source", posting.get("source", "")),
        "location": guarded_posting.get("location", posting.get("location", "")),
        "posted": posting.get("posted", ""),
        "status": "ready",
        "jd_text": jd["jd_text"],
        "apply_url": posting.get("apply_url") or jd.get("apply_url"),
        "apply_url_source": jd.get("apply_url_source"),
        "cover_letter_requested": bool(COVER_LETTER_RE.search(jd["jd_text"])),
        "profile": profile,
        "doctrine_repo": DOCTRINE_REPO,
        "master": MASTER_PATH,
        "eligibility_posting": {
            "role": guarded_posting.get("role", ""),
            "title": guarded_posting.get("title", ""),
        },
        "eligibility": eligibility_result,
        "input_provenance": {
            "profile_sha256": _digest_bytes(profile_source),
            "master_sha256": _digest_bytes(master_source),
            "jd_sha256": eligibility_provenance.get("jd_sha256"),
            "role_title_sha256": eligibility_provenance.get("posting_metadata_sha256"),
            "combined_text_sha256": eligibility_provenance.get("evaluated_text_sha256"),
        },
        "generated_at": datetime.now(SGT).isoformat(timespec="seconds"),
    }


def write_work_item(work_dir, slug, item):
    os.makedirs(work_dir, exist_ok=True)
    path = os.path.join(work_dir, slug + ".json")
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(item, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(path + ".tmp", path)
    return path


def _record_eligibility(work_dir, slug, posting, decision):
    from application_identity import application_id
    record = {"application_id": application_id(posting), "decision": decision}
    encoded = json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8")
    digest = _digest_bytes(encoded)
    relative = os.path.join("_eligibility", slug, digest + ".json")
    if not os.path.isfile(os.path.join(work_dir, relative)):
        write_work_item(os.path.join(work_dir, "_eligibility", slug), digest, record)
    return relative.replace(os.sep, "/")


def retain_eligibility_decision(work_dir, slug, posting, decision):
    """Keep one record per posting decision as policy and evidence change."""
    try:
        with open(os.path.join(work_dir, slug + ".json"), encoding="utf-8") as fh:
            previous = json.load(fh)
    except FileNotFoundError:
        previous = {}
    if isinstance(previous.get("eligibility"), dict) and not previous.get("eligibility_decision_ref"):
        _record_eligibility(work_dir, slug, posting, previous["eligibility"])
    return _record_eligibility(work_dir, slug, posting, decision)


def write_needs_jd(work_dir, pending):
    """Write the legacy hold-list path with explicit review-required status."""
    os.makedirs(work_dir, exist_ok=True)
    path = os.path.join(work_dir, "_needs_jd.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump({"status": "review_required",
                   "generated_at": datetime.now(SGT).isoformat(timespec="seconds"),
                   "count": len(pending), "postings": pending}, fh, indent=2,
                  ensure_ascii=False)
        fh.write("\n")
    return path


# ---------------------------------------------------------------- cli
def build_parser():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", action="store_true",
                    help="list candidate postings (not yet tracked); no fetch, no writes")
    ap.add_argument("--limit", type=int, default=0,
                    help="at most N work items (0 = all)")
    ap.add_argument("--dry-run", action="store_true",
                    help="fetch + resolve everything but write no work-item files")
    ap.add_argument("--force", action="store_true",
                    help="ignore existing app/* branches and open PRs (deliberate re-tailor)")
    ap.add_argument("--json", action="store_true",
                    help="emit work items / candidates as JSON on stdout")
    ap.add_argument("--repo", default=REPO_DIR, help="resume clone path")
    ap.add_argument("--work", default=WORK_DIR, help="work-item output directory")
    ap.add_argument("--skipped", default=SKIPPED_FILE,
                    help="owner-skip list to exclude from selection")
    ap.add_argument("--queue", default=QUEUE_FILE,
                    help="application queue store; its postings are excluded "
                         "from selection (empty/missing file = no-op)")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    log = lambda *a: print(*a, file=sys.stderr)

    postings, profile, apps, profile_source, master_source, input_errors = \
        load_repo_inputs(args.repo)
    skipped_entries = load_skipped(args.skipped)
    queue_entries = load_queue_entries(args.queue)
    ready_items = load_ready_work_items(args.work)
    canonical_postings, duplicate_pairs = partition_duplicates(
        postings, ready_items)
    store_ids = {id(p) for p in postings}
    duplicate_check = []
    checked_ids = set()
    for posting, canonical in duplicate_pairs:
        for row in (posting, canonical if id(canonical) in store_ids else None):
            if row is not None and id(row) not in checked_ids:
                checked_ids.add(id(row))
                duplicate_check.append(row)
    if duplicate_check:
        handled_ids = {id(p) for p in select_postings(
            duplicate_check, apps, skipped_entries, queue_entries)}
        duplicate_pairs = [
            (posting, canonical) for posting, canonical in duplicate_pairs
            if id(posting) in handled_ids and
            (id(canonical) not in store_ids or id(canonical) in handled_ids)]
    selected = reuse_ready_slugs(assign_slugs(
        select_postings(canonical_postings, apps, skipped_entries,
                        queue_entries)), ready_items)

    # Skip postings that already have an OPEN PR. The tracker entry ships inside
    # each PR, so applications.yaml on main stays empty until merge; reading the
    # open-PR head branches is what keeps repeated runs idempotent. A bare app/*
    # branch (no open PR) is completed, not skipped.
    skipped_inflight, bare = [], []
    if args.force:
        log("tailor: --force set; ignoring open PRs")
    else:
        # One all-states index: an OPEN PR means the work is in flight, and a
        # MERGED/CLOSED one carrying the same posting link means this posting
        # already shipped (the queue or the tracker may still be catching up).
        # Open-only listing missed the second case and re-tailored the posting.
        index = pr_index(log)
        if index is None:
            log("tailor: WARNING in-flight check unavailable; open PRs could not be detected")
        else:
            open_heads = index["open_heads"]
            ensure_app_refs(args.repo, log)
            links, names, unreadable = in_flight_tracker(args.repo, open_heads, log)
            # Primary key since 2026-10-08: the PR body's posting link (the
            # branches carry variants only). Legacy branch trackers and the
            # company-name fallback for unreadable branches still apply.
            links |= index["open_links"]
            dup = sorted(set(index["merged_links"]) & set(index["closed_links"]))
            settled = dict(index["merged_links"])
            for link, number in index["closed_links"].items():
                settled.setdefault(link, number)
            before = len(links)
            links |= set(settled)
            if len(links) > before:
                log(f"tailor: NOTE {len(links) - before} posting link(s) already "
                    f"carried by a merged/closed PR count as in flight")
            if dup:
                log(f"tailor: NOTE {len(dup)} link(s) appear in both a merged and a "
                    "closed PR")
            if unreadable:
                log(f"tailor: NOTE could not read the tracker entry for "
                    f"{len(unreadable)} open-PR branch(es); matching those by company name")
            selected, skipped_inflight = partition_inflight(selected, links, names, unreadable)
            duplicate_pairs = [
                (posting, canonical) for posting, canonical in duplicate_pairs
                if not posting_in_flight(posting, links, names, unreadable)
                and not (isinstance(canonical, dict) and
                         posting_in_flight(canonical, links, names, unreadable))]
            if skipped_inflight:
                log(f"tailor: skipped {len(skipped_inflight)} posting(s) already in flight; "
                    f"use --force to re-tailor")
            bare = bare_app_branches(args.repo, open_heads, log) or []
            if bare:
                log(f"tailor: NOTE {len(bare)} app/* branch(es) have no open PR and will be "
                    f"completed (PR opened) rather than skipped: {', '.join(bare)}")

    kept_slugs = {work_slug(p) for p in canonical_postings}
    kept_slugs |= {slug for _posting, slug in selected}
    duplicate_pairs = [
        (posting, canonical) for posting, canonical in duplicate_pairs
        if work_slug(posting) not in kept_slugs
        and work_slug(posting) != work_slug(canonical)]
    duplicate_holds = [duplicate_hold(posting, canonical)
                       for posting, canonical in duplicate_pairs]
    if duplicate_holds:
        log(f"tailor: skipped {len(duplicate_holds)} duplicate posting(s)")

    generic = [(p, s) for (p, s) in selected if is_generic_posting(p)]
    if generic:
        log(f"tailor: NOTE {len(generic)} posting(s) carry a generic search/listing "
            "URL with no per-posting page; routing them to needs_jd")
        selected = [(p, s) for (p, s) in selected if not is_generic_posting(p)]

    if args.limit and args.limit > 0:
        selected = selected[:args.limit]

    if args.list:
        if args.json:
            print(json.dumps([{"company": p.get("company"), "role": p.get("role"),
                               "link": p.get("link"), "slug": s}
                              for p, s in selected], indent=2, ensure_ascii=False))
        else:
            for p, s in selected:
                print(f"{p.get('company')} · {p.get('role')} · {p.get('link')}")
        log(f"tailor: {len(postings)} posting(s) in store, {len(apps)} tracked, "
            f"{len(skipped_entries)} owner-skipped, {len(queue_entries)} in queue, "
            f"{len(skipped_inflight)} with an open PR, {len(bare)} bare branch(es), "
            f"{len(generic)} generic-link, {len(duplicate_holds)} duplicate, "
            f"{len(selected)} candidate(s)")
        return 0

    created, pending, items = [], list(duplicate_holds), []
    for p, slug in generic:
        safe_metadata, metadata_verdict, metadata_findings = guard_posting_metadata(p)
        pending.append({"company": safe_metadata.get("company", ""),
                        "role": safe_metadata.get("role", ""),
                        "link": p.get("link"), "slug": slug,
                        "status": "hold",
                        "category": "content" if metadata_verdict == "hostile"
                        else "infrastructure",
                        "reason": "guard_hostile" if metadata_verdict == "hostile"
                        else "generic-link",
                        "code": "guard_hostile" if metadata_verdict == "hostile"
                        else "generic_link",
                        "eligibility_status": "unknown",
                        "findings": [{key: finding.get(key) for key in ("kind", "line")}
                                     for finding in metadata_findings]
                        if metadata_verdict == "hostile" else []})
    for i, (p, slug) in enumerate(selected):
        guarded_posting, metadata_verdict, metadata_findings = guard_posting_metadata(p)
        if metadata_verdict == "hostile":
            safe_findings = [{key: finding.get(key) for key in ("kind", "line")}
                             for finding in metadata_findings]
            pending.append({"company": guarded_posting.get("company", ""),
                            "role": guarded_posting.get("role", ""),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "content",
                            "reason": "guard_hostile", "code": "guard_hostile",
                            "verdict": "hostile", "findings": safe_findings})
            log(f"tailor: hold      {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')} (guard_hostile metadata)")
            continue
        if input_errors:
            error_codes = sorted(input_errors.values())
            pending.append({"company": p.get("company"), "role": p.get("role"),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "infrastructure",
                            "reason": "required-input-unavailable",
                            "code": "tailoring_input_unavailable",
                            "causes": error_codes,
                            "eligibility_status": "unknown" if "profile" in input_errors
                            else "not_checked"})
            log(f"tailor: hold      {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')} "
                "(required input unavailable)")
            continue
        jd = fetch_jd(p)
        if jd is None:
            pending.append({"company": guarded_posting.get("company", ""),
                            "role": guarded_posting.get("role", ""),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "infrastructure",
                            "reason": "jd-unavailable", "code": "jd_unavailable",
                            "eligibility_status": "unknown"})
            log(f"tailor: needs_jd  {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')}")
            continue
        # Posting-integrity gate: JD text is stranger-written and flows into
        # agent contexts, so the work item carries only the sanitized text
        # plus its guard summary. Hostile postings are never tailored.
        guard = guard_text(jd["jd_text"])
        jd["jd_text"] = guard["clean_text"]
        jd_guard = {"verdict": guard["verdict"],
                    "n_findings": len(guard["findings"]),
                    "kinds": sorted({f["kind"] for f in guard["findings"]})}
        jd_guard["metadata_verdict"] = metadata_verdict
        jd_guard["metadata_n_findings"] = len(metadata_findings)
        jd_guard["metadata_kinds"] = sorted({f["kind"] for f in metadata_findings})
        log(f"tailor: guard {guard['verdict']} {slug} "
            f"({len(guard['findings'])} findings; metadata {metadata_verdict})")
        if guard["verdict"] == "hostile":
            hostile_findings = [{key: finding.get(key) for key in ("kind", "line")}
                                for finding in list(guard["findings"]) + metadata_findings]
            pending.append({"company": guarded_posting.get("company", ""),
                            "role": guarded_posting.get("role", ""),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "content",
                            "reason": "guard_hostile", "code": "guard_hostile",
                            "verdict": "hostile", "findings": hostile_findings})
            log(f"tailor: needs_jd  {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')} "
                "(guard_hostile)")
            continue

        closure_text = "\n".join((guarded_posting.get("role", ""),
                                   guarded_posting.get("title", ""), jd["jd_text"]))
        closure_evidence = closed_posting_evidence(closure_text)
        if closure_evidence:
            pending.append({"company": guarded_posting.get("company", ""),
                            "role": guarded_posting.get("role", ""),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "closure",
                            "reason": "posting-closed", "code": "posting_closed",
                            "closure_evidence": closure_evidence})
            log(f"tailor: hold      {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')} "
                "(posting_closed)")
            continue

        eligibility_result = eligibility_mod.evaluate(
            guarded_posting, profile, jd["jd_text"], profile_source)
        decision_ref = None
        if not args.dry_run:
            decision_ref = retain_eligibility_decision(args.work, slug, p, eligibility_result)
        if eligibility_result.get("status") != "eligible":
            eligibility_status = eligibility_result.get("status", "unknown")
            eligibility_conflict = eligibility_status == "ineligible"
            code = ("eligibility_conflict" if eligibility_conflict
                    else "eligibility_unknown")
            pending.append({"company": guarded_posting.get("company", ""),
                            "role": guarded_posting.get("role", ""),
                            "link": p.get("link"), "slug": slug,
                            "status": "hold", "category": "eligibility",
                            "reason": code, "code": code,
                            "eligibility_status": eligibility_status,
                            "eligibility": eligibility_result,
                            "eligibility_decision_ref": decision_ref})
            log(f"tailor: hold      {guarded_posting.get('company')} · "
                f"{guarded_posting.get('role')} "
                f"({code})")
            continue

        item = build_work_item(p, slug, jd, profile, profile_source,
                               master_source, eligibility_result, guarded_posting)
        item["jd_guard"] = jd_guard
        item["eligibility_decision_ref"] = decision_ref
        items.append(item)
        if not args.dry_run:
            created.append(write_work_item(args.work, slug, item))
        log(f"tailor: work      {slug}  ({len(jd['jd_text'])} chars"
            f"{', apply=' + jd['apply_url'] if jd.get('apply_url') else ''})")
        if i < len(selected) - 1 and FETCH_SLEEP:
            import time
            time.sleep(FETCH_SLEEP)

    if not args.dry_run:
        # A hold replaces an earlier ready item at the same routing path.
        for hold in pending:
            write_work_item(args.work, hold["slug"], hold)
        write_needs_jd(args.work, pending)

    if args.json:
        print(json.dumps(items, indent=2, ensure_ascii=False))
    else:
        for item in items:
            print(f"{item['company']} · {item['role']} · {item['link']} · "
                  f"work/{item['slug']}.json")
    log(f"tailor: {'would create' if args.dry_run else 'created'} {len(items)} work item(s), "
        f"{len(pending)} hold(s) for review, {len(skipped_inflight)} already with an open PR, "
        f"{len(duplicate_holds)} duplicate(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
