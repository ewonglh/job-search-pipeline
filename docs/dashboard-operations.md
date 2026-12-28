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

- On desktop (1280 × 800), open Applications and System health and confirm
  filters, application detail evidence, and source provenance render without
  raw arguments or unsafe links.
- On phone (390 × 844), navigate Home, Applications, Tailoring, and System
  health; confirm no horizontal page overflow, readable status text, and usable
  detail/back links ([responsive shell](../scripts/dashboard.py#L695),
  [navigation](../scripts/dashboard_shell.py#L5)).
- Use an unavailable/stale/partial source snapshot.
  Confirm empty states, plain-language impact and next step, with error codes
  and timestamps inside expandable provenance ([source health](../scripts/dashboard.py#L1072)).
- On Tailoring, confirm model and owner review counts remain separate, recorded
  rework codes are visible, potential mistailor cues say “heuristic,” and
  missing owner evidence remains unknown ([review view](../scripts/dashboard.py#L1451)).
- Recheck Applications search submits as a self-targeted GET and that all pages
  remain read-only ([search form](../scripts/dashboard.py#L1207),
  [GET handler](../scripts/dashboard_server.py#L199)).

- Limit rollout to the dashboard reader and preserved cache. Follow the
  [owner acceptance checks](#owner-acceptance-gate) before accepting the UI.
