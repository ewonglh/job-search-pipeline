# Morning Edition dashboard improvements

## Objective

Help the owner understand job-search progress, identify the next useful check, and inspect evidence with minimal reading. Apply the existing Morning Edition visual identity consistently across all six pages.

The implementation continues in branch `design/morning-edition` from its current working changes. The test preview reads the existing cached snapshot.

## Review evidence and pooled suggestions

Claude Opus 5.5 and GPT-6.1 Sol independently inspected the same twelve screenshots, covering six pages at desktop and phone widths. Their overall ratings were 6/10 and 7/10. These are heuristic first-viewport assessments. Interaction and below-fold behavior were outside the reviews.

| Pooled finding | Implementation decision |
| --- | --- |
| Today describes data problems more clearly than the next useful check | Lead with the highest-priority supported queue check. Give every check a clear destination and practical consequence. |
| Large uncertainty headline and unused desktop space dominate Today | Reduce headline size and show a short recent-applications list using available records. Empty space alone does not justify invented content. |
| Goal and last-recorded values need interpretation | Use explicit labels such as “Daily submission goal” and “Last recorded queue count”. Place freshness beside the relevant value. |
| Repeated freshness text adds noise | Keep a concise global source summary and one contextual explanation per affected metric. Technical detail belongs in disclosures. |
| Source names and age-unknown text offer little practical meaning | Pair sources with friendly names and affected information. Group collection metadata inside details. Preserve the literal internal name in provenance. |
| Tailoring and Runs introduce technical jargon before useful results | Start with one plain-language outcome. Move counting methods and diagnostic language into clearly named disclosures. |
| Tailoring model and owner panels are redundant and misaligned | Use one comparison table with Model and Your review columns. Represent missing decisions explicitly. |
| Tailoring provenance count is repeated | Show each count once, with its meaning. Move records that cannot be matched to a CV into evidence details. |
| Unknown review outcomes appear as a zero rate or an ambiguous fraction | Show “No recorded decision” counts. Calculate a displayed rate using existing documented population semantics only when enough evidence supports it. State the denominator in counting details. |
| Navigation says Pipeline while the page says Applications | Use Applications consistently in navigation, headings, document titles and accessible names. |
| Link underlines compete across controls, headers and records | Remove default underlines from navigation, segmented controls, sortable column headings and standalone application links. Keep ordinary inline prose links underlined. Provide hover and focus feedback. |
| Table/Board and Analytics range presets resemble ordinary links | Render both as compact segmented links with clear selected states. Preserve query strings and GET navigation. |
| Dates use inconsistent formats | Use “23 Nov 2026” for visible dates and “23 Nov · 08:14 SGT” for compact timestamps when timezone conversion is supported. Keep ISO values in form inputs, machine-readable attributes and provenance. |
| Mobile navigation takes roughly 180 px before content | Use a compact masthead and a single horizontal navigation row with accessible overflow. Keep every route discoverable. |
| Mobile filters delay the first application and widths look unfinished | Put search on one full-width line. Place stage and Apply filters together beneath it. Keep input and button edges aligned. |
| Applications wastes desktop width and repeats one stage | Give company and role the flexible column, keep stage/date compact, and retain stage because filters and other records support more than one value. |
| Analytics opens with no visible chart and all useful sections closed | Open the first useful data section by default. Present a concise empty state with an existing source-health destination when chart evidence is unavailable. |
| Editorial personality appears mainly on Today | Apply a modest Fraunces heading treatment, shared colors, spacing, control styles and status conventions across all pages. |
| System health severity ordering and status text work well | Preserve unavailable-first ordering, status words with visual cues and expandable evidence. |
| Runs correctly distinguishes absent evidence from no activity | Preserve this distinction while shortening the opening text. |
| Reviewers proposed affected-application drilldowns | Use existing application keys and supported filters when attribution exists. Otherwise link explicitly to the relevant source evidence. |
| Reviewers proposed due follow-ups | Defer until due-state evidence is available. Existing data cannot establish whether a follow-up is due. |
| Earlier redesign proposed Today, Pipeline, Insight and Back office groups | Keep the six current routes for this iteration and make their names consistent. Compact navigation addresses the observed space issue while preserving direct entry points. |
| Earlier redesign proposed replacing blank charts with hatched stale plots | Retain last-observed plots when dated values exist and visibly label them stale. Empty evidence gets a brief explanation with a relevant link. |
| Earlier redesign proposed lightweight chart libraries | HTML, CSS and existing SVG are sufficient for these changes. The owner permits lightweight UI libraries if a concrete need emerges. |

## Shared interface

Use the warm paper and ink tokens, restrained green links and vermilion for unavailable sources and issues requiring attention. Support the existing dark preference.

