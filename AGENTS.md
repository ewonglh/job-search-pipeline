# Agent instructions

Rules for coding agents working in this repository. Human contributors follow
`CONTRIBUTING.md` and `SANITIZATION.md`; these rules add to them.

## Never publish private data

This repository is public. Anything in a tracked file, commit message, branch
name, pull request, issue or comment is published.

- Never include host names, usernames, absolute home paths
  (`/home/<user>/`, `/Users/<user>/`, `C:\Users\<user>\`), email addresses,
  IP addresses, tokens, keys or personal data.
- Refer to machines by role, for example "the runner host".
- Cite third-party source by package and version, then a package-relative
  path, for example `openclaw@2026.10.1: dist/gateway-cli-*.mjs:380-388`.
  Never cite an install location.
- Use obviously fake values in fixtures and examples, for example
  `/home/example-user/` and `someone@example.com`.
- Keep private names out of `.leak-allowlist`. Put them in the untracked
  `.leak-denylist` or the `JOBSEARCH_LEAK_DENYLIST` environment variable.
- Before every push, run `python3 scripts/check_public_leaks.py` and read
  `git diff origin/main` yourself. The check cannot know every private name.
- If you find private data already published, stop and tell the owner. Do not
  rewrite history or force-push without their decision.
