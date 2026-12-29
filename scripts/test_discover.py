#!/usr/bin/env python3
"""Offline self-check for discover.py: filters, parsing, dedup merging.

No network. Run: python3 test_discover.py
"""
from datetime import date
import io
import json
from pathlib import Path
import tempfile
from unittest import mock

import discover as d
import intake_reporting
import probe_boards

TODAY = date(2026, 10, 6)

# ---------------------------------------------------------------- role filter
good = [
    "Software Engineer Intern",
    "Software Engineering Intern",
    "SWE Intern",
    "Software Developer Intern",
    "Backend Intern",
    "Back-end Engineering Intern",
    "Frontend Developer Intern",
    "Full-Stack Engineer Intern",
    "Mobile App Developer Intern",
    "Android Developer Intern",
    "iOS Engineer Intern",
    "Data Scientist Intern",
    "Data Engineer Intern",
    "Data Analyst Intern",
    "Machine Learning Engineer Intern",
    "ML Intern",
    "AI Engineer Intern",
    "Computer Vision Intern",
    "DevOps Intern",
    "Cloud Engineer Intern",
    "Platform Engineer Intern",
    "Security Engineering Intern",
    "QA Automation Intern",
    "Programmer Intern",
]
for r in good:
    assert d.is_intern_role(r), f"should match: {r}"

bad = [
    # non-engineering tokens exclude, even next to a tech word
    "Marketing Intern",
    "Content Writer Intern",
    "Events Intern",
    "HR Admin Intern",
    "Finance Analyst Intern",
    "Web, Customer Relation Intern",
    "Group IT PMO Intern",
    "Group IT Helpdesk Intern",
    "Project Management Officer (PMO) / Quality Assurance (QA) Intern",
    "Tech Product Management Intern",
    "Intern, IT",
    "Group IT / Enterprise Applications Intern",
    "Group IT Security Intern",
    "Security Operations Intern - IT Division",
    "Marketing & Growth Intern \u2013 AI & Robotics",
    "Business Analyst Intern",
    "Growth Intern",
    "Sales Intern",
    "Business Development Intern",
    "IT Support Intern",
    "Operations Intern",
    "Digital IT Intern",
    "Technology Intern",
    # seniority / experience
    "Senior Software Engineer Intern",
    "Lead Data Intern",
    "Engineering Manager Intern",
    "Software Engineer (5+ years)",
    "Software Engineer Intern (5+ years)",
    "Principal Developer Intern",
]
for r in bad:
    assert not d.is_intern_role(r), f"should reject: {r}"

# ---------------------------------------------------------------- location
assert d.location_ok("Bukit Merah, SG")
assert d.location_ok("Singapore")
assert d.location_ok("Remote (Singapore)")
assert not d.location_ok("Kuala Lumpur, MY")
assert not d.location_ok("")
assert d.location_ok("", assume_sg=True)

# ---------------------------------------------------------------- dates
assert d.parse_posted("05 Oct", TODAY) == date(2026, 10, 5)
assert d.parse_posted("05 Oct 2026", TODAY) == date(2026, 10, 5)
assert d.parse_posted("12 Jan", TODAY) == date(2026, 1, 12)
# future-looking month without year rolls back a year (Dec seen in Jan)
assert d.parse_posted("31 Dec", date(2026, 1, 4)) == date(2025, 12, 31)
assert d.parse_posted("nonsense", TODAY) is None
assert d.posted_ok(None, TODAY)
assert d.posted_ok(date(2026, 9, 10), TODAY)      # 26 days
assert not d.posted_ok(date(2026, 8, 1), TODAY)    # 66 days
assert not d.posted_ok(date(2027, 1, 1), TODAY)    # far future

# ---------------------------------------------------------------- dedup key
a = {"company": "Acme  Corp", "role": "Software Engineer Intern",
     "link": "https://acme.com/jobs/1?utm_source=x"}
b = {"company": "acme corp", "role": "software engineer intern",
     "link": "https://acme.com/jobs/1/"}
c = {"company": "Acme Corp", "role": "Software Engineer Intern",
     "link": "https://acme.com/jobs/2"}
assert d.dedup_key(a) == d.dedup_key(b), (d.dedup_key(a), d.dedup_key(b))
assert d.dedup_key(a) != d.dedup_key(c)

