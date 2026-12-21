<<<<<<< HEAD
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
||||||| 0857318467
=======
# Attempt retrospective — lane L2966 (issue #2966, slice m8-emerging-directions-disposition)

## What I tried
- Parsed `dispatch-context.json` (job 65eed714...): issue body, parent epic #878, prior retro. Prior attempt (ba7beb7e...) died on a provider 429 before any work — started fresh.
- Recovered the retired slice ledger (`docs/planning/epic-878-slices.json`, removed in 72cb96dd27/#3092) from git history to fix the slice's scope prose.
- Assessed all seven family notes (906–912): 906/907/912 already carried per-direction terminal dispositions; 908/909/911 had only epic-level WATCH; 910 had leaves "to be opened".
- Added per-direction disposition tables to 908 (A–H), 909 (A–I), 911 (A–H), per-leaf table to 910 (7 leaves) — each WATCH with reason + next required evidence, grounded in the note's own recorded seams/probes; rewrote each epic-level Disposition paragraph to reference the table.
- Updated `docs/research/README.md` index labels (908/909 → `WATCH (per direction)`, 910 → `WATCH (per leaf)`, 911 → `WATCH (per family)`).
- Added `tests/test_m8_emerging_direction_dispositions.py` (15 cases: per-note candidate/disposition cross-checks, README index-label pins, README summary-count check) + inventory note `docs/testing/inventory-notes/2966-m8-emerging-directions-dispositions.md` (+15, recorded via `check-suite-inventory.py --update`).

## What worked
- All validation green: `pytest tests/test_m8_emerging_direction_dispositions.py` 15/15; `check-suite-inventory.py --suite tests/` ok (7632); `check-doc-links.py` 0 broken; `ruff check .` / `ruff format --check .` clean; `tests/test_branch_policy.py` 12/12.
- Regression value proven: the new test run against HEAD's docs fails 8/15 (the four undispositioned notes + stale index labels); a 910 row-deletion mutation is caught loudly.

## What didn't
- No `check-*.log` files exist in the job directory (prompt's verifier claim unverifiable; recorded, not guessed).
- First 910 disposition table had a 3-column separator under a 2-column header — caught by self-audit and fixed before commit.

## What might work next
- Slice 6 (`m8-milestone-reconciliation-closeout`) can now consume per-direction dispositions for M8-G..M8-M directly from the notes' tables.
- Supervisor may open GitHub leaf issues for 910's seven leaves; the note's Record section says opening leaves remains future work, so no doc change needed first.
- #905 (M8-F, still `WATCH (epic)`) belongs to slice 3 (`m8-routing-inference-closeout`), deliberately untouched here.
>>>>>>> eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa
