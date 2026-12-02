---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
---

# #1199: develop-sync (origin/develop faa59d58d) conflict resolution and validation

Scope snapshot: issue #1199 only, branch `auto-1199`, assigned starting head
`d92d3a88fad60ff46750a5de5ca0f55b7fcd2b3d`, develop base
`faa59d58d8b13be7863a2cb96576c90a1bdf7de4`. The previous round left an
in-progress merge of `origin/develop` with 12 unresolved conflicts. This
round resolves every conflict in place (merge commit `c288bbd216e8`), adds no
tests, and re-runs the acceptance battery on the resolved tree.

## Resolution method (evidence, not symmetry)

For every conflicted file, ours (branch `d92d3a88f`) and theirs (`faa59d58d`)
were diffed whole-file against the merge base `a6a0969ca`. In every case the
develop side is the strict semantic superset of the branch's #1199 work —
develop already absorbed the canonical due tick, durable tombstone deletes,
serialized SQLite `record_fire`, and the #2467 projection authority — so the
conflicts were all "develop evolved the same feature further":

- `scheduling/store.py`, `scheduling/pg_store.py`: develop's
  `delete(schedule_id, *, tombstone=True)` parameterization (default keeps the
  branch's durable delete-marker behavior; `tombstone=False` is the
  template-clearing escape hatch with no marker).
- `services/schedule_projection.py`: develop's repair pass adds the
  canonical-enumeration failure guard and the deferred-imports skip.
- `test_scheduler_projection_authority.py`: develop's sys.path/worker-detail
  hardening of the independent-process race (PR #2512 CI repair).
- `test_admission_backend_parity.py`, `test_pg_admission.py`: develop's
  `provision_workspace()` refactor of the PG fixture provisioning
  (workspace created if absent; the spine creates the Root eagerly).
- `test_cross_product_parity.py`: develop's real Evolve→Conductor execution
  scenario plus the projection-ledger snapshot/reset leakage repair.
- Migration-chain tests: develop's head-`075` expectations. The merged
  `alembic/versions/` chain is linear: this branch's
  `069_schedule_deletions` flows into develop's `070`..`075`; the chain-tip
  tests assert `get_heads() == ["075"]` and pass against the merged directory.
- Inventory notes: each side's round documentation unioned by taking the
  superset of `1199-exact-head-revalidation-092764.md` (ours) and
  `1199-independent-process-startup-race.md` (theirs).

No test functions were added or removed by this round; the merge itself
brings develop's tests, which the merged recorded inventory already counts
(`scripts/check-suite-inventory.py`: 21 suites match).

## Executed validation at the resolved merge commit `c288bbd216e8`

Real PostgreSQL: docker `pgvector/pgvector:pg18` on `127.0.0.1:18999`,
`MAISTRO_TEST_PG_DSN` set. The shared database was stamped at `069`;
`uv run alembic upgrade head` applied `070`..`075` cleanly (the merged chain
executes end-to-end on real PG), then:

- `uv run ruff check .` — passed. `uv run ruff format --check .` — 7524 files.
- `uv run mypy packages/maistro-core/src packages/maistro-server/src
  packages/maistro-turing/src packages/maistro-canvas/src
  packages/maistro-bootstrap/src packages/maistro-registry/src
  packages/maistro-ext-sdk/src` — no issues in 979 files.
- Core scheduling battery (store + admission parity + pg admission) —
  **114 passed** (PG legs executed).
- Projection authority + canonical definitions + canonical due —
  **103 passed, 1 skipped** (the memory leg of the two-process race, which by
  design needs durable state; sqlite and PG legs ran).
- `tests/migrations/` — **52 passed, 122 skipped** (PG-required legs ran;
  skips are service-bound suites unrelated to this issue).
- Cross-product parity — **26 passed**; strict closeout selections (schedule,
  evolve, builders, golden, report) — **5 passed**, including the resolved
  evolve real-execution scenario asserting `status == "PASSED"`.
- Leakage reproducer (`tests/cross_product_parity` +
  `test_legacy_import_happens_exactly_once` in one process) — **29 passed**.
- Full `packages/hive-conductor/backend/tests` — **4829 passed, 39 skipped**,
  5:04, with PG configured.
- Full `packages/maistro-core/tests` — **19240 passed, 324 skipped,
  7 xfailed**, 9:48, with PG configured.
- CI gates: `scripts/check-suite-inventory.py` (21 suites match),
  CI-exact `scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` (1210 reviewed identities
  = 1210 findings; no ledger amendment needed),
  `check-compliance.py`, `check-cross-package-imports.py`,
  `check-api-route-contracts.py`, `check-durable-table-inventory.py`,
  `check-merge-markers.py` — all passed.

## Acceptance cross-check at this head

Production `_tick_due` selects candidates from
`container.schedule_store.due(now=now)` (`services/scheduler.py`), re-reads
under `definition_lock`, and consumes the canonical Run; SQLite `record_fire`
holds a `BEGIN IMMEDIATE` transaction (`_serialized_write`), and every
evaluation persists the computed `next_due_at` including the no-fire case
(`test_no_fire_persists_next_due_and_stops_selection`). The #2467 restart
behavior (canonical edit/delete survives a crash before the Hive projection
write; one-time tombstone-aware legacy import; truthful degraded reporting)
is covered by `test_scheduler_projection_authority.py` on memory/sqlite/PG.
Two-backend cursor/occurrence parity is covered by
`test_admission_backend_parity.py` and `test_pg_admission.py`
(`test_two_admitters_concurrently_claim_each_due_occurrence_once`). The
integrated negative-before/positive-after CI closure gate is an
integration-time artifact and remains the maintainer's closure step; this
round is a validation handoff, not integration approval.

Inventory delta: zero — no tests added or removed by this round.