# ---------------------------------------------------------------- HTML parse
LISTING_HTML = """
<a class="ast-row job-listing-row list-odd" href="https://www.internsg.com/job/acme-software-engineer-intern-1/">
<div class="ast-col-lg-5 job-listing-main"><span class="job-listing-title">Software Engineer Intern</span>
<div class="job-listing-company">Acme Corp<span class="text-monospace badge badge-warning">acme.com</span></div></div>
<div class="ast-col-lg-2"><span class="job-listing-dt">Bukit Merah, SG</span></div>
<div class="ast-col-lg-4"><div class="job-listing-dt">From Nov 2026, For At Least 6 Months</div>
<span class="text-monospace badge badge-info">Intern/TS</span></div>
<div class="ast-col-lg-1"><span class="text-monospace badge badge-success" data-tooltip="Click for Details"> 05 Oct </span></div>
</a>
<a class="ast-row job-listing-row list-even" href="https://www.internsg.com/job/beta-marketing-intern/">
<div class="ast-col-lg-5 job-listing-main"><span class="job-listing-title">Marketing Intern</span>
<div class="job-listing-company">Beta Pte Ltd</div></div>
<div class="ast-col-lg-2"><span class="job-listing-dt">Geylang, SG</span></div>
<div class="ast-col-lg-4"><div class="job-listing-dt">Flexible Start</div></div>
<div class="ast-col-lg-1"><span class="text-monospace badge badge-success"> 30 Sep </span></div>
</a>
<a class="ast-row job-listing-row list-odd" href="https://www.internsg.com/job/gamma-senior-dev-intern/">
<div class="ast-col-lg-5 job-listing-main"><span class="job-listing-title">Senior Data Intern</span>
<div class="job-listing-company">Gamma</div></div>
<div class="ast-col-lg-2"><span class="job-listing-dt">Singapore</span></div>
<div class="ast-col-lg-4"><div class="job-listing-dt">Flexible Start</div></div>
<div class="ast-col-lg-1"><span class="text-monospace badge badge-success"> 01 Oct </span></div>
</a>
"""
HOME_HTML = """
<div class="ast-row latestJobItem"><div class="ast-col-sm-2">
<span class="text-monospace badge badge-secondary">05 Oct</span></div>
<div class="ast-col-sm-10">Delta Systems Pte Ltd &#8211; <a href="https://www.internsg.com/job/delta-backend-engineer-intern/">Backend Engineer Intern</a></div></div>
<div class="ast-row latestJobItem"><div class="ast-col-sm-2">
<span class="text-monospace badge badge-secondary">04 Oct</span></div>
<div class="ast-col-sm-10">Epsilon Media &#8211; <a href="https://www.internsg.com/job/epsilon-media-intern/">Media Intern</a></div></div>
"""
parsed = d.parse_internsg(LISTING_HTML) + d.parse_internsg(HOME_HTML)
assert len(parsed) == 5, len(parsed)
assert parsed[0]["company"] == "Acme Corp"
assert parsed[0]["role"] == "Software Engineer Intern"
assert parsed[0]["location"] == "Bukit Merah, SG"
assert parsed[0]["posted_raw"] == "05 Oct"
assert parsed[0]["link"] == "https://www.internsg.com/job/acme-software-engineer-intern-1"
assert parsed[3]["company"] == "Delta Systems Pte Ltd", parsed[3]["company"]
assert parsed[3]["role"] == "Backend Engineer Intern"

# filters applied to the parsed rows (source InternSG -> location may be empty)
for p in parsed:
    p["source"] = "InternSG"
norm = [d.normalize(p, today=TODAY) for p in parsed]
kept = d.filter_postings(norm, TODAY, days=30)
roles = sorted(p["role"] for p in kept)
assert roles == ["Backend Engineer Intern", "Software Engineer Intern"], roles

# ---------------------------------------------------------------- InternSG sources
# The site ignores `page` on filtered listings, so each source is fetched
# once and coverage comes from filter and keyword-search URLs instead.
srcs = [url for _, url in d.INTERNSG_SOURCES]
assert len(srcs) == 7, srcs
assert all("page=" not in url for url in srcs), srcs
for term in ("software", "developer", "data+engineer"):
    assert any("filter_s=" + term in url for url in srcs), (term, srcs)
for filt in ("f_p=107", "f_i=61", "f_i=420"):
    assert any(filt in url for url in srcs), (filt, srcs)

# collect_internsg fetches every source once, paces between requests, and
# keeps the same SWE role/location/date filter.
fetched = []

def fake_fetch(url):
    fetched.append(url)
    return LISTING_HTML

coverage = []
lines = []
with mock.patch.object(d, "fetch", side_effect=fake_fetch), \
        mock.patch.object(d.time, "sleep") as sleep:
    got, errs = d.collect_internsg(TODAY, log=lines.append, coverage=coverage)
assert errs == [], errs
assert fetched == srcs, fetched
assert sleep.call_count == len(srcs) - 1, sleep.call_count
assert len(coverage) == len(srcs), coverage
assert all(c["processed"] == 3 for c in coverage), coverage
collected = [d.normalize(p, today=TODAY) for p in got]
collected_kept = d.filter_postings(collected, TODAY, days=30)
assert sorted({p["role"] for p in collected_kept}) == ["Software Engineer Intern"]

