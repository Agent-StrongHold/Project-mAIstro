---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

The Playwright voice-live plate suite adds one browser scenario, outside the
pytest inventory. It delays an admitted chat reply until after End and a new
consent, checks that the reply still reaches chat but not the new provider or
session ledger, and verifies that a fresh utterance still commits.

2026-12-13 verification round: the scenario intermittently failed on a
first-run (cold dev server) invocation — the re-latched session showed
"Listening · Live ON" but the fresh utterance never committed, timing out the
fixed 5 s `turn_committed` poll. Mechanism: the mock provider WebSocket route
assigned `providerSocket` on connect and nulled it on close, so a late close
event from the ended session's socket could null the *next* session's socket
after it was assigned, making the spec's optional-chained `speak` a silent
no-op. Harness-only fix: the close handler now nulls `providerSocket` only
when it still points at the closing socket (`voice-live-control.spec.ts`).
Reproduced 2 of 3 pre-fix cold full-suite runs; 5 of 5 post-fix runs pass
cold and warm. No pytest delta; no product-code change.
