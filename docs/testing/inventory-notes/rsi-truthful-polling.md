---
inventory-delta:
  packages/maistro-rsi/tests: +15
---
# RSI polling extraction (#2956)

Adds eight Node test cases in `packages/hive-conductor/frontend/tests/rsiPolling.test.ts`,
registered in `npm run test:unit`. Frontend Node tests are not counted by the pytest
suite inventory. Also records the fifteen unparametrized async test methods
added to `test_campaign.py` by the salvaged predecessor commit `ad45e7439a`,
which omitted its inventory note. Scoped inventory collected 1982 against an
expected 1967; those fifteen methods account for the entire delta. They cover
cumulative call/spend/token/time/objective ceilings, invalid resume ledgers,
snapshot round trips and CLI restart/refusal behavior.

The tests exercise the production scheduler extracted from `RSI.tsx`: outage and
recovery without clearing last data, distinct failure classification, real empty
responses, capped jitter/backoff reset, slow requests and coalesced refreshes,
timer replacement, hidden/offline pause/resume, thrown errors, abort and listener
cleanup, late-response suppression, and per-endpoint partial success.

This is inspection-client evidence only, not certification of RSI activation.
Validation: all 68 frontend unit tests pass; frontend build and lint pass.
The full RSI package suite passes (1978 passed, 4 skipped), including 119 targeted
campaign/intervention/gateway tests. Scoped suite inventory matches 1982 nodes.
Root Ruff lint and format checks, frontend typed-client and API-route gates pass.
A disposable copy with the in-flight guard disabled fails the slow-reply test
(`4 !== 1`), demonstrating that the no-overlap assertion detects weakened control.
No real-browser/full-stack or integrated supported-profile proof was executed.

No scheduler, invocation accounting, promotion authority, or activation policy
is introduced or changed. ADR-100126-a9c4's explicit governance remains in force;
ADR-070126-6386 is Proposed and does not authorize activation. Integrated profile
proof and owner/supervisor reconciliation remain prerequisites, not waived by
these unit tests.