# ---------------------------------------------------------------- companies.yaml
CFG = """
# comment
- name: Acme Corp
  url: https://acme.example/careers
  location: Singapore
  link_contains: [/jobs/]
  role_contains: [intern]
- name: Beta Pte Ltd
  url: https://beta.example/careers
  remote: false
"""
cfgs = d.parse_companies(CFG)
assert len(cfgs) == 2, cfgs
assert cfgs[0]["name"] == "Acme Corp"
assert cfgs[0]["link_contains"] == ["/jobs/"]
assert cfgs[1]["remote"] is False
assert d.parse_companies("# only comments\n[]\n") == []

CAREER_HTML = """
<a href="/jobs/1">Software Engineering Intern</a>
<a href="/jobs/2">Sales Manager</a>
<a href="/about">About us</a>
<a href="https://acme.example/jobs/3">Data Engineer Intern (Remote)</a>
"""
cfg = {"name": "Acme Corp", "url": "https://acme.example/careers",
       "location": "Singapore", "link_contains": ["/jobs/"]}
cp = d.parse_company_page(CAREER_HTML, cfg)
assert len(cp) == 2, cp
assert cp[0]["link"] == "https://acme.example/jobs/1"
assert cp[1]["link"] == "https://acme.example/jobs/3"

# ---------------------------------------------------------------- merging
existing = [{
    "company": "Acme Corp", "role": "Software Engineer Intern",
    "link": "https://acme.example/jobs/1", "source": "InternSG",
    "location": "Singapore", "posted": "2026-10-05", "key": None, "added": "2026-10-06",
}]
existing[0]["key"] = d.dedup_key(existing[0])
incoming = [
    # exact duplicate (different spelling/url cosmetics) -> skipped
    {"company": "acme  corp", "role": "software engineer intern",
     "link": "https://acme.example/jobs/1/?utm_source=fixture", "source": "InternSG"},
    # new posting
    {"company": "Delta Systems Pte Ltd", "role": "Backend Engineer Intern",
     "link": "https://acme.example/jobs/2", "source": "InternSG"},
]
merged, new = d.merge_postings(existing, incoming, TODAY)
assert len(merged) == 2 and len(new) == 1, (len(merged), len(new))
assert merged[0]["added"] == "2026-10-06"          # existing untouched
assert merged[0]["company"] == "Acme Corp"        # not rewritten
assert new[0]["company"] == "Delta Systems Pte Ltd"
assert new[0]["key"] == d.dedup_key(new[0])

# merging again is a no-op (idempotency at the data layer)
merged2, new2 = d.merge_postings(merged, incoming, TODAY)
assert len(merged2) == 2 and new2 == []

# within-run coalesce keeps the richest duplicate
co = d.coalesce([
    {"company": "Same Co", "role": "Data Intern", "link": "https://x/j/1",
     "location": "", "posted": None},
    {"company": "Same Co", "role": "Data Intern", "link": "https://x/j/1/",
     "location": "Singapore", "posted": "2026-10-01"},
])
assert len(co) == 1 and co[0]["location"] == "Singapore" and co[0]["posted"] == "2026-10-01", co

# ---------------------------------------------------------------- import hook
imported = d.import_postings([
    {"company": "Future Co", "role": "SWE Intern",
     "link": "https://linkedin.com/jobs/view/9", "posted": "2026-09-30",
     "location": "Singapore"},
    {"company": "Nowhere Co", "role": "Software Intern",
     "link": "https://linkedin.com/jobs/view/10", "location": "Berlin, DE"},
], TODAY)
assert imported[0]["posted"] == "2026-09-30"
assert imported[1]["location"] == "Berlin, DE"
imp_kept = d.filter_postings(imported, TODAY, days=30, assume_sg=True)
assert [p["role"] for p in imp_kept] == ["SWE Intern"], imp_kept

# the import path uses the identical SWE-only role filter
imp2 = d.import_postings([
    {"company": "Li Co", "role": "Backend Engineer Intern",
     "link": "https://linkedin.com/jobs/view/20", "location": "Singapore",
     "posted": "2026-10-01"},
    {"company": "Ad Co", "role": "Marketing Intern",
     "link": "https://linkedin.com/jobs/view/21", "location": "Singapore",
     "posted": "2026-10-01"},
    {"company": "IT Co", "role": "Group IT Helpdesk Intern",
     "link": "https://linkedin.com/jobs/view/22", "location": "Singapore",
     "posted": "2026-10-01"},
], TODAY)
role_kept, role_rejected = d.role_filter_split(imp2)
assert [p["role"] for p in role_kept] == ["Backend Engineer Intern"], role_kept
assert sorted(p["role"] for p in role_rejected) == [
    "Group IT Helpdesk Intern", "Marketing Intern"], role_rejected
