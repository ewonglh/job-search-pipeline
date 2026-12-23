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

jobpipe --help > /dev/null
jobpipe init --config "$tmp/config.yaml" --data-dir "$tmp/state"
if jobpipe doctor --config "$tmp/config.yaml" > "$tmp/before.txt"; then
  echo "doctor passed before setup was finished" >&2
  exit 1
fi
sed -i.orig -e 's|your-user/your-resume-repo$|example-user/resume|' \
  -e "s|^repo_dir:.*|repo_dir: $tmp/resume|" "$tmp/config.yaml"
jobpipe doctor --config "$tmp/config.yaml"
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
jobpipe demo > "$tmp/demo.txt"
grep -q "demo finished" "$tmp/demo.txt"
echo "wheel smoke test passed"
