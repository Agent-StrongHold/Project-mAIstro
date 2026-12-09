---
inventory-delta:
  packages/maistro-core/tests: +2
---
# m7-certification-readiness

Issue #2726 ([M7][B8] "Certify adoption funnel and paid-retention referral
economics"), round 7, at branch head `0584b9fce8` (develop base
`b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`).

## What moved

`packages/maistro-core/tests/fitness/test_m7_certification_readiness.py`
is new; it adds exactly two tests and removes none. The suite went from
19947 to 19949 collected node IDs; the delta is `+2` with no compensating
change.

- `test_m7_certification_surface_exists` -- the gate. Scans every `.py`
  file under `packages/*/src` and `packages/hive-conductor/backend` for
  terms that indicate the B1-B7 production surface has landed (referral
  attribution, full-month qualification, settlement, tenant opt-out
  policy, trial entitlements), plus migrations and D1-D4 decision
  records in `docs/adr/`. Marked `@pytest.mark.xfail(strict=True)` so it
  fails as XFAIL while dependencies are unmerged and will raise XPASS
  once they land (signaling that the marker should be removed and the
  full certification test plan executed).
- `test_certification_readiness_detector_is_not_vacuous` -- the gate's
  self-proof. Verifies the scanner finds known-merged terms
  (`coin_ledger`, `registration_policy`) and confirms the scanner is not
  broken. This test PASSES today; it does not depend on unmerged code.

## Why this is the round-7 B8 slice

Rounds 1-5 re-verified BLOCKED by hand with greps. Round 6 made AC5's
structural clause (no graph-runtime commercial dependency) executable via
`test_graph_runtime_commercial_purity.py`. Round 7 makes the remaining
AC1-AC4 readiness *executable* too: instead of a prose "BLOCKED" record,
the gap is now a test that fails with a precise diagnostic listing
exactly which production surfaces are missing and which dependency PRs
must merge to unblock them. When the B1-B7 ladder lands and D1-D4 ADRs
are ratified, this test transitions from XFAIL to XPASS and the full
certification test plan becomes executable.

## Evidence

- `uv run pytest packages/maistro-core/tests/fitness -q` -- **50 passed,
  1 xfailed** (47 before round 6 + 2 from round 6 + 2 from round 7, with
  1 xfail from the readiness gate).
- `uv run ruff check .` and `uv run ruff format --check .` -- clean.
- `uv run python scripts/check-suite-inventory.py` -- 21 suites match
  with this note's `+2`.
