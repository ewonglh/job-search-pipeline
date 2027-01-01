# Setup

Three tracks, same pipeline. Pick the one that matches what you already run.

Common prerequisites for all three:

- Python 3.9 or newer, stdlib only. Installing the `jobpipe` command is optional.
- `git`
- `gh` authenticated once: `gh auth login`. Not needed for
  [local approval](#without-github-local-approval).
- A resume repo of your own. The scripts read `data/postings.json` and
  `applications.yaml` from a clone, and open PRs against it.

## Quick start with `jobpipe`

New here? [docs/first-hour.md](docs/first-hour.md) is a step-by-step first-hour
guide for both local approval and GitHub PR approval, with `doctor`
troubleshooting.

The `jobpipe` command puts one `config.yaml` in front of the scripts, so you do
not export the variables below by hand:

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install .                    # or: pip install -e . while developing
jobpipe init                     # writes ~/.config/jobpipe/config.yaml and state files
# edit github.repo in config.yaml, then clone that repo to repo_dir
jobpipe doctor                   # exits 1 until every required check passes
jobpipe rank -- --top 10         # arguments after -- go to the script
```

- Config file: `--config PATH`, then `$JOBPIPE_CONFIG`, then
  `~/.config/jobpipe/config.yaml`. Every key is in
  [`examples/config.yaml`](examples/config.yaml).
- The format is a strict YAML subset, described at the top of
  [`jobpipe/miniyaml.py`](jobpipe/miniyaml.py). Unsupported syntax and unknown
  keys stop with an error.
- The mapping from keys to variables is the `SETTINGS` and `DATA_FILES` tables in
  [`jobpipe/config.py`](jobpipe/config.py). A mapped value replaces the same
  exported variable. A key you leave out sets nothing.
- `init` never overwrites a file. With `--data-dir PATH` it writes that path into
  a new config only.
- `gates.yaml` and `companies.yaml` live in `data_dir` unless you set `gates` or
  `companies`. `doctor` checks them with the scripts' own parsers.
- `jobpipe review` runs `tailor_preflight.py`. `jobpipe drain` passes its
  arguments to `queue.py` and prints the next item when there are none. Neither
  one merges or submits anything.
- `jobpipe automerge` reports PRs that passed every readiness check. Passing
  `-- --apply` merges them, but only when `auto_merge: true` is set in
  `config.yaml` (default `false`); otherwise it refuses before any GitHub
  write. The script rechecks the live PR state and head, then merges with
  `--merge --match-head-commit <reviewed sha>`.
- `jobpipe drop --pr N --note TEXT` marks a queued, retry_later, blocked or
  outcome_unknown queue item as skipped with the owner note and audit entry,
  under the queue lock and through the shadow mirror.
- `jobpipe retry --pr N [--note TEXT]` requeues a blocked, failed or retry_later
  queue item under the queue lock and shadow mirror. It refuses outcome_unknown
  (reconcile it first), in_progress, submitted and already queued rows.
- `jobpipe repair-metadata --pr N [--dry-run]` aligns a queued, blocked or
  retry_later row's company, role and source with its uniquely matching current
  posting, records the change in `metadata_repair_history`, and mirrors through
  the shadow database when configured. `--dry-run --json` prints the proposed
  change without writing.
- `jobpipe reconcile --pr N --outcome sent|not_sent [--note TEXT]` resolves an
  outcome_unknown row through `queue.py reconcile`, recording the owner note as
  evidence. It refuses any row that is not outcome_unknown.
- `jobpipe hold --company NAME [--until YYYY-MM-DD] [--reason TEXT]` and
  `jobpipe unhold --company NAME` edit `gates.yaml` atomically under a lock,
  keeping comments and other entries, and sync the shadow policy table when
  `shadow_db` is configured. A hold without `--until` is permanent.
- `jobpipe run --lane discover|rank|tailor|automerge|enqueue|shadow-diff
  [--apply]` dispatches one existing lane; `--apply` is only valid for
  `automerge` and still requires `auto_merge: true`. Unknown lanes are refused.
- The commands above accept `--json`. Refusals exit 2 and print a structured
  `{ok: false, error: {code, message, hint?}}` object on stdout.

### Market packs

`market` in `config.yaml` names a file of defaults for one job market:

| Pack | Sources | Locations | Posting age | Rubric |
|---|---|---|---|---|
| `sg-internships` | InternSG, ATS boards | Singapore, remote | 7 days | `scripts/rubric.yaml` |
| `generic` | none built in | any | 14 days | `markets/generic-rubric.yaml` |

- A key in `config.yaml` wins over the pack. Without `market` the scripts keep their
  own defaults, which are the values of `sg-internships`.
- For your own market, copy [`markets/generic.yaml`](markets/generic.yaml) and set
  `market: ./my-market.yaml`. Relative paths start from `config.yaml`.
- A pack sets the sources, location filter, rubric, age limit and time zone. The
  requirement checks in `eligibility.py` read your profile, not the pack.

### Without GitHub (local approval)

With `approval: local` you approve in the SQLite store. No GitHub account, resume
repo or agent is needed. See it work on made-up data, offline:

```bash
jobpipe demo
```

Then set up your own:

```bash
jobpipe init --approval local --market generic
# put master/resume.tex and data/profile.yaml in repo_dir, a plain folder here
jobpipe doctor
jobpipe seed postings.json       # a JSON list; company and role are required
jobpipe agent tailor 1           # or put the files to send in the packet yourself
jobpipe agent review 1           # optional
jobpipe approve 1 --note "ok"    # you, never the agent
jobpipe claim
jobpipe agent submit 1           # or fill in the form yourself, then:
jobpipe submit 1 --evidence "confirmation 123"
jobpipe export-tracker           # <data_dir>/applications.yaml, or --format json
jobpipe status
```

- `seed` makes a packet directory for each posting. `posting.json` in it is the
  advert. **Every other file in it is sent**, so keep drafts elsewhere.
- An approval covers the packet, the posting, the master resume and the profile by
  hash. `claim` compares them again. After any change the application is blocked
  until you approve it again.
- `approve` and `claim` apply `gates.yaml`, `skipped.yaml` and the posting age limit.
  They stop when either file is missing.
- `submit` only records what you sent. `release` queues a claim again after you have
  checked that nothing was sent.
- `tailor`, `review`, `automerge`, `enqueue` and `drain` work on pull requests and
  stop with the local command to use. `discover` needs `--dry-run`; feed its
  `--json` output to `seed`.
- The new commands stop with `approval: github`, where the flat files and pull
  requests still decide. `export-tracker` then needs `--output` and never replaces
  the resume repo's `applications.yaml`.

### Agents and notifications

These settings apply to `jobpipe agent` and to `approval: local`. The GitHub lanes
do not use them.

- `agent: manual` prints a checklist and waits for your answer. Without a terminal it
  leaves the step open and prints the command that finishes it.
- `agent: {runner: omp, cmd: [...]}` runs any command-line agent, without a shell.
  `{prompt}` is replaced by the instructions; without it they arrive on stdin. The
  agent reports in a small JSON file named in the instructions.
- A review by an agent is advice and never approves. A submission without a clear
  result is blocked as `outcome_unknown` and is not claimed again until you settle it.
- `approve` and `release` refuse to run inside an agent's process. That stops a
  confused agent, not a hostile one: an agent with a shell under your account can
  still edit your files. Use a separate account when that matters.
- `notify: stdout` is the default. `webhook` posts JSON to `notify.url` or
  `$JOBPIPE_WEBHOOK_URL`. `telegram` needs `notify.chat_id` and
  `$JOBPIPE_TELEGRAM_TOKEN`; the token is never read from the config.
- `jobpipe notify "Test"` sends one message. A failed message is a warning and never
  undoes a change.

### SQLite store (shadow mode)

With `approval: github` the flat files are still the only state the lanes read. These commands build and
check a SQLite copy at `<data_dir>/jobpipe.sqlite3`:

```bash
jobpipe import-legacy --dry-run  # counts, duplicates and conflicts; writes nothing
jobpipe import-legacy            # repeatable; never changes a flat file
jobpipe shadow-diff              # exits 1 when the copy and the files differ
jobpipe shadow-diff --scope queue  # exits 1 only on queue.py queue-row drift
jobpipe requeue-due --dry-run    # blocked rows whose retry time has passed
```

- States and legal moves: [`jobpipe/states.py`](jobpipe/states.py).
- Rows for one posting become one application. The order of preference is outcome,
  submitted, queued or claimed, blocked, skipped, failed. Every original row is
  kept in `payload_json`.
- `gates.yaml` becomes one `policy` row for each company alias and host. A gate
  without a date, or dated 2099 or later, is a ban; any other is a hold that
  includes its last day. A gate removed from the file is switched off.
- A queued row on the skip list, or under an active ban or hold, cannot be claimed.
- Do not run `requeue-due` without `--dry-run` while the flat files decide: the
  importer keeps rows moved in SQLite, so `shadow-diff` would report them.
- The database holds the same private notes as the flat files. Keep it out of Git.

#### Mirroring writes as they happen

Run `jobpipe import-legacy` once, then set `shadow_db` in `config.yaml` to the
database file for the lanes. Every `jobpipe` lane passes it to the scripts, so
cron, systemd and shell invocations dual-write the same way. An exported
`JOBPIPE_SHADOW_DB` overrides `shadow_db`; without either, nothing changes.
Relative paths start from the config file.

```yaml
shadow_db: ~/.local/state/job-search-pipeline/jobpipe.sqlite3
```

```bash
jobpipe shadow-diff                                   # do not import first
python3 scripts/shadow_mirror.py skipped --link URL   # after adding a skip row
python3 scripts/shadow_mirror.py reviews --pr 12      # after recording a review
```

Direct `scripts/*.py` runs also resolve `shadow_db` from the config when
`JOBPIPE_SHADOW_DB` is unset, so shell invocations mirror the same way.

- `shadow-diff` imports nothing. An import before it would hide what mirroring missed.
  It also compares the `policy` table with `gates.yaml` (`--gates` for another file).
  With `--scope queue` it exits 1 only for the `queue` source that `queue.py`
  dual-writes; `tracker`, `skipped`, `reviews` and `policy` drift is still checked
  and listed under `informational_counts`/`informational_mismatches` (and on the
  text summary) without failing the check. The default `--scope all` still fails
  on drift in any source.
- A database problem is a `shadow: warning` on stderr. The flat-file write, the exit
  code and stdout stay the same. A locked database can delay a write by about three
  seconds.
- A queue move that the SQLite rules refuse is not mirrored, so it shows up as a
  mismatch. Only merged PRs entering the queue and `--manual-override` submissions
  are copied without the approval check, and their event says so.
- Changes made any other way are not seen: a hand edit, a `git pull` that brings new
  tracker rows, or an edited `gates.yaml`. Record the row with `shadow_mirror.py`, or
  run `jobpipe import-legacy` after you have read the diff.

#### Repairing a diverged shadow database

Read `jobpipe shadow-diff` first: importing before reading it hides what
mirroring missed. `jobpipe import-legacy` refreshes rows the flat files own,
but it never removes an application whose rows are gone from them. To remove
extra rows left by a stray write, move the database aside, rebuild it from the
flat files, and check the result:

```bash
jobpipe shadow-diff                                   # record the drift first
mv ~/.local/state/job-search-pipeline/jobpipe.sqlite3 \
   ~/.local/state/job-search-pipeline/jobpipe.sqlite3.bak
jobpipe import-legacy
jobpipe shadow-diff --scope queue                     # exits 0 when clean
```

The flat files stay authoritative. The rebuilt copy still reports any future
missed mirror write on the next `shadow-diff`.

| Command | Script |
|---|---|
| `discover` | `discover.py` |
| `rank` | `rank.py` |
| `tailor` | `tailor.py` |
| `review` | `tailor_preflight.py` |
| `automerge` | `automerge.py` |
| `enqueue` | `queue.py enqueue` |
| `drain` | `queue.py` |
| `serve` | `dashboard_server.py` |

The scripts still run directly, as the rest of this guide shows.

## Manual environment

Set these before running a lane. Keep the private resume clone and mutable
runtime state outside the code checkout:

```bash
export JOBSEARCH_GH_REPO="owner/private-resume"
export JOBSEARCH_REPO_URL="https://github.com/owner/private-resume.git"
export JOBSEARCH_REPO="$HOME/.local/share/job-search-pipeline/resume"
export JOBSEARCH_TRACKER="$JOBSEARCH_REPO/applications.yaml"
export JOBSEARCH_QUEUE="$HOME/.local/state/job-search-pipeline/queue.yaml"
export JOBSEARCH_SNAPSHOT_ROOT="$HOME/.local/state/job-search-pipeline/submission-snapshots"
export JOBSEARCH_SKIPPED="$HOME/.local/state/job-search-pipeline/skipped.yaml"
export JOBSEARCH_DEADLINES="$HOME/.local/state/job-search-pipeline/deadlines.yaml"
export JOBSEARCH_OUTBOX="$HOME/.local/state/job-search-pipeline/outbox"
export JOBSEARCH_WORK="$HOME/.local/state/job-search-pipeline/work"
export JOBSEARCH_SUMMARY_STATE="$HOME/.local/state/job-search-pipeline/summary_state.json"
export JOBSEARCH_REVIEW_STATE="$HOME/.local/state/job-search-pipeline/review_state.json"
export JOBSEARCH_ACTIONS_STATE="$HOME/.local/state/job-search-pipeline/actions-state.json"
export JOBSEARCH_DASHBOARD_OUT="$HOME/.local/state/job-search-pipeline/dashboard/index.html"
export JOBSEARCH_RECRUITMENT_LEDGER="$HOME/.local/state/job-search-pipeline/recruitment_events.json"
export JOBSEARCH_INGEST_STATE="$HOME/.local/state/job-search-pipeline/email_ingest_state.json"
export JOBSEARCH_PROJECTION_DB="$HOME/.local/state/job-search-pipeline/projection/index.sqlite3"
export JOBSEARCH_PREFLIGHT_STATE="$HOME/.local/state/job-search-pipeline/preflight_records.json"
export JOBSEARCH_EMAIL_ADDRESS="mailbox@example.invalid"
export JOBSEARCH_EMAIL_FOLDERS="INBOX,Archive"
mkdir -p "$(dirname "$JOBSEARCH_REPO")" "$(dirname "$JOBSEARCH_QUEUE")" \
  "$JOBSEARCH_SNAPSHOT_ROOT"
mkdir -p "$(dirname "$JOBSEARCH_SUMMARY_STATE")" "$JOBSEARCH_OUTBOX" "$JOBSEARCH_WORK"
```

Use the same values in the scheduler environment. Cron does not inherit your
interactive shell variables. Empty or malformed path overrides stop with a
configuration error instead of resolving to the current directory.

Create the queue store once, before the first enqueue:

```bash
python3 scripts/queue.py init
```

- A missing queue is an error, never an empty queue. Every queue command stops
  and prints the `init` command ([`scripts/queue.py:537`](scripts/queue.py#L537)).
- `init` never overwrites. On an existing store it validates and leaves it as is.
  ([`scripts/queue.py:598`](scripts/queue.py#L598))
- A valid `[]` queue and a valid older queue load unchanged. A malformed queue
  stops writes and is not repaired automatically.
- `enqueue` and `claim` refresh `origin/main` first and read
  `applications.yaml` from the commit that fetch returned. If the refresh fails
  they stop, even when a cached copy exists. Check network access and
  `gh auth status`, then rerun ([`scripts/queue.py:929`](scripts/queue.py#L929)).
- `automerge.py` applies the same rule to its tracker, master resume and profile
  reads, and reports a missing queue with the `init` command
  ([`scripts/automerge.py:288`](scripts/automerge.py#L288),
  [`scripts/automerge.py:329`](scripts/automerge.py#L329),
  [`scripts/automerge.py:437`](scripts/automerge.py#L437)).
- `automerge.py` validates the posting-age limit at startup and uses one run
  date for freshness checks, including when there are no open PRs
  ([`scripts/automerge.py:552`](scripts/automerge.py#L552),
  [`scripts/posting_admission.py:7`](scripts/posting_admission.py#L7)).
- Before writing, `enqueue` and `claim` recheck the pinned tracker and the
  current queue under the queue lock. A tracker that moved on `origin/main` in
  between stops the write. Rerun to use the new revision
  ([`scripts/queue.py:989`](scripts/queue.py#L989),
  [`scripts/queue.py:1661`](scripts/queue.py#L1661)).

## Email ingestion

The offline command imports normalized JSON and has no mailbox or OpenClaw
dependency. Point the tracker and ledger to private paths as above:

```bash
python3 scripts/email_ingest.py import \
  --messages /path/to/normalized-messages.json \
  --tracker "$JOBSEARCH_TRACKER" \
  --ledger "$JOBSEARCH_RECRUITMENT_LEDGER"
```

The input may be a list of normalized messages or an object with a `messages`
list and optional coverage. Messages use the same fields as
`recruitment_evidence.py`; provide exact dates, stable Message-IDs, and a
complete current body when available. Header-only and oversized messages are
review evidence. The ledger keeps event summaries, hashes and coverage, never
raw body text.

The optional live path requires an OpenClaw installation with its supported
runtime-config and SecretRef SDK modules. Set `OPENCLAW_PACKAGE_ROOT` to that
installation's package root, configure a secure IMAP account with a SecretRef
password, then run:

```bash
node scripts/run-email-ingest.mjs --account account-id --mode initial
```

If only one managed IMAP account is configured, `--account` can be omitted.
`JOBSEARCH_EMAIL_ADDRESS` must be that mailbox's own address so outgoing copies
are recognized. `JOBSEARCH_EMAIL_FOLDERS` is a comma-separated folder list;
the default is `INBOX`. The adapter uses TLS, read-only selection and
`BODY.PEEK`. It sends the resolved password to Python through an anonymous
stdin pipe, not an argument, file or environment variable. SDK and IMAP error
details are suppressed.

Each folder has a private cursor scoped to the account, UIDVALIDITY, scan mode
and exact window. Initial scans use `--mode initial`. Backfills require
`--mode backfill --since YYYY-MM-DD` and accept an inclusive `--until` date.
Matcher repairs require a new name, for example
`--mode repair --repair-name matcher-v2`; they use an independent cursor.
Changing a date window starts a separate cursor so historical UIDs are not
skipped. Runs are bounded by `--max-messages`, `--max-seconds`, body and header
limits, and a folder cap. Re-run an interrupted scan to resume it. Oversized
headers remain in the ledger as unverified provider-bound review items.
The time budget is checked around each IMAP operation, including empty folders;
socket timeouts shrink to the remaining budget. Persistence and local processing
can add overhead, so this is a cooperative scan limit. The managed adapter also
has a separate process timeout. The health output reports skipped folders,
UIDVALIDITY resets, exclusions and incomplete
bodies without exposing message text. `transport_complete` means the selected
UID range was read; `coverage.complete` remains false because transport
completion cannot establish complete callback recall.

Ingestion only writes the private evidence ledger and its private cursor. Review
unresolved events with `outcomes.py review`; stage changes remain an explicit,
separate `stages.py apply-evidence` action.

---

## Track 1: plain cron, no agent

The lowest common denominator. Costs nothing, needs no model, and covers the two
lanes that run unattended safely: discovery and ranking.

### What it can run

| Lane | Runs | Why |
|---|---|---|
| Discover | yes | Pure HTTP plus git. No judgement needed |
| Rank | yes | Scores guarded JDs and checks profile-derived eligibility |
| Queue enqueue | yes | Reads merged PRs through `gh`, appends rows |

### What it cannot run

| Lane | Blocked because |
|---|---|
| Tailor | Needs a model to select and compress resume content per posting |
| Drain | Submitting a form needs judgement at captchas and unseen questions |

Tailoring with cron alone means you write the variant yourself. That is a fine
choice, it is just your time instead of a model's.

### Commands

```bash
cd ~/job-search/scripts

./run.sh --limit 20            # discover, merge new postings into your repo
./run-rank.sh --top 10         # score and print a shortlist
./run-queue.sh                 # append newly merged app/* PRs to the queue
```

Run `python3 queue.py init` once first. `./run-queue.sh` stops on a missing queue.

Each runner is a thin wrapper that cd's to its own directory and calls the
script with your arguments. Read one, they are under 25 lines.

### crontab

```cron
# discovery, every morning
0 8 * * *  cd $HOME/job-search/scripts && JOBSEARCH_GH_REPO=owner/private-resume JOBSEARCH_REPO=$HOME/.local/share/job-search-pipeline/resume JOBSEARCH_REPO_URL=https://github.com/owner/private-resume.git ./run.sh --limit 20 >> $HOME/job-search/discover.log 2>&1

# ranking, after discovery
30 8 * * * cd $HOME/job-search/scripts && JOBSEARCH_GH_REPO=owner/private-resume JOBSEARCH_REPO=$HOME/.local/share/job-search-pipeline/resume ./run-rank.sh --top 10 >> $HOME/job-search/rank.log 2>&1

# queue enqueue, hourly, cheap and silent when nothing merged
15 * * * * cd $HOME/job-search/scripts && JOBSEARCH_GH_REPO=owner/private-resume JOBSEARCH_REPO=$HOME/.local/share/job-search-pipeline/resume JOBSEARCH_QUEUE=$HOME/.local/state/job-search-pipeline/queue.yaml ./run-queue.sh >> $HOME/job-search/queue.log 2>&1
```

Cron does not inherit your shell environment, so each line supplies the repo
settings it needs. Add runtime path overrides to each scheduled command when
they differ from the user-local defaults.

To read the shortlist, cron output goes to a log. Have `run-rank.sh` mail it, or
read the log, or let Track 2 or 3 send it to you.

---

## Track 2: OpenClaw

Supports all six lanes. Email ingestion remains optional; the gateway schedules
the mechanical jobs, and the agent does the tailoring and draining under the
same approval gates.

### Why OpenClaw fits

- Its scheduler has four payload kinds, and the two you want here are `command`
  (shell, no model call) and `message` (a model-backed turn).
  Source: `docs/automation/cron-jobs/payloads.md`, the payload table.
- Command payloads mean the mechanical lanes cost no tokens at all.
- Skills are plain directories the agent reads, so the five lane skills drop in
  without packaging.

### Install and point it at the pipeline

```bash
# from the OpenClaw docs, install track
curl -fsSL https://openclaw.ai/install.sh | bash     # or your preferred method

# skills live in a workspace directory
mkdir -p ~/.openclaw/workspace/job-search/skills
cp -r ./skills/* ~/.openclaw/workspace/job-search/skills/
```

Then tell the agent where the scripts are by making the paths in each
`SKILL.md` absolute, or by exporting `JOBSEARCH_REPO` in the gateway's
environment. A scheduled agent turn does not read your interactive shell rc.

### Scheduling

Mechanical lanes use `--command`, so they cost no tokens:

```bash
openclaw automations create "0 8 * * *" \
  --name "job discover" --tz Asia/Singapore \
  --command "./run.sh --limit 20" \
  --command-cwd "$HOME/job-search/scripts"

openclaw automations create "30 8 * * *" \
  --name "job rank" --tz Asia/Singapore \
  --command "./run-rank.sh --top 10" \
  --command-cwd "$HOME/job-search/scripts"

openclaw automations create "15 * * * *" \
  --name "job queue" --tz Asia/Singapore \
  --command "./run-queue.sh" \
  --command-cwd "$HOME/job-search/scripts"
```

Judgement lanes use `--message`, which starts a model-backed turn:

```bash
openclaw automations create "0 9 * * *" \
  --name "job tailor" --tz Asia/Singapore \
  --session isolated \
  --message "Read the job-tailor skill in the job-search workspace. Run tailor.py --list, handle at most 3 work items, open one PR per posting against $JOBSEARCH_GH_REPO. Report what you opened and nothing else."
```

`--session isolated` keeps each run's context clean and stops a long-lived
session from growing without bound. Use `--session main` only when you want the
run to appear in your main chat thread.

Flags verified against `docs/automation/cron-jobs/payloads.md` (payload table,
agent-turn options) and `docs/automation/cron-jobs/schedules.md` (schedule
kinds, `--cron`, `--tz`).

### What OpenClaw adds that matches this pipeline

- Tool restriction per job: `--tools exec,read` means a tailoring run cannot
  reach the network or a browser unless you allow it.
- Per-job model and fallbacks: `--model`, `--fallbacks`.
- Run history: `openclaw automations runs <job-id>`.

### Optional notification receipt adapter

`scripts/notify_delivery.py` can correlate an already staged notification with
OpenClaw run history. It is opt-in and does not send messages or change any
schedule or route. The caller records its existing gate decision as
`deliver`, `suppressed`, or `silent`; this adapter makes no model call.

Set `JOBSEARCH_NOTIFY_JOB_ID` to the native automation job id. The executable
can be overridden with `JOBSEARCH_OPENCLAW_BIN`; private state defaults to
`~/.local/state/job-search-pipeline/notify_state.json` and can be moved with
`JOBSEARCH_NOTIFY_STATE`.

For an upstream `deliver` decision, save the complete message in a private
UTF-8 file and stage it before exposing its marker:

```bash
python3 scripts/notify_delivery.py --stage-file "$MESSAGE_FILE" \
  --decision-id "$DECISION_ID" --decision-at "$DECISION_AT" --decision deliver
```

The command atomically stores a bounded pending batch before printing
`NOTIFY_BATCH=<id>` and the complete message. The existing native job must
include that output in its run summary. Record suppression or silent no-work
without a payload:

```bash
python3 scripts/notify_delivery.py --record-decision \
  --decision-id "$DECISION_ID" --decision-at "$DECISION_AT" --decision suppressed
python3 scripts/notify_delivery.py --record-decision \
  --decision-id "$DECISION_ID" --decision-at "$DECISION_AT" --decision silent
```

These outcomes create no pending batch and are not delivery failures.
`DECISION_AT` is the immutable upstream event time, including its UTC offset.
Keep both ID and time unchanged on retry. A repeated ID and payload retain the
same batch binding without emitting another message; changed payloads or times
are rejected, including after acknowledgment. A crash between persistence and
output leaves a pending notice for review instead of automatically resending it.

After a run, reconcile pending batches with:

```bash
python3 scripts/notify_delivery.py --reconcile
```

The adapter reads pages using
`openclaw cron runs <job-id> --limit 50 --offset <n> --json` and expects
an `entries` array, boolean `hasMore`, and an advancing `nextOffset` while more
history remains. With `hasMore: true`, `nextOffset` must equal the current
offset plus the number of returned entries, and the page must not be empty. A
finished entry must provide `jobId`, `action`, `summary`,
`runAtMs`, `durationMs`, `status`, `delivered`, and `deliveryStatus`; `runId` or
`sessionId` is required for run identity. It acknowledges only one exact
batch marker with the complete message, matching job and timing, a stable run
identity, `action: finished`, `status: ok`, no run error, `delivered: true`, and
`deliveryStatus: delivered`. Missing, failed, contradictory, ambiguous, and
expired evidence stays pending for review.
When present, `completionStatus` must be `succeeded`. The whole summary must
equal the marker and staged message, allowing only the final newline emitted
by staging. Extra prefixes or trailing content are rejected. Run end time must
not be in the future.

The accepted page shape is adapter schema
`openclaw-automation-runs-offset-v1`. The native CLI does not declare a
structured schema version, and this task did not query live history. OpenClaw
2026.10.1 installed source confirms the CLI in `src/cli/cron-cli` and the run
status/completion mapping in `src/cron/completion-status.ts`; actual live
history compatibility still needs a separate read-only setup check. Other
formats, incomplete pages, pagination gaps, and reads beyond 40 pages fail
closed without advancing discovery progress or acknowledging a batch. Each
reconciliation reads the full paginated history, up to 40 pages, and rechecks
the first page before accepting the scan. If history shifts during pagination,
the scan fails. The stored discovery watermark is
separate from pending batches, suppression decisions, and delivered
acknowledgments. Receipt age is bounded to 24 hours. Legacy numeric positions
are quarantined and never resumed. Valid legacy pending batches are retained
as review-only state; the adapter does not emit or automatically acknowledge
them. No historical notices are recreated.

`--dry-run --reconcile` never fetches native history or writes state, locks, or
diagnostics. A complete synthetic fixture can be supplied with
`--receipts-fixture FILE`; fixture objects use the adapter schema, set
`complete` to `true`, and contain `entries`. Dry-run output reports the
proposed result without persisting it or emitting a batch marker.

State schema 2 retains at least 30 days of terminal decision detail. Capacity
errors remain visible; nothing evicts pending notices. An operator can close a
notice that already has a review reason, without claiming successful delivery:

```bash
python3 scripts/notify_delivery.py --resolve-batch "$BATCH_ID" --dry-run
python3 scripts/notify_delivery.py --resolve-batch "$BATCH_ID"
python3 scripts/notify_delivery.py --compact-before "$UTC_CUTOFF" --dry-run
python3 scripts/notify_delivery.py --compact-before "$UTC_CUTOFF"
```

Closure retains the decision/payload hash, review reason and resolution time;
compaction removes old terminal details only. Pending batches remain intact.
The cutoff must be at least 30 days old and cannot move backwards. A retained
timestamp floor rejects all earlier upstream decisions after compaction, so
forgetting old details cannot replay old notices. Newly resolved details remain
until their resolution time also precedes the cutoff. Back up private state
before maintenance. Never reset the floor or change event timestamps to retry.
Unpublished schema-1 adapter state is rejected visibly; do not delete it to
bypass duplicate protection. Legacy cursor state is quarantined as above.

### What still does not automate

By default, the merge. OpenClaw opens the PR, you read the diff in GitHub, and
you merge it. `automerge.py` reports that a structured review covers the current
PR head and provenance, but a model verdict cannot enqueue it. Your GitHub merge
remains the enqueue gate; narrative approval stays owner-only at drain.

Opt-in `automerge.py --apply` (or `jobpipe automerge -- --apply` with
`auto_merge: true` in `config.yaml`) may perform that merge. It merges only PRs
whose row is ready, after rechecking live `headRefOid`, `OPEN` state and
`MERGEABLE` status, and pins the merge to the reviewed SHA with
`--match-head-commit`. Merge failures are recorded in `automerge-state.json`
under `merge_errors`, successful PR numbers under `merged`, and the run exits
non-zero. Direct script runs require `JOBSEARCH_AUTO_MERGE=true`; missing or
false keeps report-only behavior.

---

## Track 3: Hermes Agent

The same five existing lanes use the same split with a different scheduler.
Normalized email import is available offline; live ingestion uses the optional
OpenClaw managed adapter.

### Install

```bash
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
hermes model          # pick a model, 64K context minimum
```

The upstream repo is `NousResearch/hermes-agent` (not `NousResearch/hermes`,
which does not exist). After install, `hermes setup` is the onboarding step and
`hermes model` picks the model. 64K context minimum is a Hermes requirement, not
this project's.

### Skills

```bash
mkdir -p ~/.hermes/skills
cp -r ./skills/* ~/.hermes/skills/
```

### Scheduling

Hermes cron takes `--skill`, `--timezone`, `--workdir`, and `--no-agent` for
script-only jobs:

```bash
# mechanical, no model call
hermes cron create "0 8 * * *" \
  --timezone Asia/Singapore \
  --workdir ~/job-search/scripts \
  --no-agent --script ./run.sh --limit 20

# judgement, with the lane skill loaded
hermes cron create "0 9 * * *" \
  --timezone Asia/Singapore \
  --workdir ~/job-search/scripts \
  --skill job-tailor \
  --prompt "Handle at most 3 work items. One PR per posting."
```

`[SILENT]` in a skill's output suppresses the notification when there is nothing
to report, which stops a quiet day from paging you.

### What is verified for Hermes

Checked against the live Hermes docs on 2026-11-05, not assumed:

1. The install one-liner: `https://hermes-agent.nousresearch.com/install.sh`
   returns HTTP 200. There is no `NousResearch/hermes` repo; the project is
   `NousResearch/hermes-agent`.
2. `--skill`, `--timezone`, `--workdir`, `--no-agent`, and `--script` are all
   documented `hermes cron create` flags.
3. `[SILENT]` in an agent response suppresses delivery and still saves output to
   `~/.hermes/cron/output/`.

Not verified: a full lane run on a machine with Hermes installed. The lane logic
is identical to Track 2, so a wrong flag is a rename, not a redesign.

---

## Private dashboard

The dashboard reads only the last committed, sanitized projection. Opening the
HTML or HTTP page does not run GitHub, mailbox, model, tracker, or queue
collectors. Collection remains an explicit operator action.

```sh
# Optional first-time or scheduled refresh, run separately from page reads.
python3 scripts/projection.py collect

# Write the self-contained HTML file or print its JSON view model.
python3 scripts/dashboard.py --out "$JOBSEARCH_DASHBOARD_OUT"
python3 scripts/dashboard.py --json

# Start the read-only HTTP process on IPv4 loopback only.
python3 scripts/dashboard_server.py --port 8765
```

The default server is strictly GET-only and rejects every POST/PUT/PATCH/DELETE
with 405. Enable the opt-in action endpoints only on purpose with
`python3 scripts/dashboard_server.py --port 8765 --enable-actions` (or
`jobpipe serve --enable-actions`). Actions require the CSRF token from
`/jobs/api/v1/csrf`, a JSON body, a same-origin request and an `Idempotency-Key`
header, and append an audit line to `actions.jsonl` in `data_dir`. See
[dashboard operations](docs/dashboard-operations.md#opt-in-actions-phase-2b).

The page is at `http://127.0.0.1:8765/`. The exact routes are `/`,
`/index.html`, `/api/snapshot.json`, and `/healthz`; the same routes are
available under the `/jobs` prefix for a Tailscale Serve mount. The API returns
only the projection's versioned allowlist. Missing caches return an unavailable
page and a non-healthy health/API response. Stale sources keep their last-good
facts visible with their error and age.

For a supervised Linux user service, create
`~/.config/systemd/user/job-search-dashboard.service` and substitute the
checkout path if it differs:

```ini
[Unit]
Description=Private cached job-search dashboard
After=network.target

[Service]
Type=simple
WorkingDirectory=%h/job-search-pipeline
Environment=JOBSEARCH_PROJECTION_DB=%h/.local/state/job-search-pipeline/projection/index.sqlite3
Environment=JOBSEARCH_TIMEZONE=Asia/Singapore
ExecStart=/usr/bin/python3 %h/job-search-pipeline/scripts/dashboard_server.py --port 8765
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
UMask=0077

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now job-search-dashboard.service
systemctl --user status job-search-dashboard.service
```

Optional private HTTPS access through Tailscale Serve:

1. Check `tailscale serve status` and use a path that has no existing handler.
2. Add the dashboard at the dedicated `/jobs` path. This leaves the existing
   root handler and other paths in place:

   ```sh
   tailscale serve --bg --https=443 --set-path=/jobs http://127.0.0.1:8765
   tailscale serve status
   ```

3. Restrict access to the serving node/port to the intended tailnet users and
   devices through your Tailscale access-control policy. A URL path is not an
   access-control boundary. Serve is tailnet-only when Funnel is off. Do not
   configure Funnel or a public bind. Review the active Serve map after adding
   the route and confirm every pre-existing route remains.

The command syntax is documented in the
[Tailscale Serve reference](https://tailscale.com/kb/1242/tailscale-serve).
If the installed CLI cannot add `/jobs` without replacing existing Serve
routes, stop and use that installation's route-management interface to add the
dedicated path. The dashboard server itself accepts only the exact routes
listed above and never serves files from the checkout or runtime directories.

Set `JOBSEARCH_DASHBOARD_URL` only when the private dashboard is reachable over
HTTPS. Accepted destinations are Tailscale `.ts.net`, private IP, `.home.arpa`,
or localhost hosts, and the dashboard's root or `/jobs` routes. Credentials,
queries, fragments, arbitrary paths, and public hosts are rejected and never
echoed. With no configured link, the summary still works and says the link is
not configured. `JOBSEARCH_PYTHON` may select the Python 3 executable when the
host does not expose it as `python3`.

`scripts/quiet_routing.py` is a pure policy scaffold; it is not wired into the
OpenClaw scheduler or alert route. Existing alerts remain the default. Any
future activation requires a working fresh dashboard, CLI/web/command parity
on the same commit, and recorded phone and desktop acceptance tied to that commit.
The acceptance remains pending, so quiet routing must remain off. The policy
keeps callbacks, owner decisions, persistent failures, and one recovery per
incident on Telegram; stale dashboard or parity gates fall back to Telegram.
Each mode change records a history baseline to prevent replay. Pending delivery
state remains in the #9 receipt adapter and is acknowledged only from its exact
native delivery receipt; a generated routing decision is not delivery.
The policy keeps new plans in bounded `pending_notices` across restarts and
mode changes. A recovery retry reuses the original incident's notice ID. A
future transport must reuse that ID as the #9 `decision_id`, stage its batch
idempotently, and use #9 reconciliation for the exact native receipt.
`quiet_routing.reconcile_deliveries` reads validated receipt state before
finalizing notice or recovery deduplication; planning never acknowledges a
batch. Dashboard-only plans also remain pending; a future integration needs
an explicit dashboard resolution policy rather than claiming message delivery.

Before quiet-routing changes, the owner must complete human acceptance on the
commit reported for this issue. Acceptance remains pending until the owner
checks the 375px phone and 1440px desktop scenarios listed in the I13 result
report, including stale/unavailable sources, unknown status, date-basis labels,
keyboard navigation, and the source-to-current-status wording. Automated
browser checks do not satisfy human acceptance.

## Check it works

Create an isolated synthetic resume repo outside the checkout. `demo/` mirrors
the layout the scripts read:

```bash
DEMO_ROOT="$(mktemp -d)"
export JOBSEARCH_REPO="$DEMO_ROOT/resume"
export JOBSEARCH_QUEUE="$DEMO_ROOT/runtime/queue.yaml"
export JOBSEARCH_SKIPPED="$DEMO_ROOT/runtime/skipped.yaml"
export JOBSEARCH_DEADLINES="$DEMO_ROOT/runtime/deadlines.yaml"
export JOBSEARCH_OUTBOX="$DEMO_ROOT/runtime/outbox"
mkdir -p "$JOBSEARCH_REPO/data" "$DEMO_ROOT/runtime/outbox"
cp demo/repo/data/postings.json "$JOBSEARCH_REPO/data/postings.json"
cp demo/repo/data/profile.yaml "$JOBSEARCH_REPO/data/profile.yaml"
cp demo/repo/applications.yaml "$JOBSEARCH_REPO/applications.yaml"
```

Then run these. Each is independent and cheap:

```bash
cd scripts
python3 queue.py init
python3 test_queue.py
python3 test_queue_eligibility.py
python3 test_queue_recovery.py
python3 test_tailor.py
python3 test_cv_checks.py
python3 test_tailor_preflight.py
python3 test_stages.py
python3 test_dashboard.py
python3 test_dashboard_views.py
python3 test_dashboard_server.py
python3 test_config.py
python3 queue.py list
python3 stages.py list
python3 tailor.py --list --force
```

The four required queue, tailor, stages, and dashboard suites print `all
assertions passed`. `test_queue_eligibility.py` and `test_queue_recovery.py`
cover the durable claim, recovery, and tracker-sync boundary. The listing
commands read only the synthetic external repo or runtime paths. The queue
suites build local synthetic git remotes in a temporary directory, so they need
`git` but no network and no `gh`.

### Live repository access

Before running a live lane, set `JOBSEARCH_GH_REPO`, `JOBSEARCH_REPO_URL`, and
`JOBSEARCH_REPO` to a repository you control, then authenticate `gh`. Without
that setup, PR lookup cannot resolve the placeholder account:

```
GraphQL: Could not resolve to a Repository with the name 'your-user/your-resume-repo'.
```

That placeholder is for offline examples only. In live use, set a real private
repository. A temporary `gh` failure is reported by the relevant lane; do not
interpret missing PR data as proof that no PR exists.

`test_dashboard.py` uses synthetic-only inputs. Dashboard view and server
checks are `test_dashboard_views.py` and `test_dashboard_server.py`; they do not
read private profile, mailbox, tracker, or runtime files.

## What a stranger still has to supply

1. Their own resume repo, with a `data/postings.json` and `applications.yaml`.
2. `gh auth login`, plus write access to that repo.
3. Their optional board list in `scripts/companies.yaml`, or just InternSG.
4. Their own `data/profile.yaml` answers. Start from
   `demo/repo/data/profile.yaml` and replace every value.
5. Their own `rubric.yaml` scoring weights, if the defaults do not match what
   they care about. Eligibility facts come from `data/profile.yaml`.
6. A model, for Tracks 2 and 3.

None of these are optional, and the pipeline is honest about failing when they
are missing rather than guessing.