assert len(role_rejected) == 2

# --------------------------------------- generic-link drop at import
assert d.is_generic_link("https://www.linkedin.com/jobs/search")
assert d.is_generic_link("https://www.linkedin.com/jobs/browse")
assert not d.is_generic_link("https://www.linkedin.com/jobs/view/123")
imp3 = d.import_postings([
    {"company": "Thales", "role": "Software Engineer Intern (Python)",
     "link": "https://www.linkedin.com/jobs/search", "location": "Singapore"},
    {"company": "Ok Co", "role": "Software Engineer Intern",
     "link": "https://www.linkedin.com/jobs/view/30", "location": "Singapore"},
], TODAY)
assert [p["company"] for p in imp3] == ["Ok Co"], imp3

# --- merge_postings: a repeated title does not identify a requisition ---
_TODAY = date(2026, 10, 9)
existing = [{
    "company": "Airwallex", "role": "Software Engineer Intern (Summer 2027)",
    "link": "https://www.linkedin.com/jobs/view/4445083875", "source": "LinkedIn",
}]
incoming = [
    # Same company and role, different listing route -> retain for review.
    {"company": "Airwallex", "role": "Software Engineer Intern (Summer 2027)",
     "link": "https://www.linkedin.com/jobs/view/9999999", "source": "LinkedIn"},
    # genuinely new posting -> kept
    {"company": "Ok Co", "role": "Platform Intern",
     "link": "https://www.linkedin.com/jobs/view/123", "source": "LinkedIn"},
]
merged, new = d.merge_postings(existing, incoming, _TODAY)
assert [p["company"] for p in new] == ["Airwallex", "Ok Co"], new
assert len(merged) == 3, merged

# same company+role twins inside the store itself are collapsed on next merge
existing_twins = existing + [{
    "company": "Airwallex", "role": "Software Engineer Intern (Summer 2027)",
    "link": "https://www.linkedin.com/jobs/search", "source": "LinkedIn",
}]
merged2, new2 = d.merge_postings(existing_twins, [], _TODAY)
assert len(merged2) == 2, merged2
assert new2 == []

# ---------------------------------------------------------------- board rows
# `--boards` folds probe_boards.py rows into the same fetch path, so board
# postings must survive exactly the same normalize -> role -> location -> dedupe
# chain as InternSG rows. These assertions pin that contract offline (the
# adapter itself is exercised by `probe_boards.py --list`; no network here).
board_rows = [
    {"company": "Acme Corp", "role": "Software Engineer Intern",
     "link": "https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/SG/1",
     "source": "Workday", "location": "Singapore, SG", "posted": "2026-10-05"},
    {"company": "Acme Corp", "role": "Account Executive, Business Intern",
     "link": "https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/SG/2",
     "source": "Workday", "location": "Singapore, SG"},
    {"company": "Beta Ltd", "role": "Data Engineer Intern",
     "link": "https://boards-api.greenhouse.io/beta/3",
     "source": "Greenhouse", "location": "Kuala Lumpur, MY"},
]
board_norm = [d.normalize(p, today=TODAY) for p in board_rows]
# ISO dates from an adapter survive normalize untouched (not re-parsed as text)
assert board_norm[0]["posted"] == "2026-10-05", board_norm[0]
board_kept, board_rejected = d.role_filter_split(board_norm)
assert [p["role"] for p in board_kept] == ["Software Engineer Intern", "Data Engineer Intern"]
assert [p["role"] for p in board_rejected] == ["Account Executive, Business Intern"]
board_ok = d.filter_postings(board_kept, TODAY, days=30)
assert [p["company"] for p in board_ok] == ["Acme Corp"], board_ok  # MY dropped
# a board row that duplicates an InternSG row collapses to one entry
board_dup, _ = d.merge_postings([{
    "company": "Acme Corp", "role": "Software Engineer Intern",
    "link": "https://acme.wd3.myworkdayjobs.com/en-US/Careers/job/SG/1",
    "source": "InternSG", "location": "Singapore", "posted": "2026-10-05",
}], board_ok, TODAY)
assert len(board_dup) == 1, board_dup

# --- collect_boards: one failing board must not cost the others ---
import sys
import types
fake = types.ModuleType("probe_boards")
fake.BOARDS = [{"name": "Good", "ats": "x"}, {"name": "Broken", "ats": "y"},
               {"name": "Quiet", "ats": "z"}, {"name": "Challenged", "ats": "c"},
               {"name": "Bad JSON", "ats": "p"}]
fake.probe = lambda cfg: {
    "Good": ("PROBED", [board_rows[0]], "1 rows, 1 Singapore"),
    "Broken": ("BAD-TENANT", [], "HTTP 422 from api"),
    "Quiet": ("PROBED 0", [], "40 rows, 0 Singapore"),
    "Challenged": ("CHALLENGE", [], "challenge response"),
    "Bad JSON": ("PARSE-FAILED", [], "response was not valid JSON"),
}[cfg["name"]]
_saved = sys.modules.get("probe_boards")
sys.modules["probe_boards"] = fake
lines = []
coverage = []
try:
    got, errs = d.collect_boards(TODAY, log=lines.append, coverage=coverage)
finally:
    if _saved is None:
        del sys.modules["probe_boards"]
    else:
        sys.modules["probe_boards"] = _saved
assert [p["company"] for p in got] == ["Acme Corp"], got
assert len(coverage) == 5 and coverage[0]["parse"] == "ok", coverage
assert coverage[1]["fetch"] == "failed" and coverage[1]["parse"] == "not_attempted", coverage
assert coverage[2]["parse"] == "empty", coverage
assert coverage[3]["fetch"] == "failed" and coverage[3]["parse"] == "challenge", coverage
assert coverage[4]["fetch"] == "ok" and coverage[4]["parse"] == "failed", coverage
assert errs == ["source_unavailable", "challenge_page", "parse_failed"], errs
assert any("board-error: source_unavailable" in line for line in lines), lines
assert any("board: " in line and "empty processed=0" in line for line in lines), lines
assert not any("BAD-TENANT" in line or "HTTP 422" in line for line in lines), lines

# Board fetches keep HTTP challenges distinct from response parse failures.
for status, body, expected in (
        (403, "<title>Just a moment...</title> challenge-platform", "CHALLENGE"),
        (200, "<html>captcha</html>", "CHALLENGE"),
        (200, "not json", "PARSE-FAILED")):
    try:
        probe_boards._json_or_raise(status, body, "synthetic endpoint")
    except probe_boards.BoardError as exc:
        assert exc.label == expected, (status, body, exc.label)
    else:
        raise AssertionError("board error response should be classified")

# a board whose probe() raises (incompatible module) is one line, not a crash
fake.probe = lambda cfg: (
    (_ for _ in ()).throw(RuntimeError("boom")) if cfg["name"] == "Broken" else
    ("PROBED", [board_rows[0]], "1 rows") if cfg["name"] in ("Good", "Quiet") else
    ("PROBED 0", [], "0 rows"))
_saved = sys.modules.get("probe_boards")
sys.modules["probe_boards"] = fake
lines = []
try:
    got3, errs3 = d.collect_boards(TODAY, log=lines.append)
finally:
    if _saved is None:
        del sys.modules["probe_boards"]
    else:
        sys.modules["probe_boards"] = _saved
assert [p["company"] for p in got3] == ["Acme Corp"] * 2, got3
assert errs3 == ["source_unavailable"], errs3

# a missing probe_boards module degrades to one logged line, never a raise
sys.modules["probe_boards"] = None
try:
    got2, errs2 = d.collect_boards(TODAY, log=lambda *a: None)
finally:
    if _saved is None:
        del sys.modules["probe_boards"]
    else:
        sys.modules["probe_boards"] = _saved
assert got2 == [] and errs2 == ["source_unavailable"], errs2

# Per-page reporting separates a valid empty listing, a challenge, an
# unrecognized shell, and a fetch failure without retaining source details.
for body, expected_fetch, expected_parse, expected_errors in (
        ("No current jobs", "ok", "empty", []),
        ("cf-chl- challenge-platform", "ok", "challenge", ["challenge_page"]),
        ("<main>career content changed</main>", "ok", "unrecognized", ["parse_unrecognized"])):
    coverage = []
    lines = []
    with mock.patch.object(d, "fetch", return_value=body):
        rows, errors = d._collect_page("https://example.invalid/careers", lambda _: [],
                                       "company", coverage, lines.append)
    assert rows == [] and errors == expected_errors, (rows, errors)
    assert coverage[0]["fetch"] == expected_fetch
    assert coverage[0]["parse"] == expected_parse
    assert "example.invalid" not in " ".join(lines)
coverage = []
lines = []
with mock.patch.object(d, "fetch", side_effect=RuntimeError("PRIVATE-CANARY")):
    rows, errors = d._collect_page("https://example.invalid/careers", lambda _: [],
                                   "company", coverage, lines.append)
assert rows == [] and errors == ["source_unavailable"]
assert coverage[0]["fetch"] == "failed" and "PRIVATE-CANARY" not in " ".join(lines)

