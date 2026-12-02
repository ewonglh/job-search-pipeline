# Design direction

Status: foundation (issue #63, ADR 0006). Tokens and shared components exist; the screens are restyled in #65, #66 and #67. Product truth lives in `PRODUCT.md`.

A quiet working tool for revision, in the Monokai Pro palette: Monokai Pro Light (Sun filter) and Monokai Pro Classic for dark, following the operating-system setting until the student picks one with the theme toggle (saved in this browser). Hints open in a popover, not a hover tooltip, so they work on a phone and by keyboard. Purple accent, and one amber or yellow mark that means "your chosen answer". Controls are pills with a soft shadow. Serif for the question prompt, sans for the interface, mono for code only. Rows and rules before cards.

## Why this look

Students drill for long sessions, on a laptop with the keyboard and on a phone. The question is the content, so it gets the serif and the width; everything else stays plain and out of the way. The yellow mark is the one memorable element: a chosen option is underlined like an answer marked on paper, and it is never used for decoration.

## Tokens

All values live in `src/tokens.css`. `src/theme.css` maps them to Tailwind and shadcn/ui names, so there is one source. Components must not carry their own colour values.

| Role        | Light     | Dark      | Use                                                        |
| ----------- | --------- | --------- | ---------------------------------------------------------- |
| surface     | `#f8efe7` | `#2d2a2e` | page background                                            |
| paper       | `#fdf7f3` | `#221f22` | cards, popovers, the active tab and toggle                 |
| ink         | `#2c232e` | `#fcfcfa` | text                                                       |
| muted       | `#72696d` | `#939293` | secondary text                                             |
| accent      | `#7058be` | `#ab9df2` | primary action, focus ring                                 |
| line        | `#d2c9c4` | `#5b595c` | rules and borders                                          |
| line-strong | `#8f8689` | `#7c7a7d` | group edges and row dividers that must be seen (3:1)       |
| hover       | `#eee5de` | `#403e41` | hover fills, segmented tracks                              |
| marker      | `#b16803` | `#ffd866` | the chosen-answer underline only                           |
| danger      | `#b94065` | `#ff6188` | wrong, errors; always with an icon and a label             |
| caution     | `#9e5d03` | `#fc9867` | lucky guess, reason incomplete; always with icon and label |
| banner-1    | `#2271b2` | `#78dce8` | course banner, first course (blue)                         |
| banner-2    | `#23764f` | `#a9dc76` | course banner, second course (green)                       |
| banner-3    | `#2c232e` | `#c1c0c0` | course banner, third course (the page ink)                 |
| banner-4    | `#6b5a4e` | `#bfae9f` | course banner, fourth course (taupe)                       |
| on-banner   | `#ffffff` | `#2d2a2e` | text on a banner                                           |

Dark values are the official Monokai Pro Classic palette. Light values are the official Monokai Pro Light (Sun) palette as published in community ports of the theme, except accent, danger and caution, which are darkened from the official purple, red and amber so text reaches 4.5:1.

Banners use only colours no role owns: blue and green, then the page ink, then a warm taupe, so no course borrows the action purple, the answer yellow, the wrong pink or the caution orange. They are flat colours until the owner supplies original or licensed images.

Contrast for every text pair, in both schemes, is tested in `src/tokens.contrast.test.ts` (4.5:1 minimum).

## Type

- Question prompts: Source Serif 4, about 1.25 to 1.625rem, line length under 65 characters.
- Interface: Public Sans.
- Code: JetBrains Mono, code and data only.
- ST2132 maths is rendered with KaTeX. Its code and styles load only when a formula is displayed.
- Fonts are self-hosted through Fontsource; no third-party font request.

## Components

Shared components are shadcn/ui on Base UI, in `src/components/ui/`. They are project code, edited to this direction: the default control is a 44px touch target and a pill. Buttons carry a soft shadow that flattens when pressed. Toggle groups and tabs are a pill track with a raised active item; a selected toggle also shows bold text and a marker underline.

Present: button, toggle and toggle group, tabs, popover, tooltip, progress. Add a component only when a screen needs it.

## Rules

- Put the task and the student's work first. One primary action per view.
- Keep labels short and name the action: "Check answer", not "Submit". A status is a word plus an icon, never colour alone.
- Rows and hierarchy before cards. No gradients, decorative charts, streaks, invented scores, or unimplemented controls.
- Use semantic tokens only. No raw hex or px literals in new styles.
- Visible keyboard focus, reduced motion respected, usable at 320px and at 200% zoom, with long notation and multiline code.
- Motion only answers a person's action. No entrance animations.
- Options of choose-one and choose-all questions are shown in a different order on each attempt, so an answer cannot be memorised by position. "None of the above" and "All of the above" stay last. Number keys follow the order shown.
- A question can have several wordings. The first time you meet it you see the original; later attempts show another wording when one exists, never the one you saw last. Counts and coverage are per question, not per wording.
- Number keys 1 to 5 choose options in a drill. The list of shortcuts opens from a separate Shortcuts button, not a permanent panel.
- Load heavy tools (editors, maths rendering, document viewers) only in the routes that need them.
- UI changes need human visual review alongside automation; record the revision and the reviewed scenarios in the PR.

## Screens

Agreed with the owner on 18/11/2026. Each screen is built by its own issue (#65 shell, #66 practice, #67 essay and ladder, #71 study time, #72 dashboard, #73 course page).

- **Shell.** A slim top bar, the same on phone and laptop, no sidebar. The app name always goes home. Inside a course it shows a breadcrumb trail (`Courses › CS2100 › Drill: MIPS`) where every earlier step is a link; on a phone the trail shrinks to the step above (`‹ CS2100`). Entry to Practice, Essay and Ladder is on the course page, not in the bar. The theme toggle sits at the end. On the dashboard it shows the app name and the theme toggle. During a drill it shrinks to a progress bar and a close button.
- **Dashboard (first screen).** Course cards in a grid: three columns on a laptop, one on a phone. Each card has a coloured banner with the course code (a flat Monokai colour until the owner supplies images, which must be original or licensed, never course slides), the course name, a coverage bar (right last time, wrong last time, not attempted, with counts), last practised, time spent, and an exam countdown only if a date is set. A course with no attempts shows an empty bar, "Not started" and a Start button. No "How this works" panel, no long copy, no scores.
- **Today.** A card at the top of the course page: "n of m done", a progress bar, Start or Continue, and once finished an optional "Another N". The set is drawn once per course per local day (wrong last time, then not seen for a day, then never answered), leaning towards the weakest topics, and is the same all day. Size 5, 10, 15 or 20, applying from the next set. The dashboard card shows "Today: n of m" as text only, because the card is one control. No streaks or reward copy.
- **Course page.** Topic rows: name, a coverage bar (right, wrong, not attempted), a level word with the right-last-time count, and a Drill button. Entry actions are rows in the same card style (Practise with no count, Essay, Ladder, "Retry wrong (n)", Review, mock); no filled pill, because purple fill is for Drill and "Check answer". An optional exam date field. Time spent per day for the last 14 days as a labelled bar chart with a text alternative.
- **Drill.** One centred column about 65 characters wide. The question in serif, options as full-width rows with a large 1 to 5 number, a raised row with the marker underline for the chosen option, and one primary "Check answer" button (fixed to the bottom on a phone). Hint opens a popover; Shortcuts opens from a separate button.
- **Feedback.** A result strip under the options: an icon, a word and the explanation. Correct and wrong rows are marked. No banner, confetti or streaks. A correct pick is never presented as proof of applied skill.
- **Essay and ladder.** The same shell and column as the drill, longer. The prompt in serif, a wide text area for the student's writing, tabs for rungs, and marking evidence as rows below.
- **Course identity.** The banner colour and the course code say which course you are in. The accent (purple) stays the single action colour and the marker colour stays reserved for a chosen answer.
- **Theme.** Follows the system until the student chooses, then remembers the choice in the browser.

## Specimen

`pnpm dev` then open `/specimen.html` to see every token and shared component. It is development only and is not part of the production build.

## Migration state

The shell (#65), study time (#71), dashboard (#72), course page (#73), practice runner (#66), essay and ladder (#67) use the shared Tailwind styles.

The app and specimen share Tailwind Preflight (#58). Lists that show markers opt in with `list-disc` or `list-decimal`. Values outside Tailwind's standard utility scale have role-named tokens in `src/tokens.css`.

The dashboard and course page share their course banner. The course and essay lists share a navigation row, and the drill and essay share a prompt heading (#59). Lucide icons use Tailwind sizes and inherit colour. Hide decorative icons from assistive technology and give icon-only controls an accessible name (#60).
