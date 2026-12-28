# Jobs dashboard design direction (React overhaul)

Status: approved direction, 28/11/2026. Supersedes the visual sections of `morning-edition-spec.md`. The data and wording constraints in that file still apply.

## Decision

The dashboard front end is rebuilt in the same stack as the owner's revision website: React 19, Vite, TypeScript, Tailwind CSS v4, shadcn/ui (`base-nova` style on Base UI), lucide icons, and self-hosted Fontsource fonts (Public Sans, Source Serif 4, JetBrains Mono). Tokens, theme mapping and `components/ui` are copied from the revision website and kept in the same shape so components can move between the two.

Python stays the source of truth. It computes every count, population, label, freshness state and next check, and serves them as per-page JSON view models. React only renders. No counting, status mapping or wording rules are reimplemented in TypeScript.

The built bundle is served by the existing Python server under `/jobs/`. The server stays read-only and GET-only.
React serves the six user-facing routes Home (`/jobs/`), Needs You (`/jobs/needs-you/`), Applications (`/jobs/applications/`), Companies (`/jobs/companies/`), Setup & Health (`/jobs/setup/`) and Advanced (`/jobs/advanced/`). The old `/jobs/analytics/`, `/jobs/tailoring/` and `/jobs/system-health/` URLs deep-link into the matching Advanced tab with no 404s; `/jobs/next/...` redirects to the matching `/jobs/...` path and preserves the query string.
Set `REACT_JOBS_CUTOVER = False` in `scripts/dashboard_server.py` to restore the classic Python pages at `/jobs/`.

## Look

- Monokai Pro palette from the revision website tokens: light (Sun) and dark (Classic), following the system until the theme toggle is used.
- Purple accent is the only action colour. Status is always a word plus a lucide icon, never colour alone. Danger and caution colours are for problems only.
- Interface in Public Sans. Source Serif 4 only for page titles and the company name on a detail page. JetBrains Mono only for raw codes inside Record details.
- Rows and rules before cards. A card is used only where a group needs a boundary (a detail summary).
- Pills and 44px targets as in the revision website. Visible focus. Usable at 320px and 200% zoom. Motion only in answer to an action.

## Text budget

The last design used sentences to carry caveats. The overhaul moves them out of the page.

1. A page has a title and no intro paragraph.
2. A section has a heading and at most one line of supporting text, under about 60 characters.
3. A number gets a short label ("Submitted today", "Queue"), not a sentence.
4. Every caveat, definition, scope note, population explanation and provenance line moves into an info popover (lucide `Info` button, Base UI Popover, works by tap and keyboard) placed next to the thing it qualifies. Popover text is at most three short sentences.
5. Longer reconciliation (Why counts differ, methodology, provenance tables) goes behind a Details disclosure at the bottom of the page.
6. Source freshness is shown once, in the top bar, as a plain sync status ("Everything up to date" or "2 checks need attention") that opens a popover listing sources and links to Setup & Health. Raw source rows and provenance live under Advanced -> Diagnostics -> Sources. Pages do not repeat freshness lines unless a section's own source is stale, in which case the section shows one caution badge ("Stale") with a popover.
7. Unknown, unavailable, stale and zero stay visibly different, using a word or an em dash plus a badge, never a bare 0 for something not verified.

## Shell

Slim top bar like the revision website: app mark "Jobs" (home), six page tabs as a pill track (Home, Needs You with an open-item badge, Applications, Companies, Setup & Health, and Advanced as a secondary tab), plain sync status, theme toggle. On a phone the tabs sit in a bottom navigation bar with the active tab kept in view. No sidebar.

## Pages (target content)

- **Home.** Pipeline status pill, contextual next step (fix setup or review Needs You), the funnel with Found, Tailored, Applying, Applied, Interview, Offer, Rejected and Dropped as separate columns, today's plain counts, and a short recent-activity list. Offer is its own stage, not an Interview badge.
- **Needs You.** Read-only inbox with category filters (All, Approve, Confirm, Blocked, Review). Each row shows a plain-language headline and explanation, age, links to the application, posting or pull request, and suggested next steps. Raw reason codes stay in an optional Technical details disclosure.
- **Applications.** Toolbar with search, stage select and Table or Board toggle on one line. Desktop table shows Company, Role, Stage, Next step and Last update; phone rows stack cleanly. Pagination as Previous and Next pills. Stage badges use the funnel stages including Offer.
- **Application detail.** Company title, role line, plain stage badge with its meaning, hold or skip notice, next actions, resume files, timeline, and raw codes and provenance inside Record details.
- **Companies.** Read-only holds and permanent do-not-apply entries, searchable skipped postings, deadlines, and a Data status disclosure. No edit actions yet.
- **Setup & Health.** Read-only checklist grouped like `jobpipe doctor`, with status words and icons, fix hints, technical detail inside a disclosure, and schedule status. No Pause control.
- **Advanced.** Diagnostics tabs: Sources, Tailoring quality, Analytics (status bars, activity charts, custom ranges and Why counts differ) and Activity. Raw snapshot JSON link. The old Analytics, Tailoring and System health URLs deep-link to their tabs.

## Not changing

Read-only behaviour (GET-only, no action mutation calls, no Pause or Runs controls), approval gates, GET filters and URLs, detail URLs, denominators, populations, the label map, honest empty states and every rule in the data constraints of `morning-edition-spec.md`.