coverage = []
lines = []
http_error = d.urllib.error.HTTPError(
    "https://private.invalid/careers", 403, "Forbidden", {},
    io.BytesIO(b"<title>Just a moment</title> challenge-platform"))
with mock.patch.object(d, "fetch", side_effect=http_error):
    rows, errors = d._collect_page("https://private.invalid/careers", lambda _: [],
                                   "company", coverage, lines.append)
assert rows == [] and errors == ["challenge_page"]
assert coverage[0]["fetch"] == "failed" and coverage[0]["parse"] == "challenge"
assert "private.invalid" not in " ".join(lines)


print("test_discover: all assertions passed")

# --- --boards + --import-json is refused, not silently ignored -------------
import io as _io, contextlib as _ctx
_buf_out, _buf_err = _io.StringIO(), _io.StringIO()
with _ctx.redirect_stdout(_buf_out), _ctx.redirect_stderr(_buf_err):
    _rc = d.main(["--boards", "--import-json", "/dev/null", "--dry-run"])
assert _rc == 2, f"--boards with --import-json must exit 2, got {_rc}"
assert "cannot be combined" in _buf_err.getvalue(), (
    f"expected a refusal on stderr, got {_buf_err.getvalue()!r}")
print("  ok: --boards + --import-json refused with rc=2")

# the flag is advertised in the parser
assert "--boards" in d.build_parser().format_help(), (
    "--boards must be documented in the parser help")
print("  ok: --boards present in parser help")

# --- MyCareersFuture lane: mapping, overseas gate, identity, failure handling
MCF_UUID = "41b4ff584f1a21be40501a6891c47743"
MCF_LINK = ("https://www.mycareersfuture.gov.sg/job/information-technology/"
            "software-engineer-intern-insphere-technology-" + MCF_UUID)
mcf_job = {
    "uuid": MCF_UUID,
    "title": "Software Engineer Intern (Factory Automation)",
    "postedCompany": {"name": "INSPHERE TECHNOLOGY PTE. LTD."},
    "employmentTypes": [{"id": 14, "employmentType": "Internship/Attachment"}],
    "address": {"isOverseas": False, "block": "111", "street": "NORTH BRIDGE ROAD"},
    "metadata": {
        "newPostingDate": "2026-10-05",
        "createdAt": "2026-10-05T02:14:49.000Z",
        "jobDetailsUrl": MCF_LINK,
    },
}
row = d.parse_mcf_job(mcf_job)
assert row["company"] == "INSPHERE TECHNOLOGY PTE. LTD.", row
assert row["role"] == "Software Engineer Intern (Factory Automation)", row
assert row["location"] == "Singapore", row
assert row["posted"] == "2026-10-05", row
assert row["link"] == MCF_LINK, row
assert row["requisition_id"] == "mycareersfuture:" + MCF_UUID, row
assert row["requisition_evidence"] == "MyCareersFuture job UUID", row
assert d.is_intern_role(row["role"]), row
norm = d.normalize(dict(row, source="MyCareersFuture"), today=TODAY)
assert norm["posted"] == "2026-10-05", norm
assert norm["requisition_id"] == "mycareersfuture:" + MCF_UUID, norm
assert d.location_ok(norm["location"]), norm

# an overseas posting must not pass the Singapore location gate as "Singapore"
overseas = d.parse_mcf_job({**mcf_job, "address": {
    "isOverseas": True, "overseasCountry": "Malaysia"}})
assert overseas["location"] == "Malaysia", overseas
assert not d.location_ok(overseas["location"]), overseas

# collect_mcf: one failing term is one error line, the other terms still count
_calls = []
def _fake_mcf_fetch(url):
    _calls.append(url)
    if "search=devops" in url:
        raise RuntimeError("PRIVATE-CANARY HTTP 503")
    if "search=qa" in url:
        return {"results": [], "total": 0}
    return {"results": [mcf_job], "total": 1}
_saved_fetch_json = d.fetch_json
d.fetch_json = _fake_mcf_fetch
lines, coverage = [], []
try:
    got, errs = d.collect_mcf(TODAY, log=lines.append, coverage=coverage)
finally:
    d.fetch_json = _saved_fetch_json
assert len(_calls) == len(d.MCF_QUERIES), _calls
assert errs == ["source_unavailable"], errs
assert len(got) == len(d.MCF_QUERIES) - 2, got
assert all(p["source"] == "MyCareersFuture" for p in got), got
assert all(p["_coverage_id"].startswith("mcf:") for p in got), got
assert len(coverage) == len(d.MCF_QUERIES), coverage
assert sum(1 for s in coverage if s["parse"] == "ok") == len(d.MCF_QUERIES) - 2
assert sum(1 for s in coverage if s["parse"] == "empty") == 1
assert sum(1 for s in coverage if s["fetch"] == "failed") == 1
assert any("source_unavailable" in line for line in lines), lines
assert "PRIVATE-CANARY" not in " ".join(lines), lines
assert intake_reporting.sanitize_summary({
    "outcome": "partial_failure", "counts": {"processed": len(got)},
    "reasons": {code: errs.count(code) for code in set(errs)},
    "sources": coverage})["sources"], coverage
