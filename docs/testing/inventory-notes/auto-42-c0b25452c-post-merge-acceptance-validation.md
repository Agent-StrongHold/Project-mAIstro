# auto-42 round: issue #42 acceptance validation after develop sync at c0b25452c

Lane L42 implement/verify round at the assigned head `c0b25452c41a` (branch
`auto-42`; merge `c0b25452c` brought `origin/develop` `656ef384e` into the
branch cleanly — `origin/develop` is an ancestor of HEAD, worktree clean).
**No tests added or removed**: the note carries no `inventory-delta` key; the
gate reads an absent key as zero movement (`scripts/check-suite-inventory.py`
reports 21 suites matching, 38,752 identities). No production file was edited.

This round resolves the previous round's BLOCKED disposition: the #1242
receipt contract, #1621 server activation and #2496 two-worker PG proof that
the previous note found "only on develop" are now **in this branch** via the
synced develop merge, and the real-PostgreSQL traces the previous note could
not run were executed here at this exact head.

## Executed validation (all commands real, this worktree, this head)

| Command | Result |
| --- | --- |
| `uv sync --locked --extra dev` (develop merge added workspace members) | venv re-synced; `gallery_weather_connector` importable |
| `uv run alembic upgrade head` (`DATABASE_URL` → `auto-42-lane-pg`, pgvector/pgvector:pg18 at 127.0.0.1:18421) | `060 → 075`, single head `075` |
| `uv run pytest packages/maistro-core/tests/runs -q` with `MAISTRO_TEST_PG_DSN` | **2106 passed, 4 skipped** — skips are the same legitimately-inapplicable conformance legs as prior rounds (archive payload-loss on a store that cannot lose payloads; in-memory retention health probe; continuation-store probes) |
| `uv run pytest packages/maistro-core/tests/runs/test_pg_two_worker_cancellation_1242.py -v` with real PG | **3 passed** — cross-OS-process proof: child process owns the Attempt and runs a real bounded provider; parent cancels and must report `STOP_PENDING` (`fenced=True`, `stop_confirmed=False`, owner named in diagnosis) while `owner.poll() is None`; the owner's late success is **refused** (`outcome == "refused"`, Attempt ends `CANCELLED`, Run stays `CANCELLED`); SIGKILL owner → lease reclaim settles terminally and the receipt stays `UNCERTAIN` with the expiry-only diagnosis; only after the owner itself joins the stop does a restarted receipt upgrade to `STOP_CONFIRMED`; restart durability test green |
| `uv run pytest packages/maistro-core/tests/runs/test_pg_spine_crash_windows.py test_interrupted_reclaim_characterization.py test_interrupted_reclaim_rediscovery.py test_pg_recovery_disposition_events.py test_pg_recovered_attempt_disposition.py test_reclaim_expired_attempt_exact_id.py test_recover_orphaned_attempt.py test_recover_leaseless_orphaned_attempt.py test_reclaim_attempt_lease_construction.py test_reconciler_recovered_provenance.py test_pg_store_internals.py -q` with real PG | **148 passed** (#232 R1 characterization + reclaim/recovery disposition machinery) |
| Focused SQLite: `test_cancellation_receipt_1242.py test_service.py test_execution_fencing.py test_execution_is_correlated.py graph/durable_runs/test_ambiguous_effect_replay_guard.py test_chat_attempt_recovery.py test_crash_window_invariants.py` | 58 passed |
| `uv run pytest packages/maistro-core/tests/capabilities -q` with real PG | 885 passed, 1 skip |
| `uv run pytest packages/maistro-core/tests/graph -q` with real PG | 2560 passed, 1 skip, 4 xfail — the xfails are documented supersessions with citations (#1861/#1942 claim-protocol/quiet-period guard, #2144), not silent failures |
| Task receipt suites: `tasks/test_cancel_receipt_1242.py test_receipt_durability.py test_runner_cancellation_receipt.py test_runner_run_refusal.py test_idempotency.py test_queue_persistence.py` | 124 passed — queued cancel confirms no physical try existed; in-flight cancel under a remote lease is *not* a stop; second replica settles on run-spine evidence; unevidenced refusal reports the actual winner; shutdown drain never claims a user stop |
| `uv run pytest packages/maistro-server/tests -k "cancel or receipt or run" -q` with real PG | 138 passed |
| `uv run ruff check .` / `uv run ruff format --check .` | pass / pass |
| `uv run mypy packages/maistro-core/src ... packages/maistro-ext-sdk/src` | Success, 979 source files |
| `uv run python scripts/check-execution-lifecycles.py` | OK: 19 work-state vocabularies, all classified (3 CANONICAL, 6 CONVERGE, 8 DOMAIN, 2 PROJECTION) |
| `uv run python scripts/check-backlog-consistency.py` | OK (167 items) |
| `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run python scripts/check-suite-inventory.py` | ok: 21 suites match the recorded inventory, 38,752 unique identities, no duplicate evidence |

## Acceptance disposition for issue #42 at c0b25452c

| Criterion | Evidence |
| --- | --- |
| Every shipped product physical dispatch persists Run→NodeRun→Attempt before work, one canonical Invocation | Runs battery green incl. real PG (2106); capabilities/Invocation battery green (885); task, chat and Graph entry paths green in-tree. Cross-product (Canvas/Conductor) strict proof is #459's named CI suite — absent from this tree, external residual (below). |
| Retry/replay gives new ordinal Attempt; ambiguous non-idempotent effects refused | `test_execution_is_correlated.py` + `graph/durable_runs/test_ambiguous_effect_replay_guard.py` green (#1194 contract); full graph battery green incl. real PG. |
| Real PG worker killed before/after physical dispatch; Attempt commit and projection converge on another process with fencing | **Now executed at this exact head**: `test_pg_two_worker_cancellation_1242.py` (3 passed, real subprocess + real PG, SIGKILL leg) + crash-window/reclaim/recovery suites (148 passed, real PG migrated to head `075`). The exact-SHA *CI* trace remains a CI-side artifact no implement lane can mint. |
| Cancel queued and locally active work stops physical execution; remote owner yields requested/uncertain vs confirmed receipts and reconciles durable truth | Receipt contract `maistro.runs.cancellation` (`STOP_CONFIRMED`/`STOP_PENDING`/`UNCERTAIN` with diagnosis) executed green from four angles: runs receipts (16-test suite), task receipts (124), two-worker PG proof (3), server API (`cancel_run_receipt` wired at `packages/maistro-server/src/maistro_server/api/runs.py:151` with task-queue settlement, 138 server tests). `test_service.py::test_cancel_run_probes_attempts_when_no_local_owner_exists` asserts exactly the documented fence-without-proof state (Run `CANCELLED`, remote Attempt still `RUNNING`) — the correct `STOP_PENDING` fact pattern #1242 reopened for, not a regression. |
| Lease expiry/reclaim, cancellation/completion race, deadline, stale-token loser, process restart never publish a losing logical success | Fencing + crash-window + fence-refuses-late-success + restart-durability + drain/shutdown suites all green incl. real PG. |
| #232/#1242 closed with tests and no conflicting scopes, event/Invocation/receipt identity; strict #459 live scenario | In-tree portions **verified**: tests exist and pass (above); receipt vocabulary is single-source (`packages/maistro-core/src/maistro/runs/cancellation.py`; consumers are the runs service and the task queue; the server delegates) — no conflicting scopes. Remaining portion is **GitHub/CI state**: #232 and #1242 were open (reopened) in the 2026-12-02 dispatch snapshot, and #459's strict no-abstention parity suite + named CI job does not exist in this tree. Issue closure and CI job creation are outside an implement lane's permissions (campaign hard prohibitions). |

## Residual risk / next step

Everything locally provable at this head is proven green, on real PostgreSQL
(migrated `060→075`) as well as SQLite. What remains for issue #42 closure is
integrator/reviewer authority, not branch work: (1) close #232/#1242 once
their owners accept the in-tree proof; (2) land #459's strict-mode
cross-product parity suite as a named CI job; (3) mint the CI run IDs for the
exact-SHA closure gate. Until those land, the AC row citing child closure
stays externally gated, exactly as the closure-gate language anticipates
("Child closure alone does not discharge this parent" — and conversely, parent
closure waits on child/CI evidence).

Verdict: **NEEDS-DEEP-REVIEW** — branch content validated at exact head with
real-PG physical traces; the unproven acceptance remainder is GitHub/CI-state
authority, not repairable code in this tree.
