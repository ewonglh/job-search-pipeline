# Your first hour with jobpipe

Get from a fresh clone to a working approval-gated pipeline on made-up data,
then point it at your own resume and postings. Both approval tracks are covered:
Track A needs no GitHub, Track B uses a private repository and pull-request
merges.

## What you need

- Python 3.9 or newer and `git`.
- Five minutes for the offline demo.
- Track A only: a text editor and your resume source file.
- Track B only: `gh` installed and signed in with `gh auth login`, plus a
  private GitHub repository for your resume data.
- Optional: an agent command for tailoring and form filling. Both tracks work
  with `agent: manual`.

Install `jobpipe` from the repository root:

```bash
pipx install .
# or, without pipx:
# python3 -m venv .venv && . .venv/bin/activate && pip install .
```

`jobpipe init` creates `~/.config/jobpipe/config.yaml` and the state directory
`~/.local/state/job-search-pipeline` by default. Override if you prefer with
`--config PATH` or `--data-dir PATH`.

## Run the demo first

```bash
jobpipe demo
```

The demo creates a temporary folder with a fictional config, resume and profile,
then runs `init`, `doctor`, `seed`, `approve`, `claim`, `submit`,
`export-tracker` and `status`. It needs no network, account or agent, and
prints `demo finished; nothing was sent.` Add `--dir PATH` to keep the files.

## Track A: local approval, no GitHub

Use this when you want to approve each application yourself without a GitHub
account or resume repository.

### 1. Create the config and state

```bash
jobpipe init --approval local --market generic
```

Already ran `jobpipe init` from the README quickstart? That created the default
GitHub-approval config at `~/.config/jobpipe/config.yaml`. `init` never
overwrites an existing file and will not switch its approval mode, so either
edit that file for Track B or remove it before running the local command above.

Edit `~/.config/jobpipe/config.yaml` if you want different `repo_dir` or
`data_dir` paths. `market: generic` starts with no built-in job boards and a
neutral rubric. Use `sg-internships` or your own pack file from `markets/` if
that fits your search.

### 2. Add your resume and profile

Put two files under `repo_dir`:

- `master/resume.tex`
- `data/profile.yaml`

To try the starter kit immediately, copy the synthetic fixtures and replace
them later:

```bash
mkdir -p "$HOME/.local/share/job-search-pipeline/resume"
cp -r examples/demo/resume/. "$HOME/.local/share/job-search-pipeline/resume/"
```

The profile format is shown in `examples/demo/resume/data/profile.yaml` and
`demo/repo/data/profile.yaml`. Keep identity documents, national ID numbers,
birth dates and home addresses out of the profile and out of Git.

### 3. Check the setup

```bash
jobpipe doctor
```

Every line should say `pass` and the last line should say `ready: 0 failed`.
Fix the `FAIL` lines and run it again; the troubleshooting table below explains
the common ones.

### 4. Import postings

`postings.json` is a JSON list. `company` and `role` are required; `link`,
`location`, `source`, `description`, `posted` and `added` are optional.

```bash
jobpipe seed examples/demo/postings.json
```

`seed` adds each posting to the SQLite store and creates a packet directory
under `<data_dir>/packets/`. Only files other than `posting.json` in that
packet are treated as what will be sent.

### 5. Tailor, approve, claim, submit

The local flow is explicit. `jobpipe approve` is the only outbound gate, and
`jobpipe claim` rechecks the packet hashes before you send anything.

```bash
jobpipe agent tailor 1          # prints the checklist; edit the packet yourself
jobpipe approve 1 --use-master --note "master resume is enough for this posting"
jobpipe claim --owner you
# Open the posting link and submit the files in the packet directory yourself.
jobpipe submit 1 --evidence "confirmation number or text you saw"
jobpipe export-tracker          # writes <data_dir>/applications.yaml
jobpipe status
```

- `jobpipe approve 1 --use-master` copies `master/resume.tex` into the packet.
  Without `--use-master`, put the tailored files in the packet directory first.
- `jobpipe agent review 1` records advice; it never approves for you.
- If you change the packet, master resume or profile after approval, `claim`
  blocks the item until you approve it again.
- If you claimed an item and did not send it, return it with
  `jobpipe release 1 --reason "not sent yet"`.
- `jobpipe agent submit 1` can run the submit step through `agent.cmd` instead
  of you filling the form.

### 6. Schedule the safe lanes (optional)

Local approval does not push to GitHub, so discovery is a preview step:

```bash
jobpipe discover -- --dry-run --json > new-postings.json
jobpipe seed new-postings.json
```

`jobpipe rank -- --top 10` works on the configured data. Use
`deploy/cron.example` or `deploy/systemd/` (adjusting the discovery command for
`--dry-run`) if you want these on a timer.

## Track B: GitHub pull-request approval

Use this when you want a private GitHub repository as the resume store and a
merged pull request as the approval for every outbound application.

### 1. Create a private resume repository

Create a private repository with at least:

```text
data/profile.yaml
data/postings.json      # a JSON list, [] is a fine start
applications.yaml       # tracker rows, or a comment-only file
master/resume.tex
```

Copy the synthetic `demo/repo/` data as a starting point if useful, then replace
every value with your own. Never put real resume data in a public repository.

### 2. Create the config and clone

```bash
jobpipe init
# Edit ~/.config/jobpipe/config.yaml and set github.repo: your-user/your-repo
gh auth login
gh repo clone your-user/your-repo "$HOME/.local/share/job-search-pipeline/resume"
jobpipe doctor
```

