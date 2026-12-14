# Attempt retro — #2882 Workshop Agent delegable principal (lane L2882)

## What I tried
- Salvaged the prior attempt's uncommitted work (agent_delegation package, alembic 077, RunStoreBoundary admission seam, executor kwargs, migration-test head bumps, durable-table ledger row) — backed up to `/home/dev/maistro/jobs/7dcc3186ec364e2d8d785b8d4353b818/incoming-2882-salvage.patch`, then validated rather than rewrote.
- Fixed a real bug in the salvaged test `_PauseOnceNode` (test_workshop_agent_delegation.py): it returned `NodeResult(status="paused")` with `metadata={"pause_reason", "resume_at"}` — wrong key and nested. `_requires_continuation_redispatch` (attempt_executor.py:494) reads metadata key `paused_reason` and top-level `result.resume_at`, so resumption never re-dispatched and `resume_durable_graph` left the run WAITING. Rewrote the node to emit `paused_reason=PAUSE_AWAITING_HARNESS` + top-level `resume_at`.
- Fixed the stale fake in test_recovery_wakeup.py `_record`: `run=SimpleNamespace(status=...)` lacked `provenance`, so `_enforce_resumption_authority` raised AttributeError that recovery's per-candidate isolation swallowed, masking the store outage the test asserts (`DID NOT RAISE RecoveryInfrastructureError`). Added `provenance={}` to match the canonical Run model.
- Recorded the suite-inventory delta (+36, `packages/maistro-core/tests`) in `docs/testing/inventory-notes/auto-2882-2882-workshop-agent-delegable-principal-fc61.md` with prose.
- Ran the full battery: ruff check/format, mypy (1051 files), targeted pytest (delegation conformance ×3 stores incl. PG via `maistro-2882-pg` on :5482 with `MAISTRO_REQUIRE_PG_LEGS=1`; alembic upgrade head; tests/migrations with `MAISTRO_TEST_DATABASE_URL`; durable_runs 963; runs+workspaces 2218), durable-table-inventory, suite-inventory, vulture (CI argv, exit 0), radon (124→124), principal-identity, agent-store-writes, contract-markers, owned-store-access, security-inventory, reachability, cross-package-imports, promotion-surface, direct-effects, compliance.

## What worked
- The salvaged implementation itself: all 36 conformance node IDs pass on memory+SQLite+PostgreSQL; the admission seam, fail-closed refusals, revocation/resumption fence, audit envelopes, workspace isolation and task-service-principal refusal all hold with zero Run rows on refusal.
- `maistro-2882-pg` (pgvector:pg18 on 127.0.0.1:5482) was already up from a prior lane; `DATABASE_URL` + `MAISTRO_TEST_DATABASE_URL=postgresql://maistro:maistro@127.0.0.1:5482/maistro_test` ran migrations 001→077 and the full migration chain suite (31 passed, 175s).
- Every quality gate exits 0 with CI's own argv; mypy clean.

## What didn't
- `uv run alembic upgrade head` fails without `DATABASE_URL` (config requires it, not `MAISTRO_TEST_PG_DSN`) — env-var contract difference, worked around by setting both.
- The two test bugs above (salvage was never executed by its author; first run failed `test_revocation_keeps_admitted_run_intact_but_blocks_resumption[memory]` with `assert <RunStatus.WAITING: 'waiting'> is <RunStatus.COMPLETED: 'completed'>` and then `test_global_run_store_failure_aborts_the_due_tick` with `DID NOT RAISE RecoveryInfrastructureError`).

## What might work next
- Wire a `grant_store` into `maistro_server/main.py:772`'s `RunStoreBoundary` (and hive-conductor's three construction sites) when #2870 consumes this slice — the boundary currently refuses delegated admission ("no grant store configured") until a consumer wires the store, which is the intended fail-closed default for this authority-only slice.
- Recovery's due-tick (`_resume_due_candidate`) passes no boundary, so delegated candidates are refused and isolated per-candidate (fail-closed); a later slice may wire the grant store into the recovery sweep if unattended resumption should proceed without a caller.
- Branch is intentionally 2 commits behind origin/develop (lane pinned head c8580af); a develop sync/merge is the supervisor's call, not this attempt's.
