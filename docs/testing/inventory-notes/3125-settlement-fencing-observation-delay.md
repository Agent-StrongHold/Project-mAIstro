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
  `c0d6b2e9e690a91565ffaf378ec2e9a384e6cb69` (#3214), in `548dd6f1a` to
  `69a7e60ba3b11044a6cf92e6cfefdba23ac2dc5b` (#2771), in `5a530334f` to
  `97241a7bb5809798bdd8c14506a092fe1ca1d68f` (#3261) and in `d63b81b94` to
  develop base `ae1630561a78913b90793baa0102db8459c8c7bf` (#3161); no sync
  touched `packages/maistro-core/src` or any `quality/` ledger (`git diff
  --numstat origin/develop -- quality/` is empty at `d63b81b94`), and every
  command below was re-run at `d63b81b94`. No production module changed.
- Exercised entrypoints: a real `run_durable_graph` walk parked at each
  settlement barrier; `CanonicalDurableRunStore.reconcile_persistence(now=…)`
  as the observer tick; `resume_due_graph_runs` for the due-scan restart leg.
- Commands and results (no exclusion — every case ran, zero skips):
  - `MAISTRO_TEST_PG_DSN=postgresql://…@127.0.0.1:5434/maistro_test uv run pytest
    packages/maistro-core/tests/graph/durable_runs/test_settlement_fencing_under_observation_delay.py -q -rA`
    → **18 passed**, 0 skipped, including all six `spine[postgres]` cases
    against a migrated `pgvector/pgvector:pg18` server (`alembic_version`
    `080`, still the tree's alembic head at `d63b81b94`). The server was the
    `maistro-pg3125` container at `127.0.0.1:5434`, its schema applied with
    `uv run alembic upgrade head`.
  - Same DSN, `uv run pytest packages/maistro-core/tests/graph/durable_runs/ -q`
    → 1064 passed, 4 xfailed, 0 skipped — the new file interferes with no
    neighbour. (Without the DSN the directory's 82 PostgreSQL cases skip:
    982 passed, 82 skipped, 4 xfailed. A skip is not evidence.)
  - `uv run ruff check` and `uv run ruff format --check` → clean.
  - `uv run python scripts/check-suite-inventory.py` (CI form: no
    `MAISTRO_TEST_PG_DSN`, as in the `test` job of `ci.yml`) → ok, 21 suites
    match the recorded inventory, 43694 collected node IDs at `d63b81b94`
    (baseline + this note's `+18` + the develop notes synced above). Run
    *with* the DSN exported
    it reports `maistro-core/tests` +21: `workspaces/test_store_boundary_scope_conformance.py`
    appends its `postgres` backend to `BACKENDS` at collection time when a DSN
    is configured, which CI's inventory step never does. That is a property of
    the environment, not of this branch.
  - `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
    → exit 0, 1253 reviewed identities → 1253 findings at `d63b81b94`
    (develop's #3161 retired three rows; 1256 → 1256 at `548dd6f1a`).
  - `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate ae1630561a78…`
    (the `Quality / Acceptance state` job's exact command), with the DSN and
    `DATABASE_URL` set, `maistro-evolve` and `pytest-timeout` installed as that
    job does, and under the canonical PR CI environment (`GITHUB_ACTIONS=true`,
    `GITHUB_EVENT_NAME=pull_request`,
    `GITHUB_REPOSITORY=Agent-StrongHold/Project-mAIstro`,
    `GITHUB_BASE_REF=develop`, `RATCHET_BASE_REV=origin/develop`) → exit 0:
    AC-4 claimed, annotated `maistro.graph.durable_runs.canonical_store`, at
    rung `reachable`, covered by this file; acceptance mandate `criteria added
    or newly claimed: 1, unproven and not declared so: 0`; chain and decision
    mandates OK; `ticked but unproven: 0`; `criteria_claimed_but_unproven: 0`
    in `quality/ac-state.json`. The same measurement run locally without
    that environment fails conservatively with `unbanked improvement —
    design_coverage: 46.9918, floor still says 46.9377` (the fold's
    `feat-decision-engine-preference-learning.json`, with the #3088 grant
    authorizing a fall to 46.3207; measured 46.9918% over 174 taken decisions
    at `d63b81b94`). That is the
    documented local exact-banking policy (`scripts/check-ac-state.py`
    `_review_slack_policy`; `scripts/check_ac_state_impl.py`
    `_slack_this_run_enforces`, #620), which the canonical PR and merge-queue
    paths relax by design. No `quality/ac-state-notes/` note was banked: a
    banked floor becomes an exact regression on CI if its measurement lands
    below the banked value, for no CI benefit. The merge-queue event was also
    exercised locally (`GITHUB_EVENT_NAME=merge_group`, a synthetic
    `GITHUB_EVENT_PATH` payload naming the same base, which drives the
    detached-base `git worktree add` measurement) → exit 0: `candidate
    preserves the actual measured AC-state of base ae1630561a78…`, mandates
    OK, no temporary worktree left behind. Re-run at `d63b81b94`; the same
    two CI-path runs at `548dd6f1a` against base `69a7e60b…` also exited 0.
- The tests fail against the regressions they name. Three single-line mutations
  of `canonical_store.py`, each run against the `memory` spine with the file
  restored afterwards (`git status` clean):
  - `_has_stalled_active_frontier`: drop the `has_live_execution_lease` guard →
    only `test_a_live_lease_holder_is_not_overridden_at_the_quiet_boundary`
    fails (a reconciler claims a live writer at +60 s).
  - `_has_stalled_active_frontier`: an empty frontier claims without
    `_spine_is_quiet` → only
    `test_a_writer_paused_before_its_terminal_continuation_write` fails (the
    +59 s tick claims).
  - `_terminal_long_observed`: the first sighting settles at once → both
    `after_continuation` cases fail (a single tick settles the residue).
  The stale-writer refusal is asserted directly
  (`pytest.raises(ValueError, match="version regression")` in the
  `before_continuation` case), so removing that fence fails the test by
  construction; the expired-lease `mid_node` case records in its docstring
  that the stale writer there is contained rather than refused, as a residual.
- Exclusions: none. The six PostgreSQL cases are required and were executed;
  without `MAISTRO_TEST_PG_DSN` they skip, and a skip must not be read as
  completion.
