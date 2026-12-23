#!/bin/bash
# Build the wheel, install it in a clean venv and use it away from the checkout.
# Needs network access to fetch the build backend. gh is stubbed.
# Usage: tests/wheel_smoke.sh   (PYTHON=python3.9 to choose an interpreter)
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

# Build from a copy so the checkout stays clean.
mkdir "$tmp/src"
cp -r "$root"/{pyproject.toml,setup.py,README.md,LICENSE,THIRD_PARTY_NOTICES.md,jobpipe,scripts,examples,markets} "$tmp/src/"
"${PYTHON:-python3}" -m venv "$tmp/venv"
"$tmp/venv/bin/pip" install --quiet --disable-pip-version-check "$tmp/src"
cp -r "$root/demo/repo" "$tmp/resume"
rm -rf "$tmp/src"
mkdir -p "$tmp/resume/master" "$tmp/bin" "$tmp/home"
echo '\documentclass{article}' > "$tmp/resume/master/resume.tex"
printf '#!/bin/sh\nexit 0\n' > "$tmp/bin/gh"
chmod +x "$tmp/bin/gh"

cd "$tmp"
export HOME="$tmp/home" PATH="$tmp/venv/bin:$tmp/bin:$PATH"
unset PYTHONPATH JOBPIPE_CONFIG
for name in $(compgen -e | grep '^JOBSEARCH_' || true); do unset "$name"; done

# New-user path from the README: the wheel runs offline with no config yet.
jobpipe --help > /dev/null
jobpipe demo > "$tmp/demo.txt"
grep -q "demo finished" "$tmp/demo.txt"

# GitHub-approval setup from the README: init, then doctor reports what is left.
jobpipe init --config "$tmp/config.yaml" --data-dir "$tmp/state"
if jobpipe doctor --config "$tmp/config.yaml" > "$tmp/before.txt"; then
  echo "doctor passed before setup was finished" >&2
  exit 1
fi
grep -q "still the placeholder" "$tmp/before.txt"
sed -i.orig -e 's|your-user/your-resume-repo$|example-user/resume|' \
  -e "s|^repo_dir:.*|repo_dir: $tmp/resume|" "$tmp/config.yaml"
jobpipe doctor --config "$tmp/config.yaml" > "$tmp/after.txt"
grep -q "ready: 0 failed" "$tmp/after.txt"
cat "$tmp/after.txt"
jobpipe status --config "$tmp/config.yaml"
jobpipe tailor --config "$tmp/config.yaml" -- --list --json --force > "$tmp/tailor.json"
jobpipe drain --config "$tmp/config.yaml" -- list
jobpipe import-legacy --config "$tmp/config.yaml" --dry-run > /dev/null
test ! -e "$tmp/state/jobpipe.sqlite3"
jobpipe import-legacy --config "$tmp/config.yaml"
jobpipe shadow-diff --config "$tmp/config.yaml"
jobpipe requeue-due --config "$tmp/config.yaml" --dry-run > /dev/null
for lane in discover rank tailor review automerge enqueue drain serve; do
  jobpipe "$lane" --config "$tmp/config.yaml" -- --help > /dev/null
done
if compgen -G "$tmp/venv/lib/python*/site-packages/jobpipe/_scripts/test_*" > /dev/null; then
  echo "test modules were packaged" >&2
  exit 1
fi
test -f "$tmp"/venv/lib/python*/site-packages/jobpipe/_scripts/dashboard_web/index.html

# Local-approval starter kit: examples/config.local-demo.yaml + examples/demo.
mkdir -p "$tmp/starter" "$tmp/starter-home"
cp -r "$root/examples/demo" "$tmp/starter/demo"
cp "$root/examples/config.local-demo.yaml" "$tmp/starter/config.yaml"
export HOME="$tmp/starter-home"
jobpipe init --config "$tmp/starter/config.yaml" > "$tmp/starter-init.txt"
jobpipe doctor --config "$tmp/starter/config.yaml" > "$tmp/starter-doctor.txt"
grep -q "ready: 0 failed" "$tmp/starter-doctor.txt"
cat "$tmp/starter-doctor.txt"
jobpipe seed --config "$tmp/starter/config.yaml" "$tmp/starter/demo/postings.json" \
  > "$tmp/starter-seed.txt"
grep -q "added 2" "$tmp/starter-seed.txt"
jobpipe approve --config "$tmp/starter/config.yaml" 1 --use-master --note smoke \
  > /dev/null
jobpipe claim --config "$tmp/starter/config.yaml" --owner smoke > /dev/null
jobpipe submit --config "$tmp/starter/config.yaml" 1 --evidence "smoke confirmation 0001" \
  > /dev/null
jobpipe export-tracker --config "$tmp/starter/config.yaml" --output - > "$tmp/tracker.yaml"
grep -q "Example Robotics" "$tmp/tracker.yaml"
jobpipe status --config "$tmp/starter/config.yaml" > "$tmp/starter-status.txt"
grep -q "submitted=1" "$tmp/starter-status.txt"

echo "wheel smoke test passed"
