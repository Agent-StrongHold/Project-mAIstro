# auto-42 round: issue #42 recertification after develop sync at f9c9e03b6

Lane L42 implement/verify round. Resolves the lane's standing NEEDS-DEEP-REVIEW
block by syncing `origin/develop` into `auto-42` and re-executing the full
acceptance battery at the merged head. The round's driver supplied **no
check-\*.log files** (the immediately previous job died on a provider 503
before running anything), so every result below was produced in this worktree,
this round. Prior rounds' claims were re-proven, not assumed.

## Develop sync

`origin/develop` had advanced two commits past the branch:

- `9989b6de0` — #2634 maistro-factory machine contracts: new
  `packages/maistro-core/src/maistro/factory/` (7 modules) +
  `packages/maistro-core/tests/factory/` (7 files, 51 tests) + additions to
  `scripts/check-reachability.py` / `scripts/verify-wheel-imports.py`.
- `7ad2e42df` — M1-C5 convergence note
  (`docs/testing/inventory-notes/verify-53-convergence-conduit-runs-bdeaf8504.md`)
  + factory docs.

Merged cleanly — **zero conflicts** (merge commit `f9c9e03b6`, this note's
head). The diff against the old head is purely additive: nothing under
`maistro/runs/`, `maistro/capabilities/`, or the server API changed, so the
#42 execution surface is untouched by the merge — re-verified by code read and
by the identical test counts below.

## Executed validation (all commands real, this worktree, head `f9c9e03b6`)

Real PostgreSQL 18.6 (`auto-42-lane-pg`, 127.0.0.1:18421, `alembic_version` =
`075` = head, re-checked this round):

| Command | Result |
| --- | --- |
| `uv run pytest packages/maistro-core/tests/runs -q` (PG DSN) | **2106 passed, 4 skipped** — identical counts to the prior recertification; skips verified by name: archive payload-loss leg, in-memory retention health probe, 2× continuation-store probes |
| `uv run pytest packages/maistro-core/tests/runs/test_pg_two_worker_cancellation_1242.py -v` | **3 passed** — fence-refused late success, SIGKILL owner → reclaim settles, restart durability |
| 11-file #232 crash-window/reclaim battery (`test_crash_window_invariants.py`, `test_pg_spine_crash_windows.py`, interrupted-reclaim ×2, recovered disposition ×2, reclaim construction/exact-id, orphaned-recovery ×2) | **132 passed** |
| 8-file receipt battery (`tasks/test_cancel_receipt_1242.py`, `test_receipt_durability.py`, `test_runner_cancellation_receipt.py`, `test_runner_run_refusal.py`, idempotency ×2, `test_queue_persistence.py`, `runs/test_cancellation_receipt_1242.py`) | **164 passed** |
| `uv run pytest packages/maistro-server/tests -k "cancel or receipt or run" -q` (PG DSN) | **138 passed, 656 deselected** |
| `uv run pytest packages/maistro-core/tests/factory -q` (new from develop) | **51 passed** |
| parity suite development mode (`tests/cross_product_parity`) | **26 passed** |
| parity suite strict mode (`MAISTRO_PARITY_STRICT=1`) | 24 passed, 2 failed — unchanged: the single named blocker `ScenarioAbstained: real golden observation (#463) producer -> canonical spine -> Conductor boundary is not shipped` (honest abstention, fail-closed by design; the producer is owned by open issue #459) |

Static / CI-exact gates (CI argument lists read from `.github/workflows/ci.yml`):

| Command | Result |
| --- | --- |
| `uv run ruff check .` / `uv run ruff format --check .` | pass / 7578 files formatted |
| `uv run mypy` (the exact 10-package list ci.yml runs) | **Success, no issues in 1163 source files** (1156 → 1163: the seven new factory modules) |
| `uv run python scripts/check-execution-lifecycles.py` | OK: 19 vocabularies, all classified |
| `uv run python scripts/check-backlog-consistency.py` | OK (167 items) |
| `uv run python scripts/check-merge-markers.py` | ok (merge was conflict-free; gate confirms no markers) |
| `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run python scripts/check-suite-inventory.py` | ok: 21 suites match, 38803 unique identities (0 duplicates, 0 byte-identical files) |
| `uv run python scripts/check-cross-package-imports.py` | ok: 3787 files, 11 packages |

## Production-path verification (code re-read at merged head, not assumed)

- Dispatch order unchanged: `maistro/runs/execution.py` —
  `AttemptExecutionService.execute` persists the Attempt via
  `create_attempt` (execution.py:422) and only then invokes the Runtime;
  `context_factory` documented and implemented to run "only after the Attempt
  has been persisted and marked running" (execution.py:401).
- Receipt vocabulary still single-source:
  `maistro/runs/cancellation.py:59-69` (`STOP_CONFIRMED`/`STOP_PENDING`/
  `UNCERTAIN` + diagnosis); server wires
  `RunExecutionService.cancel_run_receipt` at
  `packages/maistro-server/src/maistro_server/api/runs.py:151`, with
  task-queue receipt settlement on the same path.
- Canonical model intact: `Goal -> Graph -> Run -> NodeRun -> Attempt` with
  one AttemptExecutionService execution authority; the merge added
  `maistro/factory` (machine contracts for package certification) — no
  second scheduler or execution lifecycle (execution-lifecycles gate green).

## Acceptance disposition at `f9c9e03b6`

Unchanged in kind from the e2906ee12 recertification; every locally provable
criterion re-proven green on real PostgreSQL:

1. Attempt-before-work persistence, single Invocation per governed effect,
   ordinal retry Attempts, fencing/lease/reclaim, crash-window convergence,
   and requested/pending/confirmed cancellation receipts — all exercised and
   green in the batteries above at this exact head.
2. GitHub closure acts for #232/#1242/#459: all three sit **open** in the
   2026-12-02 dispatch snapshot. Their in-tree tests exist and pass, but
   closing the issues is a GitHub mutation this lane is hard-prohibited from
   performing.
3. Strict #459 closeout: the named strict parity job
   (`.github/workflows/cross-product-parity-strict.yml`) and the 26-test
   suite exist in-tree; the only strict residue is the #463
   golden-product-observation seam owned by open #459 (its producer is
   unshipped converged-product behavior, which the harness must not
   recreate). CI run IDs for the strict job cannot be fabricated by a
   worker.

No tests added or removed by this lane this round; no `inventory-delta` key
(zero movement; the +51 factory identities arrived via develop's own landing
and the suite-inventory gate passes at the merge). Branch left clean at merge
commit `f9c9e03b6` with this note.