print("  ok: mcf mapping, overseas gate, identity, per-term failure, intake")

# malformed payloads are parse failures, and challenge bodies are classified
for fake_fetch, expected_parse, expected_error in (
        (lambda url: {"total": 5}, "failed", "parse_failed"),
        (lambda url: ["not", "an", "object"], "failed", "parse_failed"),
):
    coverage, lines = [], []
    _saved = d.fetch_json
    d.fetch_json = fake_fetch
    try:
        got2, errs2 = d.collect_mcf(TODAY, log=lines.append, coverage=coverage)
    finally:
        d.fetch_json = _saved
    assert got2 == [] and all(e == expected_error for e in errs2), (got2, errs2)
    assert all(s["parse"] == expected_parse for s in coverage), coverage
    assert any(expected_error in line for line in lines), lines

def _challenge_fetch(url):
    body = io.BytesIO(b"<title>Just a moment</title> challenge-platform")
    raise d.urllib.error.HTTPError(d.MCF_API, 403, "Forbidden", {}, body)


coverage, lines = [], []
_saved = d.fetch_json
d.fetch_json = _challenge_fetch
try:
    got3, errs3 = d.collect_mcf(TODAY, log=lines.append, coverage=coverage)
finally:
    d.fetch_json = _saved
assert got3 == [] and errs3 == ["challenge_page"] * len(d.MCF_QUERIES), (got3, errs3)
assert all(s["parse"] == "challenge" for s in coverage), coverage
assert any("challenge_page" in line for line in lines), lines

# mcf rows dedupe on posting link and on the UUID identity from the API
stored_link_only = {key: value for key, value in norm.items()
                    if key not in ("requisition_id", "requisition_evidence")}
_merged, _new = d.merge_postings([stored_link_only], [norm], TODAY)
assert _new == [] and len(_merged) == 1, (_merged, _new)

stored_relinked = dict(norm, link="https://www.mycareersfuture.gov.sg/job/old-slug")
_merged2, _new2 = d.merge_postings([stored_relinked], [norm], TODAY)
assert _new2 == [] and len(_merged2) == 1, (_merged2, _new2)

_co = d.coalesce([norm, dict(norm)])
assert len(_co) == 1, _co
print("  ok: mcf dedupe on link and UUID identity")

# --- --mcf: end-to-end dry run, intake coverage, and import refusal -------
with tempfile.TemporaryDirectory(prefix="discover-mcf-") as temp:
    root = Path(temp)
    companies = root / "companies.yaml"
    companies.write_text("[]\n", encoding="utf-8")
    fresh_job = {**mcf_job, "metadata": {
        **mcf_job["metadata"], "newPostingDate": date.today().isoformat()}}
    fake_results = {
        "software": [fresh_job],
    }

    def _fake_fetch(url):
        for term, results in fake_results.items():
            if ("search=" + term.replace(" ", "+")) in url:
                return {"results": results, "total": len(results)}
        return {"results": [], "total": 0}

    reports = []
    _buf_out, _buf_err = io.StringIO(), io.StringIO()
    _saved = d.fetch_json
    d.fetch_json = _fake_fetch
    try:
        with mock.patch.object(d, "BOARDS", {"mcf"}), \
                mock.patch.object(d, "_report_intake",
                                  side_effect=lambda summary, *_args: reports.append(summary)), \
                mock.patch.dict("os.environ", {"JOBSEARCH_INTAKE_DIR": str(root / "intake")}), \
                mock.patch("sys.stdout", _buf_out), mock.patch("sys.stderr", _buf_err):
            _rc = d.main(["--mcf", "--companies", str(companies),
                          "--repo", str(root / "repo"), "--dry-run", "--json"])
    finally:
        d.fetch_json = _saved
    assert _rc == 0, _buf_err.getvalue()
    assert json.loads(_buf_out.getvalue())[0]["link"] == MCF_LINK, _buf_out.getvalue()
    assert "PRIVATE-CANARY" not in _buf_err.getvalue()
    assert reports[0]["counts"]["accepted"] == 1, reports[0]
    assert reports[0]["counts"]["added"] == 1, reports[0]
    mcf_sources = [s for s in reports[0]["sources"] if s["kind"] == "mcf"]
    assert len(mcf_sources) == len(d.MCF_QUERIES), mcf_sources
    assert sum(s["accepted"] for s in mcf_sources) == 1, mcf_sources
    sanitized = intake_reporting.sanitize_summary(reports[0])
    assert any(s["kind"] == "mcf" for s in sanitized["sources"]), sanitized