`jobpipe init` creates the default GitHub-approval config. If you chose another
`repo_dir`, clone to that path instead and update the config. `jobpipe doctor`
exits 1 until `github.repo`, the clone, `master/resume.tex`, the profile,
postings, tracker, queue and gates all pass.

### 3. Discover, rank and tailor

```bash
jobpipe discover -- --dry-run       # preview without writing or pushing
jobpipe discover                    # fetch boards and commit new postings
jobpipe rank -- --top 10            # score and shortlist
jobpipe tailor -- --list            # read-only list of candidate postings
jobpipe tailor                       # fetch JDs and emit work items for tailoring
jobpipe review -- --help            # show tailor_preflight.py arguments
jobpipe automerge                   # report PRs that review evidence marks ready
jobpipe automerge -- --apply        # merge them (only with auto_merge: true)
```

Tailoring, review and form filling use the schemas in `skills/` when an agent
does them. The agent opens a pull request against your private resume
repository and never merges it.

### 4. Approve by merging, then enqueue

1. Read the pull request diff.
2. Merge it yourself in GitHub. This merge is the approval.
3. Turn merged pull requests into queue items:

```bash
jobpipe enqueue
jobpipe drain -- list
```

The drain lane uses `queue.py`; see [SETUP.md](../SETUP.md#queue-claim-and-recovery)
for claim, attempt and tracker-sync commands. It never submits by itself.

### 5. Optional shadow store and scheduling

After the flat-file queue has data, you can copy it into SQLite and compare.
Set `shadow_db: ~/.local/state/job-search-pipeline/jobpipe.sqlite3` in
`config.yaml` (or export `JOBPIPE_SHADOW_DB`) to mirror later lane writes into
that same file.

```bash
jobpipe import-legacy --dry-run
jobpipe import-legacy
jobpipe shadow-diff
```

Install the systemd templates from `deploy/systemd/README.md` or copy the
schedule in `deploy/cron.example` to run `discover`, `rank` and
`shadow-diff` on a timer. `jobpipe serve` starts the local dashboard server.

## Troubleshooting `jobpipe doctor`

`doctor` prints one line per check, then `ready` or `not ready`. It exits 0 only
when there are no `FAIL` lines; `warn` lines do not fail the exit code.

| Check line | What it means and how to fix it |
| --- | --- |
| `FAIL python` | Python older than 3.9. Install Python 3.9 or newer and rerun. |
| `FAIL config` | Config is missing, malformed or has an unknown key. Run `jobpipe init`, or fix the file and line in the message. |
| `FAIL data_dir` | State directory is missing or not writable. Run `jobpipe init`, or fix permissions. Keep it outside the resume repo. |
| `FAIL git` / `FAIL gh` | `git` or `gh` is not on `PATH`. Install it, then `gh auth login` for Track B. |
| `FAIL gh auth` | Run `gh auth login` as the same user that runs the collector or service. |
| `FAIL github.repo` | Still the placeholder `your-user/your-resume-repo`. Set `github.repo: owner/repo` in `config.yaml`. |
| `FAIL resume` | Local-approval mode could not find `<repo_dir>/master/resume.tex`. Put your resume there, or fix `repo_dir` and `resume_master` in `config.yaml`. |
| `FAIL resume repo` | A required resume-repo file is missing or unparsable: `master/resume.tex`, `data/profile.yaml`, `data/postings.json`, or the tracker. Match the exact path shown and check the parser message. In local approval mode postings and tracker are optional. |
| `FAIL queue` | Queue file is missing or malformed. Run `jobpipe init` (it never overwrites existing files) or repair the syntax. |
| `FAIL gates` / `FAIL companies` | Missing or malformed employer gates or company list. Run `jobpipe init` to create defaults, or fix the file at the path shown. |
| `FAIL snapshots` | The snapshot root is inside the resume repo or not private. Keep `data_dir` outside the resume clone. |
| `FAIL approval` | Local-approval SQLite file is missing. Run `jobpipe init` with `approval: local` in the config. |
| `FAIL agent` | `agent.cmd` program is not on `PATH`. Install it, set `agent: manual`, or point `agent.cmd` at an executable. |
| `FAIL notify` | `webhook` or `telegram` settings are incomplete. Set the URL or `chat_id`, and put `JOBPIPE_WEBHOOK_URL` or `JOBPIPE_TELEGRAM_TOKEN` in the environment. |
| `warn environment` | Your shell exports a `JOBSEARCH_*` variable that `config.yaml` also sets. Unset the old export if it was stale; `config.yaml` wins. |
| `warn market` | The profile's work-authorisation country is not in the selected market pack. Confirm the pack, choose `generic`, or fix the profile. |
| `warn browser` | `cdp_url` does not answer. Only browser form filling needs it; leave `cdp_url` unset if you do not use it. |
| `warn resume repo` | The resume folder is not a git clone. Track B enqueue and drain need a git clone. |

Run `jobpipe doctor --config PATH` to check a config other than the default.
`JOBPIPE_CONFIG` selects one for every command when you prefer an environment
variable over `--config`.

## Next steps

- [SETUP.md](../SETUP.md): full configuration, lanes and manual environment.
- [`examples/config.yaml`](../examples/config.yaml): every config key.
- [`examples/config.local-demo.yaml`](../examples/config.local-demo.yaml):
  minimal local starter kit with synthetic fixtures.
- [`deploy/`](../deploy/): systemd user templates and a cron example.
