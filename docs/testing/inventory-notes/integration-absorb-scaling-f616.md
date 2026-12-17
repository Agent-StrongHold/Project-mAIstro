---
inventory-delta:
  formal/: +2
  packages/hive-conductor/backend/tests: +53
  packages/maistro-core/tests: +39
  packages/maistro-server/tests: +20
  tests/: +6
---
# integration-absorb-scaling-f616

Absorbing the multi-pod Workspaces scaling branch (PR #2921) adds its tests
and removes none:

- `packages/hive-conductor/backend/tests` +53: the new durable conductor
  state, server-sent-events stream, multi-pod concurrency and request-path
  performance suites, plus new cases in the Entra auth-mode and registration
  policy suites.
- `packages/maistro-core/tests` +39: 38 from the scaling branch (per-session
  working sets, batched session appends and purges, rate-limiter backends,
  context assembly, deferred post-turn work, persistence round trips) and one
  added by the merge itself, a two-pass batched session purge test.
- `packages/maistro-server/tests` +20: gzip middleware, shared rate-limit
  backend and payload/security-header cases on the pure-ASGI middlewares.
- `tests/` +6: the concurrent-users benchmark harness.
- `formal/` +2: the session working-set consolidation state machine.