_buf_out, _buf_err = io.StringIO(), io.StringIO()
with mock.patch("sys.stdout", _buf_out), mock.patch("sys.stderr", _buf_err):
    _rc = d.main(["--mcf", "--import-json", "/dev/null", "--dry-run"])
assert _rc == 2, f"--mcf with --import-json must exit 2, got {_rc}"
assert "cannot be combined" in _buf_err.getvalue(), _buf_err.getvalue()
assert "--mcf" in d.build_parser().format_help(), "parser must advertise --mcf"
print("  ok: --mcf dry run, intake coverage, --import-json refused")

# Aggregate accepted counts use the same pre-deduplication definition as each
# source row; added remains the unique count after coalescing.
with tempfile.TemporaryDirectory(prefix="discover-source-counts-") as temp:
    source = Path(temp) / "import.json"
    posting = {"company": "Count Co", "role": "Software Engineer Intern",
               "link": "https://jobs.example.invalid/123", "location": "Singapore"}
    source.write_text(json.dumps([posting, posting]), encoding="utf-8")
    reports = []
    with mock.patch.object(d, "_report_intake",
                           side_effect=lambda summary, *_args: reports.append(summary)):
        assert d.main(["--import-json", str(source), "--repo", str(Path(temp) / "repo"),
                       "--dry-run"]) == 0
    assert reports[0]["counts"]["accepted"] == 2, reports[0]
    assert reports[0]["sources"][0]["accepted"] == 2, reports[0]
    assert reports[0]["counts"]["added"] == 1, reports[0]

# Total failure records diagnostics and exits before opening or changing the
# valid posting store.
with tempfile.TemporaryDirectory(prefix="discover-total-failure-") as temp:
    root = Path(temp)
    companies = root / "companies.yaml"
    companies.write_text("[]\n", encoding="utf-8")
    repo = root / "repo"
    repo.mkdir()
    sentinel = repo / "store-sentinel"
    sentinel.write_text("preserve\n", encoding="utf-8")
    def failed_internsg(today, log, coverage):
        status = d._coverage_row("internsg", "synthetic-source")
        status.update(fetch="failed", parse="not_attempted")
        coverage.append(status)
        return [], ["source_unavailable"]
    with mock.patch.object(d, "collect_internsg", side_effect=failed_internsg), \
            mock.patch.object(d, "ensure_repo", side_effect=AssertionError("store must stay untouched")), \
            mock.patch.object(d.intake_reporting, "record_run") as record_run:
        result = d.main(["--companies", str(companies), "--repo", str(repo)])
    assert result == 1
    assert sentinel.read_text(encoding="utf-8") == "preserve\n"
    recorded = record_run.call_args.args[1]
    assert recorded["outcome"] == "total_failure", recorded
    assert recorded["reasons"] == {"source_unavailable": 1}, recorded

    def empty_internsg(today, log, coverage):
        status = d._coverage_row("internsg", "synthetic-empty")
        status.update(fetch="ok", parse="empty")
        coverage.append(status)
        return [], []
    with mock.patch.object(d, "collect_internsg", side_effect=empty_internsg), \
            mock.patch.object(d, "collect_companies", return_value=([], [])), \
            mock.patch.object(d, "ensure_repo"), \
            mock.patch.object(d, "read_store", return_value=[]), \
            mock.patch.object(d.intake_reporting, "record_run") as record_run:
        result = d.main(["--companies", str(companies), "--repo", str(repo)])
    assert result == 0
    assert record_run.call_args.args[1]["outcome"] == "healthy_empty"

    companies.write_text("- name: Challenge Co\n  url: https://challenge.invalid/careers\n",
                         encoding="utf-8")
    with mock.patch.object(d, "collect_internsg", side_effect=empty_internsg), \
            mock.patch.object(d, "fetch", return_value="cf-chl- challenge-platform"), \
            mock.patch.object(d, "ensure_repo"), \
            mock.patch.object(d, "read_store", return_value=[]), \
            mock.patch.object(d.intake_reporting, "record_run") as record_run:
        result = d.main(["--companies", str(companies), "--repo", str(repo)])
    assert result == 0
    challenge_summary = record_run.call_args.args[1]
    assert challenge_summary["outcome"] == "partial_failure", challenge_summary
    assert challenge_summary["reasons"] == {"challenge_page": 1, "no_postings": 1}, challenge_summary
    assert any(row["parse"] == "challenge" for row in challenge_summary["sources"])
