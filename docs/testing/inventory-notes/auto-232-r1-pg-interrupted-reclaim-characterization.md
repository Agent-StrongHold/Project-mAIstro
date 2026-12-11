---
inventory-delta:
  packages/maistro-core/tests: +2
---

# auto-232 — R1: interrupted-reclaim characterization on real PostgreSQL (#232)

Extends the two #1863/#232-P5a characterization nodes in
`packages/maistro-core/tests/runs/test_interrupted_reclaim_characterization.py`
with a `postgres` parametrization leg each (+2 collected node IDs), per the
#232 dispatch scope's single READY item (R1): adapt #1872's
`test_recovery_tick_rediscovers_reclaim_committed_before_reconcile` and
`test_explicit_recovered_reconcile_parks_same_reclaimed_evidence` to the real
`PgRunStore` with independent committed reads and fresh pools.

What the new legs prove, without touching the desired assertions (no
xfail/skip/inversion; the only skip is the tree's standard
"MAISTRO_TEST_PG_DSN is not set" environmental gate):

- The "walker" runs on an asyncpg pool the test built itself; the reclaim commit
  is injected exactly as on memory/SQLite (crash after physical CANCELLED+
  RECOVERED commit, before logical reconciliation).
- The walker's pool is closed before anything recovery-side reads — process
  death, not a copied object. The fresh owner reconciles on a second,
  independently built pool, so every pre-tick and post-tick assertion is an
  independent committed read; the pre-tick read observes the committed reclaim
  while no walker connection exists.
- Recovery then parks Run and NodeRun WAITING through the shipped public tick /
  explicit `CancellationCause.RECOVERED` reconcile, identical to the memory and
  SQLite legs, and the repeat tick is a fixed point (snapshot equality).

Unrelated Container services stay memory-backed in both replicas, the same
shape `test_pg_spine_crash_windows.py` ships; every lifecycle read/write goes
through the production `PgRunStore`.

Evidence (lane validation, pgvector/pgvector:pg18, migrated to alembic head):

- `uv run pytest packages/maistro-core/tests/runs/test_interrupted_reclaim_characterization.py -q`
  (no DSN): 4 passed, 2 skipped (PG legs skip; memory/SQLite unchanged).
- With `MAISTRO_TEST_PG_DSN` set: **6 passed, 0 skipped** — both named nodes
  pass on all three backends, so the P5a production repair holds on the
  canonical durability target at this SHA.

R1 boundary honored: fixture/test-boundary change only — no production change,
no subprocess harness, no xfail/skip/inversion.

## Verification round 2 (salvage, job 5c67ebbc)

Re-proved against the canonical durability target on this round's environment
(pgvector:pg18, alembic head, independent re-run — not inherited claims):

- With `MAISTRO_TEST_PG_DSN`: 6 passed, 0 skipped; no-DSN: 4 passed, 2 skipped
  (standard environmental gate only).
- `uv run pytest packages/maistro-core/tests/runs -q` with DSN: 2106 passed,
  4 skipped; `python scripts/check-suite-inventory.py` (CI invocation): ok.
- Fail-before/pass-after re-proven on the postgres leg: a temporary
  `return 0` at the top of
  `Container._reconcile_unreconciled_terminal_attempts` (disabling the P5a
  replay half) fails
  `test_recovery_tick_rediscovers_reclaim_committed_before_reconcile[postgres]`;
  reverted, it passes again.
- Salvage committed this round: the finally-blocks now retain and close the
  fresh replica's recovery pool (`recovery_pool`), which the first round built
  inline without keeping a reference — pure resource hygiene, no behavioral
  change; the full battery above ran with this fix in place.

## Verification round 3 (recert, job 118d7959, head 4f2ea7c4a4eaf26b452d29de15010efa3c000339 == develop base)

Independent re-run on this round's environment (pgvector:pgvector:pg18,
`auto-232-validation-pg` on 127.0.0.1:15932, migrated to alembic head `075` =
this tree's head; `uv sync --locked --extra dev` before any gate was trusted):

- Collected node IDs (6, unchanged): `test_recovery_tick_rediscovers_reclaim_committed_before_reconcile[memory|sqlite|postgres]`,
  `test_explicit_recovered_reconcile_parks_same_reclaimed_evidence[memory|sqlite|postgres]`.
- No DSN: 4 passed, 2 skipped — skip reason is the standard
  "MAISTRO_TEST_PG_DSN is not set" environmental gate only.
- With `MAISTRO_TEST_PG_DSN`: **6 passed, 0 skipped** — both named nodes hold
  on memory, SQLite, and the real `PgRunStore` with fresh per-process pools
  and independent committed reads.
- Full `packages/maistro-core/tests/runs -q` with DSN: **2106 passed,
  4 skipped** in 166s — identical counts to round 2 at this SHA.
- Fail-before/pass-after re-proven on the postgres leg: a temporary `return 0`
  at the top of `Container._reconcile_unreconciled_terminal_attempts`
  (disabling the P5a replay half) FAILED
  `test_recovery_tick_rediscovers_reclaim_committed_before_reconcile[postgres]`;
  reverted, both postgres nodes pass again (`2 passed`). No production diff
  remains (`git status` clean apart from this note).
- `uv run ruff check .` and `uv run ruff format --check .`: clean (7555 files).
- `python scripts/check-suite-inventory.py` (CI invocation): ok — 21 suites
  match the recorded inventory, 38752 unique node IDs.

R1 boundary remains honored at this head: fixture/test-boundary change only,
no production change, no subprocess harness, no xfail/skip/inversion. Parent
acceptance items staged to R2–R5 (activation, RUNNING-worker kill, replica
proof) stay blocked per the #232 dispatch scope and are not claimed here.
