# Issue #1242 recertification evidence — `develop@4f2ea7c4a4ea`

Wave 1 RECERT lane (`auto-1242-recert-1242`): replay of the 2026-11-21 M1
repair contract in the issue body at the exact head
`4f2ea7c4a4eaf26b452d29de15010efa3c000339` (develop base; merge `abe35190fd6d`
from PR #2496 is an ancestor). Verification only — no production edits. The
job directory supplied no `check-*.log` files; every check below was executed
locally in the lane worktree. Local evidence is not merge or acceptance
approval; hosted required CI on this branch remains a separate gate.

## Environment

- `uv sync --locked --extra dev`, later `--all-extras --inexact` plus
  `uv pip install -e packages/maistro-evolve` for the CI-exact mypy gate.
- PostgreSQL: dedicated container `auto-1242-recert-pg`
  (`pgvector/pgvector:pg18`, `127.0.0.1:15934`), `alembic upgrade head`
  reached revision `075`; tests ran with `MAISTRO_TEST_PG_DSN` set and
  `DATABASE_URL` unset.

## Acceptance-criterion map (all executed at the exact head)

| Contract criterion (issue body, 2026-11-21) | Evidence |
| --- | --- |
| Queued cancellation prevents any physical invocation, even competing dispatch/claim | `claim_consumer_run` refuses any Run not `QUEUED` (`packages/maistro-core/src/maistro/runs/consumer_claim.py`, `ConsumerClaimLost`); the receipt aggregate names the durable fence as the refusal of competing claims (`packages/maistro-core/src/maistro/runs/cancellation.py`, `aggregate_disposition` docstring). Tests: `test_a_queued_cancellation_confirms_that_no_physical_try_existed` and `packages/maistro-core/tests/runs/test_consumer_claim_recovery.py` (10 passed, incl. concurrent-claim single-winner). |
| Locally active cancel joins provider/Attempt; confirmed only after evidence; completion-race reports actual winner | `AttemptExecutionService.cancel_registered_run_evidence` / `cancel_registered_evidence` return per-try signal evidence (`packages/maistro-core/src/maistro/runs/execution.py`); `classify_attempt` grants `STOP_CONFIRMED` only when the durable row agrees; a fence that loses the race is forced `COMPLETION_WON` (`packages/maistro-core/src/maistro/runs/service.py`, `_receipt`). Tests: `test_cancelling_a_registered_run_transitions_a_still_open_run` (unlaunched try reports `False`, no stop claimed), `test_a_fence_that_loses_the_completion_race_reports_the_winner`, `test_cancelling_an_already_completed_run_reports_the_actual_winner`. |
| PG worker A runs provider while worker B cancels; B cannot claim a remote stop until proven; terminal reconcile or explicit uncertainty | Real two-OS-process suite on migrated PG 18, `packages/maistro-core/tests/runs/test_pg_two_worker_cancellation_1242.py`: 3 passed. The parent cancels while the child's bounded provider runs → `STOP_PENDING` with diagnosis; after SIGKILL of the owner, receipt stays `STOP_PENDING`, and lease reclaim's `CANCELLED+RECOVERED` row is still reported `UNCERTAIN` (`is_reclaim_settled`), never a claimed stop. |
| Late owner cannot publish Run/Invocation success after the fence; restart/reassignment handled | Same PG suite: the child's late provider success is refused by the durable fence (child writes `outcome: refused`; `AttemptExecutionService._settle_provider_success` honors the fence); `test_the_fence_is_durable_for_a_worker_that_restarts_afterwards` covers the restart leg. 3 passed. |
| Task, Run and Conductor receipts agree on requested/confirmed/uncertain + cause; #2466 peer-denied control never invokes cancel | One vocabulary: `CancellationDisposition` shared by `TaskCancellationReceipt` (`packages/maistro-core/src/maistro/tasks/queue.py`), `RunCancellationResponse` (`packages/maistro-server/src/maistro_server/api/schemas.py`, `disposition`/`stop_confirmed`/`cause`/`diagnosis`), and the Conductor cancel route payload (`packages/hive-conductor/backend/routes/dag_runs.py`). `require_run_mutation` (#1152/#2466) gates both server and Conductor cancel routes before `cancel_run_receipt`. Tests: `packages/maistro-server/tests/api/test_cancellation_receipts_1242.py` (4 passed), `packages/hive-conductor/backend/tests/test_dag_run_cancel_route.py` + `test_dag_run_cancel_authorization.py` + `test_chat_launched_dag_cancel.py` + `test_canonical_run_inspection.py` (51 passed), `test_task_workspace_scope.py` (13 passed). |
| Regression forces the old false-success answer to fail; integration on actual PG two workers and a real bounded provider task | Failing-before: at PR #2496's merge base `c810c956785b`, `runs/cancellation.py` does not exist, `runs/service.py` has no `cancel_run_receipt`, `tasks/queue.py` has no `cancel_receipt`, and `api/schemas.py` has no `disposition` — the `*1242*` suites cannot collect there, and the pre-fix task route answered `cancelled: true` with no physical qualifier. Passing-after: all suites below at `4f2ea7c4a4ea`. Integration is the real PG two-process suite above (bounded provider task, second OS process). |

## Executed commands and outcomes

- `uv run pytest packages/maistro-core/tests/runs/test_cancellation_receipt_1242.py
  packages/maistro-core/tests/tasks/test_cancel_receipt_1242.py
  packages/maistro-core/tests/tasks/test_runner_cancellation_receipt.py -q`
  → **27 passed**.
- `uv run pytest packages/maistro-server/tests/api/test_cancellation_receipts_1242.py -q`
  → **4 passed**.
- Conductor cancel set (route, authorization, chat-launched, inspection)
  → **51 passed**; `test_task_workspace_scope.py` → **13 passed**;
  `test_runs_api.py` + `test_tasks.py` → **42 passed**.
- `uv run pytest packages/maistro-core/tests/runs -q` → **1692 passed, 418
  skipped** (PG-gated) without DSN; with `MAISTRO_TEST_PG_DSN` →
  **2106 passed, 4 skipped** in 174 s.
- `uv run pytest packages/maistro-core/tests/tasks -q` → **833 passed,
  22 skipped**.
- `MAISTRO_TEST_PG_DSN=… uv run pytest
  packages/maistro-core/tests/runs/test_pg_two_worker_cancellation_1242.py -v`
  → **3 passed** (no skips), names above.
- `uv run ruff check .` → all checks passed; `uv run ruff format --check .`
  → 7555 files already formatted.
- CI-exact `uv run mypy --strict packages/maistro-core/src` → **Success: no
  issues found in 863 source files** (after `--all-extras` + maistro-evolve
  install; with base deps only it fails on the missing `maistro_bootstrap.cli`
  import, an environment gap, not code).
- `uv run python scripts/check-doc-links.py` → 0 broken links.
- `python scripts/check-suite-inventory.py` → ok: 21 suites match the
  recorded inventory (no test-count change in this lane, so no inventory-note
  delta is required; the #2496 notes under `docs/testing/inventory-notes/`
  carry the `*1242*` deltas and were not rewritten).
- `uv run python scripts/check-api-route-contracts.py` → OK (312 handlers,
  15 audited routes, 0 canned).
- Ratchet gates (`check-execution-lifecycles.py`, `check-wiring-reads.py`,
  `check-foreign-harness-egress.py`) re-run with `RATCHET_BASE_REV=origin/develop`
  once this file is tracked; a clean tree at base==HEAD is refused by design
  (`scripts/ratchet_provenance.py::_refuse_self_reference`).

## Preserved-by-contract observations

- `test_cancel_run_probes_attempts_when_no_local_owner_exists` still asserts
  Run `CANCELLED` while the Attempt stays `RUNNING`. That is the logical
  fence the contract explicitly preserves (`cancel_run` docstring directs
  callers to `cancel_run_receipt` for physical truth); the false part —
  public responses reading the fence as a physical stop — is what #2496
  removed from the task, Run and Conductor surfaces.

## Residuals

- Hosted required CI and integration acceptance on the branch head are
  separate gates and are not proven here.
- The two-worker suite is skipped without `MAISTRO_TEST_PG_DSN`; CI's
  PostgreSQL leg must keep naming a migrated DSN for the deepest criterion
  to stay exercised.
- The lane's job directory contained no `check-*.log` driver outputs; the
  checks above were executed directly instead.