Use Fraunces at a modest size for each page heading, approximately 2.4rem desktop and 1.8rem phone. The heading must leave useful information in the opening viewport. Body text stays in the existing sans family. Use tabular numerals for data.

Provide one consistent link vocabulary.

- Navigation and segmented links have explicit selected, hover and keyboard-focus styles.
- Standalone application names and sortable headings use weight or color. Hover may underline their text.
- Inline prose links remain underlined.
- Click targets are at least 44 px where they act as primary controls or rows.
- Status does not rely on color. Text must distinguish fresh, stale, unavailable, unknown and confirmed zero.

Keep the masthead and navigation within 140 px combined at 390 px width with default browser text sizing. A single scrollable navigation row may overflow inside its own container. The page itself must fit the viewport. Keyboard focus must reveal offscreen links.

All six routes continue to work directly. Preserve details, search, sorting, filters, range selection, pagination, board lanes and safe outbound links through their existing entry points.

## Today

Rank the lead message using available snapshot facts.

1. Unverified queue outcomes or stalled attempts when their counts are available.
2. Submission progress when evidence is complete.
3. A short unavailable or unverified submission message when no supported queue check exists.

Examples include “8 outcomes need checking”, “2 stalled applications” and “2 submissions today”. Do not label an unknown outcome as an unsent application or a review request.

Use a single contextual line to explain the consequence of stale data. Keep Daily submission goal explicit. If a queue count is stale, show “Last recorded queue count” with its known age when available.

Each Worth checking item should have a concise label and a destination that matches its promise. A queue evidence link can say “Inspect queue records”. A link to the source summary must not promise an affected-application list.

Add up to five recent applications below the summary, with company, role, recorded stage and submitted date when available. Use the existing canonical application records and stable detail URLs. Sort by known submitted date descending, with undated records last. A brief freshness note covers the list when tracker evidence is stale. Omit the list when no canonical rows exist.

Show the weekly chart when useful observed values or a verified zero exist. Keep honest empty-state handling in Analytics. Place technical activity, timezone and coverage explanations inside Data details.

## Applications

Keep company and role together. Retain independent company and role sorting via the existing query fields. Show compact Stage, Source and Submitted columns. Avoid breaking stage words or dates. Long companies and roles may wrap naturally.

Use the same segmented styling as Analytics presets. Keep visible search and stage filters. On phones, use a full-width search input and a second row containing Stage and Apply filters. Preserve all active filters, sorting and dates when submitting the form or changing view.

At 390 × 844, the first matching application card should start above 540 px under normal unfiltered fixture data. Provide a readable no-results state.

## Analytics

Use concise range labels and the shared segmented control. Show the selected range using the shared visible-date formatter. Native date inputs continue to use ISO dates.

If the main chart has no trustworthy plotted observations, explain the condition in one short sentence and link to the source needed for that metric. Show an existing useful stage or funnel section open by default when its report contains meaningful counts. Keep optional technical and lower-priority breakdowns collapsible.

Never generate chart values or conversion rates from unknown outcomes. Preserve application drilldowns, period selection and company filtering.

## Runs

Lead an unavailable trace view with “Run history is unverified” or equivalent clear wording. State briefly that incomplete history cannot establish whether runs occurred. Place collection metadata, unsupported joins and sanitization details inside a disclosure.

When records exist, retain failed/incomplete-first sorting, pagination and run details. Tool calls and logs remain sanitized by existing logic. Name the evidence destination clearly.

## Tailoring

Lead with a concise result grounded in records, such as “Review decisions unknown for 87 CV versions”. Describe the count as a version count unless the data proves it represents distinct CVs or applications.

Replace the misaligned cards with a single responsive comparison table.

| Decision | Model review | Your review |
| --- | --- | --- |
| Accepted | count | count |
| Not accepted | count | count |
| No recorded decision | count | count |

Retain each original population and the distinction between model evidence and explicit owner evidence. Never call missing owner evidence rejection or call every unknown item unreviewed.

Show source freshness beside the summary. Put denominator methodology, artifact identifiers, unknown provenance and records without a usable artifact head into How this is counted or Evidence details. Keep each count once.

Rework reasons should be visible when supported data exists. Preserve the heuristic qualification on potential tailoring mismatches and keep the explanation available in details.

## System health

Preserve the compact severity-sorted source ledger. Use friendly labels such as Application tracker, Submission records, Review decisions, Pre-submission checks and Run history where their meaning is supported by current source contracts.

Show a short consequence, such as “Application stages may be out of date”, only when that source is known to affect the field. Keep internal identifiers, collection timestamps, errors, thresholds and record counts inside expandable provenance.

Keep “Age unknown” explicit where needed. Avoid repeating “Last observation” on every row if the column already has that heading. Preserve source fragment targets used by Today.

