# systemd user units for jobpipe

Templates for the scheduled GitHub-approval lanes: discovery, ranking and the
optional SQLite shadow-store check. Nothing in these files names a user, host
or home directory.

Each unit is a systemd template. The instance is the systemd-escaped path of
your `config.yaml`; `%f` expands back to the path with its leading `/` and is
passed as `JOBPIPE_CONFIG`. This lets one set of installed unit files serve any
config path without editing the templates.

## Install

Install `jobpipe` first (`pipx install .` puts it in `~/.local/bin`). Then copy
the templates, reload the user manager and enable the timers for your config:

```bash
mkdir -p "$HOME/.config/systemd/user"
cp deploy/systemd/jobpipe-*.service deploy/systemd/jobpipe-*.timer \
  "$HOME/.config/systemd/user/"
systemctl --user daemon-reload

CONFIG="$HOME/.config/jobpipe/config.yaml"
INSTANCE="$(systemd-escape --path "$CONFIG")"

systemctl --user enable --now "jobpipe-discover@$INSTANCE.timer"
systemctl --user enable --now "jobpipe-rank@$INSTANCE.timer"
# Optional: only if you use the SQLite shadow store.
systemctl --user enable --now "jobpipe-shadow-diff@$INSTANCE.timer"
```

Run a lane now to check it, then inspect its output:

```bash
systemctl --user start "jobpipe-discover@$INSTANCE.service"
journalctl --user -u "jobpipe-discover@$INSTANCE.service" -n 50 --no-pager
systemctl --user list-timers 'jobpipe-*@*.timer'
```

## Notes

- `discover` and `rank` expect `approval: github` and a working `gh auth login`
  in this user's environment. With `approval: local`, schedule
  `jobpipe discover -- --dry-run --json` and import the output yourself with
  `jobpipe seed`; see [docs/first-hour.md](../../docs/first-hour.md).
- `jobpipe-shadow-diff` compares SQLite with the flat files. Run
  `jobpipe import-legacy` once before enabling its timer. It exits nonzero on a
  mismatch; check `systemctl --user --failed` or the journal, or leave the timer
  disabled if you do not use shadow mode.
- Unit files run `/usr/bin/env jobpipe`, so `jobpipe` must be on the user
  manager's `PATH`. If it is not, add a drop-in with the absolute path, for
  example `systemctl --user edit "jobpipe-discover@$INSTANCE.service"` and set
  `ExecStart=` to the output of `command -v jobpipe` followed by `discover`.
- A user timer runs only while the user manager is alive. On a headless host,
  `loginctl enable-linger "$USER"` lets it run after logout.
- Change schedules by copying a timer to the same name in
  `~/.config/systemd/user/` and editing `OnCalendar=`, then run
  `systemctl --user daemon-reload`.
