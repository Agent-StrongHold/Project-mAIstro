---
inventory-delta:
  packages/maistro-core/tests: +18
---
# 3125-settlement-fencing-observation-delay

Eighteen node IDs added by
`packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py`
(#3125; SPEC-121926-183c AC-4): six cases over the `memory`, `sqlite` and
`postgres` spine parametrizations. Nothing was removed or moved, and no
production module changed, so no compensating delta is hidden in this number.

The PostgreSQL parametrization skips only without `MAISTRO_TEST_PG_DSN`; a skip
is not evidence for this issue, and the local proof run executed all six
PostgreSQL cases against a migrated `pgvector/pgvector:pg18` server with zero
skips (`18 passed`).

- `test_a_live_lease_holder_is_not_overridden_at_the_quiet_boundary` -- a
  lease-valid writer parked mid-frontier is left byte-identical by two racing
  reconcilers at 59, 60 and 61 seconds.
- `test_an_expired_lease_holder_is_claimed_once_and_cannot_corrupt_the_result`
  -- after lease expiry exactly one reconciler claims; the released writer is
  contained (not version-refused) and the result is one COMPLETED Run.
- `test_a_writer_paused_before_its_terminal_continuation_write` -- the
  quiet-period boundary at an empty frontier: 59 holds off, 60 claims once.
- `test_a_writer_paused_between_its_continuation_and_spine_settlement_writes`
  and `test_a_second_tick_settles_the_residue_while_the_writer_is_held` --
  per-version observation holds reconcilers off one whole period, then two
  racers produce one intent, one transition and one recovery event.
- `test_a_writer_paused_after_its_spine_settlement_write_has_nothing_left_to_fence`
  -- both writes durable: every tick is idempotent.

## Proof record (issue #3125 / SPEC-121926-183c AC-4)

- Revision: worktree branch `auto-3125-3125-prove-settlement-fencing-under-observation`,
  head `0857318467063b6aff2433620cc0b0e6d7afc84a`, develop base
  `eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa`. No production module changed.
- Exercised entrypoints: a real `run_durable_graph` walk parked at each
  settlement barrier; `CanonicalDurableRunStore.reconcile_persistence(now=…)`
  as the observer tick; `resume_due_graph_runs` for the due-scan restart leg.
- Commands and results (no exclusion — every case ran, zero skips):
  - `uv run pytest packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py -q -k "memory or sqlite"` → 12 passed.
  - `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5434/maistro_test uv run pytest
    packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py -q`
    → **18 passed**, including all six `spine[postgres]` cases against a
    migrated `pgvector/pgvector:pg18` server (`alembic_version` `080`).
  - `uv run pytest packages/maistro-core/tests/graph/durable_runs/ -q` → 982
    passed, 82 skipped (the directory's other PG-parametrized cases, DSN unset),
    4 xfailed — the new file interferes with no neighbour.
  - `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`
    → ok, 22560 collected node IDs (baseline + this note's `+18`).
  - `uv run ruff check` and `uv run ruff format --check` → clean.
- Exclusions: none. The six PostgreSQL cases are required and were executed;
  without `MAISTRO_TEST_PG_DSN` they skip, and a skip must not be read as
  completion.
