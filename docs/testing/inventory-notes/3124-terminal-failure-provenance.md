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
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`: 22546 collected identities match inventory.
- Regression falsification: a runtime-only wrapper discarding `terminal_cause`
  before `_reconcile_terminal_graph` makes `current-failure` fail at the cause
  assertion (`StepBudgetExhausted` versus incomplete legacy evidence). No
  repository files were mutated for this negative control.

Exclusions: this SQLite crash/reopen proof does not establish PostgreSQL
restart behavior, process termination by OS signal, or cancellation while a
physical Attempt is already settling. These are not substituted with skipped
cases in the four acceptance tests. Recovery intentionally adds one canonical
`run.recovery_disposition` event relative to the uninterrupted control; the
second restart adds zero events and changes no record.
