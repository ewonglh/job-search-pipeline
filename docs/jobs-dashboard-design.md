# Jobs dashboard design direction (React overhaul)

Status: approved direction, 28/11/2026. Supersedes the visual sections of `morning-edition-spec.md`. The data and wording constraints in that file still apply.

## Decision

The dashboard front end is rebuilt in the same stack as the owner's revision website: React 19, Vite, TypeScript, Tailwind CSS v4, shadcn/ui (`base-nova` style on Base UI), lucide icons, and self-hosted Fontsource fonts (Public Sans, Source Serif 4, JetBrains Mono). Tokens, theme mapping and `components/ui` are copied from the revision website and kept in the same shape so components can move between the two.

Python stays the source of truth. It computes every count, population, label, freshness state and next check, and serves them as per-page JSON view models. React only renders. No counting, status mapping or wording rules are reimplemented in TypeScript.

The built bundle is served by the existing Python server under `/jobs/`. The server stays read-only.
React serves `/jobs/` and its existing routes; `/jobs/next/...` redirects to the matching `/jobs/...` path and preserves the query string.
Set `REACT_JOBS_CUTOVER = False` in `scripts/dashboard_server.py` to restore the classic Python pages at `/jobs/`.

## Look

- Monokai Pro palette from the revision website tokens: light (Sun) and dark (Classic), following the system until the theme toggle is used.
- Purple accent is the only action colour. Status is always a word plus a lucide icon, never colour alone. Danger and caution colours are for problems only.
- Interface in Public Sans. Source Serif 4 only for page titles and the company name on a detail page. JetBrains Mono only for raw codes inside Record details.
- Rows and rules before cards. A card is used only where a group needs a boundary (the Today check list, a detail summary).
- Pills and 44px targets as in the revision website. Visible focus. Usable at 320px and 200% zoom. Motion only in answer to an action.

## Text budget

The last design used sentences to carry caveats. The overhaul moves them out of the page.

1. A page has a title and no intro paragraph.
2. A section has a heading and at most one line of supporting text, under about 60 characters.
3. A number gets a short label ("Submitted today", "Queue"), not a sentence.
4. Every caveat, definition, scope note, population explanation and provenance line moves into an info popover (lucide `Info` button, Base UI Popover, works by tap and keyboard) placed next to the thing it qualifies. Popover text is at most three short sentences.
5. Longer reconciliation (Why counts differ, methodology, provenance tables) goes behind a Details disclosure at the bottom of the page.
6. Source freshness is shown once, in the top bar, as a sync status ("6 stale · 2 unavailable") that opens a popover listing sources and links to System health. Pages do not repeat freshness lines unless a section's own source is stale, in which case the section shows one caution badge ("Stale") with a popover.
7. Unknown, unavailable, stale and zero stay visibly different, using a word or an em dash plus a badge, never a bare 0 for something not verified.

## Shell

Slim top bar like the revision website: app mark "Jobs" (home), page tabs as a pill track (Today, Applications, Analytics, Runs, Tailoring, System health), sync status, theme toggle. On a phone the tabs scroll horizontally with an edge fade and the active tab kept in view. No sidebar.

## Pages (target content)

- **Today.** Title only. Card "Check n applications": rows with company, role, status word and icon, chevron to the detail page; first three shown, "Show n more" for the rest; unmatched queue attempts as a single row linking to queue evidence. Then a stat row: Submitted today, Daily goal, Queue, each a value plus label with an info popover for scope, reporting day and timezone, and stale history. Then Recent applications as rows (company, role, recorded date).
- **Applications.** Toolbar with search, stage select and Table or Board toggle on one line. Desktop table with five columns and sortable Company and Role; phone rows with dividers. Pagination as Previous and Next pills with "Page 1 of 11".
- **Application detail.** Company title, role line, status badge with an info popover holding the meaning. Next check as one line with links to existing destinations. Timeline as rows. Raw codes and provenance in Record details.
- **Analytics.** Application status as grouped horizontal bars on one shared scale; the scale and populations sit in an info popover. Submission activity with the date-range toggle group and the existing charts. Why counts differ as a disclosure.
- **Tailoring, Runs, System health.** Same row style. Empty states are one line plus an icon. Methodology and provenance behind disclosures or popovers.

## Not changing

Read-only behaviour, approval gates, GET filters and URLs, detail URLs, denominators, populations, the label map, honest empty states and every rule in the data constraints of `morning-edition-spec.md`.
