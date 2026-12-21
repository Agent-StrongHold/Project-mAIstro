---
inventory-delta: {}
---
# RSI polling extraction (#2956)

Adds eight Node test cases in `packages/hive-conductor/frontend/tests/rsiPolling.test.ts`,
registered in `npm run test:unit`. Frontend Node tests are not counted by the pytest
suite inventory; no pytest collection count changes in this checkpoint.

The tests exercise the production scheduler extracted from `RSI.tsx`: outage and
recovery without clearing last data, distinct failure classification, real empty
responses, capped jitter/backoff reset, slow requests and coalesced refreshes,
timer replacement, hidden/offline pause/resume, thrown errors, abort and listener
cleanup, late-response suppression, and per-endpoint partial success.

This is inspection-client evidence only, not certification of RSI activation.
No scheduler, invocation accounting, promotion authority, or activation policy
is introduced or changed. ADR-100126-a9c4's explicit governance remains in force;
ADR-070126-6386 is Proposed and does not authorize activation. Integrated profile
proof and owner/supervisor reconciliation remain prerequisites, not waived by
these unit tests.
