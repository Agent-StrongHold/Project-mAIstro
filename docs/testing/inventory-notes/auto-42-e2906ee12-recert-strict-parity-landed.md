# auto-42 round: issue #42 recertification at e2906ee12 + develop sync d645e74e2

Lane L42 implement/verify round. Starting head `e2906ee12b78ee4bdb238a18693426c02f0c3908`
(branch `auto-42`); every acceptance check re-executed against reachable
production behavior — the prior round's claims were not assumed. The round's
driver supplied **no check-*.log files** (the previous job died on a provider
404 before running anything), so all evidence below was produced in this
worktree, this round.

## Develop sync

`origin/develop` advanced one commit past the dispatch base
(`656ef384e` → `d645e74e24`, the #2628 dead-end stub inventory resolution:
docs + a truth-telling docstring fix in
`packages/maistro-canvas/src/maistro_canvas/canvas/publishing.py`). Merged
cleanly — **zero conflicts**; merge commit `906fa1dd41` is this note's head.
Canvas publish suite re-run post-merge: 27 passed.

## Correction to the previous round's NEEDS-DEEP-REVIEW basis

The prior note (auto-42-c0b25452c) recorded "#459's strict no-abstention
parity suite + named CI job does not exist in this tree". **That is stale**:
the synced develop merge had already landed both, and this round verified
them at head:

- `.github/workflows/cross-product-parity-strict.yml` — manual
  (`workflow_dispatch`) strict-mode invocation of
  `uv run pytest tests/cross_product_parity` with `MAISTRO_PARITY_STRICT=1`.
- `tests/cross_product_parity/` — harness + 26-test suite. Development mode:
  **26 passed**. Strict mode: **2 failed / 24 passed**, and the failure is
  the suite working as designed — a single named blocker,
  `#463 golden fixtures checked against a real product observation` (a
  source-probe `ScenarioAbstained`, honest abstention, no suppression).
  `dependency_assessment` over the manifest: **9 of 10 dependencies LANDED**
  (Builders #734, Evolve #51, scheduler #231, Conductor inspection #1036,
  ontology #458, golden baselines #463, and the three real #459 scenarios);
  the one BLOCKED entry is the same golden-product-observation seam,
  which its description ties to issue #459 (open) — the converged-product
  observation producer is not shipped, and fabricating it is what the
  harness exists to refuse.

So the strict-parity residue is now *one named dependency on open issue
#459*, not an absent suite. GitHub issue closure (#459, #232, #1242 remain
open in the 2026-12-02 dispatch snapshot) stays outside implement-lane
permissions.

## Executed validation (all commands real, this worktree)

Real PostgreSQL 18.6 (`auto-42-lane-pg`, 127.0.0.1:18421, migrated,
`alembic current` = `075` = head):

| Command | Result |
| --- | --- |
| `uv run pytest packages/maistro-core/tests/runs -q` (PG DSN) | **2106 passed, 4 skipped** — skips verified by name: archive payload-loss leg (store cannot lose payloads), in-memory retention health probe, 2× continuation-store probes |
| `uv run pytest packages/maistro-core/tests/runs/test_pg_two_worker_cancellation_1242.py -v` | **3 passed** — cross-OS-process owner, STOP_PENDING while provider live, late success fence-refused, SIGKILL owner → reclaim settles UNCERTAIN, restart durability |
| crash-window/reclaim/recovery 11-file battery (#232 R1) | **148 passed** |
| task receipt suites (`test_cancel_receipt_1242.py`, durability, runner cancellation/refusal, idempotency, queue persistence) | **124 passed** |
| `uv run pytest packages/maistro-server/tests -k "cancel or receipt or run" -q` (PG DSN) | **138 passed** |
| capabilities battery (PG DSN) | **885 passed, 1 skipped** |
| graph battery (PG DSN) | **2560 passed, 1 skipped, 4 xfailed** (documented supersessions) |
| focused SQLite receipt/fencing/correlation/replay-guard set | **58 passed** |
| parity suite development mode | **26 passed** |
| parity suite strict mode (`MAISTRO_PARITY_STRICT=1`) | 24 passed, 2 failed on the single named #463/#459 blocker (expected fail-closed; see above) |

Static / CI-exact gates (re-run post-merge at `906fa1dd41`):

| Command | Result |
| --- | --- |
| `uv run ruff check .` / `uv run ruff format --check .` | pass / 7561 files formatted |
| `uv run mypy packages/maistro-core/src ... packages/maistro-ext-harness/src` (the 10-package list ci.yml actually runs) | **Success, no issues in 1156 source files** (previous note's "979 files" was the older 7-package AGENTS.md list) |
| `uv run python scripts/check-execution-lifecycles.py` | OK: 19 vocabularies, all classified |
| `uv run python scripts/check-backlog-consistency.py` | OK (167 items) |
| `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run python scripts/check-suite-inventory.py` | ok: 21 suites match, no test movement |

## Production-path verification (code read, not assumed)

- Dispatch order: `maistro/runs/service.py` `execute_node` creates the
  NodeRun then hands to `AttemptExecutionService.execute`
  (`maistro/runs/execution.py`) which persists the Attempt
  (`create_attempt`, execution.py:422) and only then invokes Runtime with
  `attempt_id` as the physical identity; `context_factory` is documented to
  run "only after the Attempt has been persisted" (execution.py:401).
- Receipt vocabulary is single-source: `maistro/runs/cancellation.py`
  (`STOP_CONFIRMED`/`STOP_PENDING`/`UNCERTAIN` + diagnosis);
  server wires `RunExecutionService.cancel_run_receipt` plus task-queue
  receipt settlement at `packages/maistro-server/src/maistro_server/api/runs.py:151`.
- Invocation uniqueness: `maistro/capabilities/invocation_store.py` enforces
  one non-failed Invocation per `(run_id, effect_scope, binding_id,
  effect_key)` (unique index + insert/update guards).
- Lease/heartbeat/fencing: `AttemptExecutionService` renews at TTL/3 with
  permanent refusal on stale tokens; reclaim machinery proven by the 148-test
  PG battery.

## Acceptance disposition at this head

Every locally provable criterion remains proven green on real PostgreSQL,
with two authority-bound residues unchanged in kind:

1. GitHub closure acts for #232/#1242 (tests exist and pass in-tree; the
   issues sit open pending owner acceptance) — a GitHub mutation this lane
   is hard-prohibited from performing.
2. Strict #459 closeout: the suite and workflow now exist in-tree; the last
   blocker is the #463 golden-product-observation seam owned by open issue
   #459 (its producer is unshipped product behavior, not a test-stub gap).

No tests added or removed this round; no `inventory-delta` key (zero
movement). Branch left one develop-sync commit ahead of the prior head,
worktree clean after commit.