## Acceptance and verification

1. All six direct routes, record details and the existing GET forms work with fresh, stale, unavailable and missing snapshot fields. Genuine zero stays distinct from unknown. Old records and existing query parameters remain supported.
2. Today priorities come from real counts. Recent applications preserve canonical identity and accurate date ordering. A destination never promises unsupported records or actions.
3. Model and owner counts remain separate. Unknown-only review history does not display 0%. A displayed rate keeps its original supported denominator semantics, explained in details.
4. At 1440 × 1000 and 390 × 844, every page fits horizontally, focus is visible, and control labels remain readable. Verify the phone header-height and first-record constraints with browser measurements.
5. Read and compare actual rendered desktop and phone views. Check dark and light styles, first viewport density, selected links, keyboard navigation, filters, sorting, board view, date range and expanded evidence.
6. Run focused dashboard views, charts and server suites plus repository-required offline checks. The unchanged baseline queue suite currently fails its write-back assertion on this host. Report whether the same failure persists.
7. Add focused regression checks only for changed evidence interpretation, selection or sorting behavior that existing tests do not cover. Avoid tests tied only to wording or CSS.
8. Deliver the updated test preview and an independent code review of the completed diff. Address actionable review findings before handoff.

## Delivery

Implement in the current Morning Edition worktree. Keep private captures and runtime cache outside commits. Update the ignored BACKLOG.md with actual working state. The test service reads the existing projection cache from the separate preview worktree on the runner host.

The manager owns design decisions and spec interpretation. GPT-6 Luna with xhigh effort performs implementation, routine repository inspection and verification. A separate GPT-6 Luna xhigh task reviews the completed diff against this spec and supported behavior.

## Follow-up priorities from the fresh council

Implement these changes in the same preview worktree.

1. Tailoring comparisons must be grounded in paired evidence. Count CV versions with an explicit accepted or not-accepted model decision and an explicit accepted or not-accepted owner decision. When there are no comparable versions, show “Mismatch comparison unavailable” and one short explanation that both decisions are needed. Do not foreground a zero mismatch cue. When comparisons exist, state the supported comparison population and retain the qualification that flags are review cues. Unknown decisions stay excluded from the comparison, with their existing counts preserved.
2. Reveal the current navigation link on initial page load and history restoration, including direct links to Runs, Tailoring and System health. Scroll only the tab strip horizontally. Preserve document scroll, keyboard focus and the compact header. Hide the cosmetic scrollbar while retaining touch, mouse and keyboard scrolling. Avoid smooth motion that delays the active state. Handle resize if it would hide the active link.
3. Replace visible technical labels such as “canonical applications”, “heuristic cue” and “First-pass” with concise owner language. Keep precise methodology inside existing details. Explain the Applications and Analytics population difference using actual current data contracts and counts. Do not assume every difference is caused by unmatched queue attempts. Preserve numeric semantics, query filters and date ranges. Identify whether each total represents tracked applications, unmatched records or date-selected evidence and show only the explanation needed for the current selection.

Verify unavailable, partial and known Tailoring comparisons with synthetic evidence. Check initial active-tab visibility on direct phone routes and history navigation. Preserve all existing safe HTML escaping and GET navigation.

## Owner decision on mobile Applications

Use compact list rows separated by horizontal rules in the phone Applications table view. Replace the individual card boxes, rounded corners and inter-card gaps. Keep company and role readable, with stage, source and submission date as quieter supporting information. Long text may wrap. Make the existing application-detail link recognizable and keyboard accessible. Unmatched rows without a detail destination remain honest static rows. Preserve every existing filter, sort, pagination and detail URL, and retain the desktop table and Board representations. Verify the actual 390 px layout with long company and role names.

## Approved structural implementation plan

The owner requested planning and execution of all five outstanding recommendation groups. This section supersedes earlier opening-screen and empty-state decisions where they conflict. Preserve the owner-approved mobile ruled rows and existing verified behavior.

### 1. Today becomes an application brief

Opening order on both desktop and phone is the compact snapshot line, a short task heading, identifiable applications needing inspection, a small progress summary, then recent applications. Diagnostics move into an affected-data disclosure or the existing health destination.

