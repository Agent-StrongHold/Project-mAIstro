---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
  packages/hive-conductor/backend/tests: +0
---

# #2315 — round 8: hosted `test` + coverage-gate repair (hive-conductor fake queue)

Repair round at `b2ba2280d6de` (base `f4579ae07bbf`) fixing the hosted CI
failure both `test` (job 141743189910) and `Coverage gate (publish-set floor
+ diff coverage)` (job 141753518845) died on:

```
E   TypeError: test_demo_backend_failure_unwinds_recovery_cadences.<locals>._Queue.__init__()
    got an unexpected keyword argument 'acceptance_policy'
```

## Root cause

Commit `c27f730b6` ("task acceptance policy judges the canonical execution
target") made `EngineService.task_acceptance_policy` a property and forwarded
`acceptance_policy=self.task_acceptance_policy` through `LocalTaskBackend` to
its queue. The fake `TaskQueue` stubs in
`packages/hive-conductor/backend/tests/test_engine_service.py` were updated
for the new kwarg, but the fake in
`test_engine_startup_atomicity.py::test_demo_backend_failure_unwinds_recovery_cadences`
was missed — the demo backend's queue construction raises `TypeError`, the
boot fails there, and every CI lane that runs
`packages/hive-conductor/backend/tests` (ci.yml `test`, quality.yml's
coverage-gate hive-conductor producer) goes red. The coverage gate never
reaches `coverage xml`, so the diff-coverage leg reports nothing either. No
round before this one executed the full backend suite, which is why eight
rounds of locally-green targeted batteries missed it.

## The fix (test-only, one file)

The fake `_Queue` now accepts and records `acceptance_policy` (matching the
`test_engine_service.py` stubs the same commit already updated), and the test
adds one assertion after the unwind: the demo backend forwarded a non-None
task-acceptance policy to its queue even on a stub-port boot (`#2315`'s
"one admission gate for every backend shape" contract, now pinned where the
failed backend is unwound to None). No production code changed.

## Executed evidence at the working tree

- `uv run pytest packages/hive-conductor/backend/tests -q --timeout=120` —
  **4753 passed, 121 skipped** (4874 collected; was 1 failed at `b2ba2280d6de`,
  reproduced locally before the fix).
- Regression bite check: with `acceptance_policy=...` removed from the
  `LocalTaskBackend(...)` call in `services/engine.py` (temporary, reverted
  byte-identical), the updated test FAILS on the new assertion — the
  assertion names the wiring it pins, not the fixture.
- `uv run ruff check` / `ruff format --check` on the changed file — clean.
- `python3 scripts/check-suite-inventory.py` — rc=0, 21 suites match the
  recorded inventory (node-ID set unchanged: 23 collected in the file before
  and after).
- `python3 scripts/check-test-duplicates.py` — rc=0.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — rc=0 (1210 reviewed
  identities → 1205 findings); no ledger amendment this round.
- `uv run python scripts/check-reachability.py` — rc=0 (1544 modules, 75
  unreachable).

## Residual (unchanged, recorded)

The `RuntimeError: Event loop is closed` lines annotated in the hosted logs
are pre-existing teardown noise from suites whose steps PASSED (documented at
`packages/maistro-server/tests/api/test_tasks_idempotency.py:237` and
`packages/maistro-core/tests/events/test_durable_store_conformance.py:151`);
they do not set any step's exit code and are not introduced by this branch.
