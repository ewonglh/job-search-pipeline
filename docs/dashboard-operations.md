# Private dashboard rollout and acceptance

This is an owner-run deployment gate for issue 35. No deployment or live-data
check was performed as part of the code change.

## Deploy and rollback

- Keep the checkout, projection database, logs, and backups on the owner's
  private host. Keep the cache outside the checkout and readable only by the
  owner account (JOBSEARCH_PROJECTION_DB; [private cache default](../scripts/projection.py#L841)).
- Run the existing explicit offline suites and focused dashboard view/server
  suites before rollout ([contributing checks](../CONTRIBUTING.md#L5)).
- Start the reader from scripts with this command:
    python3 dashboard_server.py --db "$JOBSEARCH_PROJECTION_DB"
  It binds only
  to loopback and serves cached reads ([server bind guard](../scripts/dashboard_server.py#L88),
  [snapshot reader](../scripts/dashboard_server.py#L192)).
- Keep the existing private access layer and its authentication in front of
  loopback. Do not expose the listener publicly ([routes](../scripts/dashboard_server.py#L17),
  [response headers](../scripts/dashboard_server.py#L33)).
- For rollback, stop the dashboard process, restore the last known-good
  application revision using the owner's private deployment procedure, and
  restart against the preserved private cache. No projection schema or source
  collection behavior changes in this issue ([cached reader](../scripts/projection.py#L1371)).

## Owner acceptance gate

- On desktop (1280 × 800), open Home, Needs You, Applications, Companies,
  Setup & Health and Advanced -> Diagnostics and confirm filters, application
  detail evidence, and source provenance render without raw arguments or unsafe
  links.
- On phone (390 × 844), navigate all six pages; confirm no horizontal page
  overflow, readable status text, and usable detail/back links
  ([responsive shell](../scripts/dashboard.py#L695),
  [navigation](../scripts/dashboard.py#L2008)).
- Use an unavailable/stale/partial source snapshot.
  Confirm empty states and plain-language impact, with error codes and
  timestamps inside expandable provenance under Advanced -> Sources
  ([source health](../scripts/dashboard.py#L1072)).
- Under Advanced -> Tailoring quality, confirm model and owner review counts
  remain separate, recorded rework codes are visible, potential mistailor cues
  say “heuristic,” and missing owner evidence remains unknown
  ([review view](../scripts/dashboard.py#L1451)).
- Confirm old URLs `/jobs/analytics/`, `/jobs/tailoring/` and
  `/jobs/system-health/` deep-link into Advanced without a 404, and that no
  Runs or Pause controls appear.
- Recheck Applications search submits as a self-targeted GET and that all pages
  remain read-only ([search form](../scripts/dashboard.py#L1207),
  [GET handler](../scripts/dashboard_server.py#L199)).

- Limit rollout to the dashboard reader and preserved cache. Follow the
  [owner acceptance checks](#owner-acceptance-gate) before accepting the UI.

## Opt-in actions (Phase 2b)

The dashboard stays GET-only by default. POST actions exist only when the
server is started with `--enable-actions` (or `jobpipe serve --enable-actions`):

- `POST /jobs/api/v1/applications/{pr}/drop` (`note`)
- `POST /jobs/api/v1/applications/{pr}/retry` (`note`)
- `POST /jobs/api/v1/applications/{pr}/reconcile` (`outcome`, `note`)
- `POST /jobs/api/v1/companies/hold` (`company`, optional `until`, `reason`)
- `POST /jobs/api/v1/companies/unhold` (`company`)
- `POST /jobs/api/v1/pipeline/run` (`lane` allowlisted; optional `apply` only
  for `automerge` when `auto_merge: true`)
- `GET /jobs/api/v1/csrf` issues the `jobpipe_csrf` cookie and token;
  `GET /jobs/api/v1/meta` reports `actions_enabled` and capabilities and
  includes the token.

Every mutation requires a JSON body (64 KiB cap), an `Idempotency-Key` header,
a same-origin `Origin` / `Sec-Fetch-Site`, and an `X-CSRF-Token` header matching
the `jobpipe_csrf` cookie. Host and Origin are checked against an allowlist that
always includes loopback hosts (`127.0.0.1`, `localhost`, `[::1]`); extend it
with `dashboard.allowed_hosts` and `dashboard.allowed_origins` in `config.yaml`
when the dashboard sits behind a proxy. The CSRF cookie gets `Secure` when
TLS or `X-Forwarded-Proto: https` is present. Rate limits are tracked per client
IP after origin and CSRF validation. Handlers call `jobpipe` / `jobpipe.control`
only, serialize requests per target (409 `busy`), and replay duplicate
`Idempotency-Key` values within the server run only when the canonical request
body hash matches; reusing a key with a different body returns 409
`idempotency_conflict`, and validation errors are never cached. Every completed
attempt is appended to `<data_dir>/actions.jsonl` with actor
(`Tailscale-User-Login` or `local`), UTC timestamp, action, target, idempotency
key, result and error code. Secrets, tokens and cookies are never logged.
`GET /jobs/api/v1/activity` includes the recent audit entries newest first with
a bounded `limit` query.

There are no Pause or Resume endpoints and no Pause capability. When enabling
actions in a service unit, narrow writable paths to the job-search state
directory and resume repository instead of widening the default read-only unit.
