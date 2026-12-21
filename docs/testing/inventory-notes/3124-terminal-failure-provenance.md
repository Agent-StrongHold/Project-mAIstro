---
inventory-delta:
  packages/maistro-core/tests: +4
---
# Retain terminal failure provenance (#3124)

Four SQLite cases in `test_terminal_failure_provenance.py` cross cancellation /
step-budget failure with current / legacy continuation JSON. Cancellation is
injected at node resolution, before physical dispatch: an in-flight Attempt's
reconciler can already settle its Run before the outer checkpoint. Each executes
`run_durable_graph` uninterrupted, then injects a crash after the production
continuation write and before the lifecycle mirror, closes the database, and
reopens twice. Assertions compare Run cause category, actor where recorded,
outcome and canonical event cardinality (one dedicated recovery disposition,
not a duplicate execution event). Unknown producer codes and exception detail
cannot enter the closed provenance vocabulary. Existing cross-store cases now
explicitly distinguish legacy missing evidence from retained Run-level causes.

Authority remains the canonical RunStore lifecycle and canonical event sink
(ADR-082826-d9f5, ADR-082826-08f0, ADR-081226-7248); the continuation holds only
approved cause evidence beside its existing version. No new scheduler or actor
inference. This slice does not recover exception detail or invent a distinct
cancellation actor where none was recorded.

Focused validation (implementation revision
`6a055e296cffe2e6b828f4263084b28b5e51dd35`, starting revision
`0857318467063b6aff2433620cc0b0e6d7afc84a`):
- `uv run pytest packages/maistro-core/tests/graph/durable_runs/test_terminal_failure_provenance.py -x -q`: 4 passed, no skips.
- `uv run pytest packages/maistro-core/tests/graph/durable_runs/test_cross_store_crash_reconciliation.py -x -q -k 'not postgres'`: 64 passed, 31 PostgreSQL cases deselected.
- `uv run ruff check .` and `uv run ruff format --check .`: passed.
- `uv run pytest packages/maistro-core/tests/graph/durable_runs -x -q -k 'not postgres'`: 974 passed, 76 PostgreSQL cases deselected, 4 existing xfails.
- `uv run python scripts/check-execution-lifecycles.py`: 19 classified lifecycles, passed.
- `uv run python scripts/check-durable-table-inventory.py`: 143 tables, passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`: collected identities match inventory.
- Regression falsification: a runtime-only wrapper discarding `terminal_cause`
  before `_reconcile_terminal_graph` makes `current-failure` fail at the cause
  assertion (`StepBudgetExhausted` versus incomplete legacy evidence). No
  repository files were mutated for this negative control.

Complexity repair round (develop-sync base `27748efc0258de5cd3cdba69dbfd62c855762781`,
sync head `76d6eb65ec4c502dbf38fc3ff652109a67375c32`, repaired in this commit): the
first implementation pushed
`CanonicalDurableRunStore._reconcile_terminal_graph` to radon C (11), one finding
above the 122-row trusted baseline, and left an unused `type: ignore[arg-type]` on
`continuation.py`. The cause mapping moved into the module-level
`_terminal_settlement_payload` helper (B (9) caller, A (3) helper) and the ignore
was removed; behavior is unchanged. Exercised entrypoint: `run_durable_graph` over
`CanonicalDurableRunStore` with the production `mirror_lifecycle` crash injection.
Validation at the repaired revision:
- `uv run pytest packages/maistro-core/tests/graph/durable_runs/test_cross_store_crash_reconciliation.py packages/maistro-core/tests/graph/durable_runs/test_terminal_failure_provenance.py -q`: 68 passed, 31 skipped (PostgreSQL legs of the cross-store file).
- `uv run pytest packages/maistro-core/tests/graph/durable_runs -q`: 974 passed, 76 skipped, 4 existing xfails.
- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-radon-baseline.py`: 122 reviewed blocks -> 122, 0 new / regressed / improved / stale.
- `uv run xenon --max-absolute B --max-modules B --max-average A -i third_party packages/maistro-{bootstrap,canvas,core,design,ext-sdk,evolve,registry,rsi,server,turing}/src`: 122 block violations == baseline 122, no module or average violations.
- `uv run mypy --strict packages/maistro-core/src` (with the `bootstrap` extra synced, matching CI's `--all-extras`): no issues in 988 files.
- CI's `lint-and-type-check` mypy invocation (ten `packages/*/src` paths): no issues in 1279 files.
- `uv run ruff check .` and `uv run ruff format --check .` (5090 files): passed.
- PostgreSQL restart legs, run exactly as the `coverage (PostgreSQL)` producer selects them (`uv run alembic upgrade head`, then `uv run pytest packages/maistro-core/tests/graph -q` with `MAISTRO_TEST_PG_DSN`/`MAISTRO_TEST_DATABASE_URL` on pgvector/pg17 and `MAISTRO_REQUIRE_PG_LEGS=1`): 2932 passed, 1 skipped, 4 xfailed — the cross-store PostgreSQL legs pass against a real server instead of relying on the exclusion below.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1256 reviewed identities -> 1256 findings, ledger exact.
- `uv run python scripts/check-execution-lifecycles.py`: 19 classified lifecycles; `uv run python scripts/check-durable-table-inventory.py`: 143 tables.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`: 22548 collected identities match inventory.

Exclusions: the four SQLite acceptance cases themselves do not establish
PostgreSQL restart behavior (the cross-store PostgreSQL legs are separate
selectable cases; the ones this slice touches were run against pgvector/pg17 and
passed — see the repair round above), process termination by OS signal, or
cancellation while a physical Attempt is already settling. These are not
substituted with skipped cases in the four acceptance tests. Recovery
intentionally adds one canonical `run.recovery_disposition` event relative to the
uninterrupted control; the second restart adds zero events and changes no record.