- Reuse the existing queue-check targets and canonical application keys. Show matched outcome-unknown and stalled items directly, with company, role, reason and an explicit View application link. Do not require opening an aggregate disclosure to identify the first tasks.
- Deduplicate a repeated application in the opening list. Preserve the number and kinds of recorded checks when multiple attempts belong to one application. Task labels must distinguish counts of applications from counts of attempts.
- Show the first three application tasks in full, with a plain disclosure for further items when needed. Keep the list compact enough for at least one identifiable task and its link in a 390 × 844 opening viewport.
- Unmatched attempts get a separate short queue-evidence link stating that their application is unidentified. Never invent a company, detail URL or next external action.
- If no attributable task exists, show supported progress and recent applications. Explain an unresolved unmatched count concisely when present.
- The historical queue zero loses headline prominence. A secondary summary retains its exact recorded value and freshness qualification. Confirmed submissions, configured goal and remaining progress use the existing verified coverage rules.
- Avoid duplicating source-state paragraphs. Keep material uncertainty visible next to affected progress, with source evidence available on demand. Do not imply that a globally fresh source guarantees a recorded owner decision.

### 2. Separate hiring status and automation-related status

Inspect the repository's authoritative stage definitions and source contracts before adding a display grouping. Keep all existing canonical stages and numerical reporting semantics.

- Render a clear hiring-status group and a distinct preparation/automation group. Put unresolved or unclassified states in a clearly labelled neutral group where needed.
- Apply one explicit display mapping, grounded in the existing definitions. Show Applied as Applied. Do not infer Awaiting reply, successful submission, response history or stage transitions.
- These are distributions of tracked application records. Do not label a group as a count of attempts unless its underlying rows are actually attempts.
- Use horizontal bars with direct count labels from a common zero baseline. Show group totals and the overall application population. Omit percentages when subgroup denominators would confuse the comparison.
- Retain all-dates semantics for the existing current-status report. Place the all-dates heading and grouped status visual before, and visibly outside, the separate date-filtered Submission activity section. Range controls apply within that activity section.
- Move the long population reconciliation into Why counts differ. Keep a concise scope label beside each displayed total.
- Preserve drilldowns using the existing supported filters, with visible links to stage-filtered Applications where a canonical mapping exists.

### 3. Compress unavailable views

- When both Tailoring review columns contain only unknown decisions, lead with the version count and unavailable-comparison sentence. Put the full numeric decision table under Review counts. Keep known evidence visible when a column contains actual decisions. Preserve all existing pairing rules and denominator semantics.
- Keep review-source freshness secondary and label it as collection freshness. Retain source evidence, methodology and mismatch qualifications in the existing disclosures.
- Render unavailable or unchartable submission metrics as a compact notice and a source link. An empty metric must not occupy a large bordered chart panel before useful information.
- Runs retains a single honest empty-state explanation and its evidence link. No unsupported run chart or synthetic zero.

### 4. Finish table affordances

- Display a legible Company / role heading with a visible separator and space. Preserve independent company and role sorting through the existing query fields.
- Show a direction indicator on the active sort field and provide meaningful accessible sort labels. Expose the selected order for the desktop table. Keep GET query preservation and mobile filters intact.
- Right-align numeric Tailoring counts and consistently align exact counts in analytics tables.
- Add explicit Source, Freshness and Last update headers to the desktop source ledger. On phone, keep clear source/status/age relationships without redundant headings on every row.
- Replace the raw companies source label with a friendly label grounded in its contract.
- Keep mobile Applications as ruled rows. Do not restore the discarded cards.

### 5. Useful data graphics

The grouped status bars are the primary live-data graphic. Preserve a compact weekly confirmed-submissions chart using the existing report and interval drilldowns when verified dated evidence is present.

- Distinguish confirmed submissions from recorded submission claims and other dated evidence. A dated application does not prove a confirmed submission.
- Use actual selected-range weekly bins, direct counts and clear interval labels. Retain inspectable exact values.
- Unknown intervals must appear as gaps or explicitly unknown entries. A verified zero may have a zero-height bar. Last-observed stale values remain labelled stale. Do not fabricate series values to fill an empty period.
- Derive a goal reference only from the actual configured weekday/weekend schedule if adding one. A daily goal of one does not automatically imply seven per week. A goal line is optional.
- Do not add a funnel or transition-flow graphic from current-stage snapshots. Keep any pre-existing evidence-based funnel accessible with its existing cohort qualification.
- Use the existing HTML/CSS/SVG infrastructure unless a concrete requirement warrants a lightweight dependency.

### Verification and handoff

Implement the five groups together in the existing preview worktree. Add focused regression checks for task identity/counts, truthful status grouping/populations, review-summary conditions and chart coverage handling where existing tests miss the changed behavior.

Run dashboard views, charts, server and relevant reporting suites on the Linux host. Check desktop 1440 × 1000 and phone 390 × 844 in the actual browser, including direct detail links, keyboard focus, active phone navigation, table sorting, GET filters, range selection and Board. Capture the first screen of Today, Analytics, Tailoring, Applications and System health outside the Git worktree for manager review.

Update the same test preview, run an independent Luna xhigh review, resolve actionable findings, then give the owner the working URL and concise known limitations. Preserve the existing separate production service and read-only cache.
