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

- Revision: worktree branch `auto-3125-3125-prove-settlement-fencing-under-observation`.
  The proof -- this test file, the SPEC-121926-183c AC-4 tick and this note -- is
  commit `9ff638171c`. develop was then synced in `dbcb3b73fa` to develop base
  `c0d6b2e9e690a91565ffaf378ec2e9a384e6cb69` (#3214, no `maistro-core`
  change), and every command below was re-run at that sync. No production
  module changed.
- Exercised entrypoints: a real `run_durable_graph` walk parked at each
  settlement barrier; `CanonicalDurableRunStore.reconcile_persistence(now=…)`
  as the observer tick; `resume_due_graph_runs` for the due-scan restart leg.
- Commands and results (no exclusion — every case ran, zero skips):
  - `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5434/maistro_test uv run pytest
    packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py -q -rA`
    → **18 passed**, including all six `spine[postgres]` cases against a
    migrated `pgvector/pgvector:pg18` server (`alembic_version` `080`).
  - Same DSN, `uv run pytest packages/maistro-core/tests/graph/durable_runs/ -q`
    → 1064 passed, 4 xfailed, 0 skipped — the new file interferes with no
    neighbour. (Without the DSN the directory's 82 PostgreSQL cases skip:
    982 passed, 82 skipped, 4 xfailed. A skip is not evidence.)
  - `uv run ruff check` and `uv run ruff format --check` → clean.
  - `uv run python scripts/check-suite-inventory.py` (CI form) → ok, 21 suites
    match the recorded inventory, 43613 collected node IDs (baseline + this
    note's `+18`).
  - `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
    → 1256 reviewed identities → 1256 findings.
  - `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate c0d6b2e9e…`
    with the DSN, under the canonical PR CI environment
    (`GITHUB_EVENT_NAME=pull_request`, `GITHUB_BASE_REF=develop`) → exit 0:
    AC-4 at rung `reachable`, covered by this file; acceptance, chain and
    decision mandates OK; `ticked but unproven: 0`. The same measurement run
    locally without that environment fails conservatively with `unbanked
    improvement — design_coverage: 46.9918, floor still says 46.3207`. That is
    the documented local exact-banking policy (`scripts/check-ac-state.py`
    `_review_slack_policy`; `scripts/check_ac_state_impl.py`
    `_slack_this_run_enforces`, #620), which the canonical PR and merge-queue
    paths relax by design. No `quality/ac-state-notes/` note was banked: a
    banked floor becomes an exact regression on CI if its measurement lands
    below the banked value, for no CI benefit.
- Exclusions: none. The six PostgreSQL cases are required and were executed;
  without `MAISTRO_TEST_PG_DSN` they skip, and a skip must not be read as
  completion.
