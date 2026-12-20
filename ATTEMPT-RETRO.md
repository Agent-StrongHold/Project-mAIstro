# Attempt retrospective — lane L2952 (issue #2952, slice rsi-canonical-work-consumer)

## What I tried
- Parsed `dispatch-context.json` (job 493a0359...): issue body, 13 comments (all automation noise), parent epic #552, #50/#98/#102/#804/#41/#3088 bodies. Prior 5 attempts all died on provider errors before any work; worktree was clean at 0857318.
- Read the existing integration: `maistro_rsi/work_source.py`, `canonical_wiring.py`, `canonical_provenance.py`, the four named evidence suites, spine fencing (`StaleExecutionFence`, `reclaim_expired_attempt`, `renew_lease`) and backlog claim/lease APIs.
- Identified the remaining delta from the issue's evidence line: production-composed restart/fencing checks on the durable profile (existing coverage was in-memory).
- Added 12 tests across the four suites: durable restart idempotency + duplicate-delivery refusal (`test_canonical_wiring.py`), `SqliteRunStore` fencing — non-holder refusal, lease-loss reclaim fencing, renewal fence, receipt-token pin (`test_canonical_provenance.py`), `SqliteBacklogStore` claim fencing — duplicate delivery, lapsed-lease takeover + stale-closure refusal, Goal-linkage immutability, wrong-Workspace refusal (`test_work_source.py`), full-wiring autorun restart composition (`test_canonical_convergence_wiring.py`).
- Added `docs/testing/inventory-notes/2952-rsi-canonical-restart-fencing.md` (+12).
- Validation: `pytest` 4 suites (72 passed), full RSI suite (1975 passed/4 skipped), `ruff check .`, `ruff format --check .` clean, `check-suite-inventory.py --suite packages/maistro-rsi/tests` ok.
- Mutation probe: monkeypatched `find_cycle` to return None — restart readmission then mints a duplicate Run, proving the restart test pins real behavior (no source files mutated).

## What worked
- All new tests pass on first composition after two small fixes (`list_node_runs` takes run_id; `B017` → typed `InvalidLifecycleTransition` assertions).
- The durable wiring (`wire_canonical_rsi(state_db=...)`) composes cleanly with `run_autonomous` — the driver-level restart test exercises the real production path.
- Suite inventory math reconciled exactly: baseline 1906 + outstanding 61 + my 12 = 1979 collected.

## What didn't
- No `check-*.log` files exist in the job directory (manifest `checks: []`): the prompt's verifier claim was unverifiable; recorded, not guessed.
- `docs/planning/epic-552-slices.json` (issue's ledger pointer) does not exist on `origin/develop` — "not found; skipped".
- The "governed Invocations, canonical Events" sub-clause of acceptance 1 is not separately wired/tested for RSI model calls here; carried by canonical Runtime execution + the `context_factory` seam + Warden-governed gateway boundary, with full invocation governance owned by the containment issues (#305/#309/#114).

## What might work next
- If a reviewer reads acceptance 1's Invocation/Events clause strictly, wire an Invocation-emitting `context_factory` into the RSI gateway path and test it on the durable profile (small, follow-up slice).
- Concurrent duplicate admission (two campaigns admitting the same cycle id simultaneously) is read-then-create on the store; a claim-based atomic admission seam would close the theoretical race — out of this slice's restart scope, worth an issue.
- Slice is self-contained: no production source changed, so no quality-ledger/mutation-gate work is needed.
