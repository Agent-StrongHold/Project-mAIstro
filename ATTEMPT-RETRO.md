# Historical attempt retrospectives

### Historical record from supplied develop base (preserved during sync)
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



### Historical record from commerce branch (preserved during sync)
# Attempt retrospective — L2704 repair (job a0910be8f33a4260ba87a053e42a1747)

Preserved records from commerce #2864, lane L2966 (issue #2966), and #2830 develop-sync repair round 2 (job f140acd9eff64544899572773dbb308f).
## What I tried

### Historical record from commerce branch
### Commerce #2864
- Froze scope to issue #2864, its supplied dispatch snapshot/check-0.log through check-4.log, and exact-debt-ledger repair; made no GitHub calls.
- Found a pending merge of the supplied develop base eebe672ba4ef with only ATTEMPT-RETRO.md conflicted. Retained all staged develop changes unchanged.
- Preserved incoming unstaged/staged diffs at ../incoming-2864.patch and ../incoming-2864-index.patch and all three retrospective stages at ../incoming-2864-retro-{base,ours,theirs}.md.
- Read accepted ADR-032 and ADR-121326-2861, commerce orchestration, and existing inventory evidence. Resolved this retrospective to the current attempt without changing product code or ledgers.
- Completed the pending supplied-base merge in commit 55542537fb; only ATTEMPT-RETRO.md required conflict resolution. No new tests or inventory changes were authored.
- Ran `uv run ruff check .`, `uv run ruff format --check .`, `uv run pytest packages/commerce/tests -x -q`, and `uv run python scripts/check-suite-inventory.py --suite packages/commerce/tests`.
- Ran CI's three exact-debt-ledger commands with RATCHET_BASE_REV=origin/develop: check-ratchet-provenance.py, check-shipped-surface-truth.py --require-clean, and check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'; also reran check-execution-lifecycles.py with that base.
### Lane L2966
- Parsed `dispatch-context.json` (job 65eed714...): issue body, parent epic #878, prior retro. Prior attempt (ba7beb7e...) died on a provider 429 before any work — started fresh.
- Recovered the retired slice ledger (`docs/planning/epic-878-slices.json`, removed in 72cb96dd27/#3092) from git history to fix the slice's scope prose.
- Assessed all seven family notes (906–912): 906/907/912 already carried per-direction terminal dispositions; 908/909/911 had only epic-level WATCH; 910 had leaves "to be opened".
- Added per-direction disposition tables to 908 (A–H), 909 (A–I), 911 (A–H), per-leaf table to 910 (7 leaves) — each WATCH with reason + next required evidence, grounded in the note's own recorded seams/probes; rewrote each epic-level Disposition paragraph to reference the table.
- Updated `docs/research/README.md` index labels (908/909 → `WATCH (per direction)`, 910 → `WATCH (per leaf)`, 911 → `WATCH (per family)`).
- Added `tests/test_m8_emerging_direction_dispositions.py` (15 cases: per-note candidate/disposition cross-checks, README index-label pins, README summary-count check) + inventory note `docs/testing/inventory-notes/2966-m8-emerging-directions-dispositions.md` (+15, recorded via `check-suite-inventory.py --update`).
### RSI #2830
- Found the lane mid-merge: an interrupted `git merge` of 204e5e01d3 with 3 unmerged paths. Resolved in place: ATTEMPT-RETRO.md (lane retro primary, develop retros as labeled appendices), `packages/maistro-rsi/tests/test_gateway.py` (union: kept our reasoning-split test AND develop's mutation-contract test, adapting only its transport seam to the governed `execute_model_chat`/`shared_client` path), `quality/direct-effect-call-sites.json` (regenerated via `check_direct_effects.py --update`; rebuilt from stages 2/3 first because the working-tree copy was partially hand-edited). Committed as bbadafce05.
- Merged origin/develop eebe672ba4 on top (only ATTEMPT-RETRO.md conflicted; L2966 retro appended). Committed as 1dbf4ea861.
- Verified the quality-ledger multiset warning: vulture rows identical to develop (13/13, multiset compare); direct-effects −3 rows are exactly the eliminated maistro-rsi raw-HTTP rows; model-egress diff is our 3 rsi module removals + develop's builder moves.
- Ran the full battery: ruff check/format, CI-exact mypy, maistro-rsi, root tests/, hive backend, exact-debt-ledger trio (CI argv), model-egress, direct-effects, suite-inventory, merge-markers, doc-links, cross-package-imports.
- Root tests/ caught a real staleness: `capture_baseline_provenance` — merged tree has 1694 production modules (our `pack_proposal.py`) vs recorded 1693; re-derived via `scripts/capture-baseline-provenance.py --mode capture` (committed a0403783e1).

### Historical record from supplied develop base
- Diagnosed the preserved block: an interrupted develop-sync merge of the epic-22 lane commit (444e6f4a5d) sat mid-conflict on the shared retrospective file; the prior gitleaks repair (ddd2fe9313, fingerprint for commit 1fbb7d28d3) was already committed.
- Resolved the retrospective conflict to this lane's version, completed the merge, then merged origin/develop tip 321354779f (declared base, #2785) — the second merge re-conflicted on the same shared retro file and was resolved the same way (git-show redirect, no restore/clean).
- Re-ran the driver battery plus gates with CI's exact arguments: ruff check and format, the gitleaks PR-range arm (321354779f..HEAD), the protected-branch full-history arm, the M7 commercial-boundary fitness suite (6 passed), doc-links, adr-index, backlog consistency (167 items), the vulture ledger with the CI scan arguments (1196 identities exact), and suite inventory (21 suites).
- Verified the branch's net diff vs develop is exactly three non-code files (ignore entry, shared retro, epic-2704 decision-gate table) and that product code is byte-identical to the measured head 98ed831603, so the table's AST counts stay valid.

## What worked

### Historical record from commerce branch
### Commerce #2864
- Fresh validation passed: ruff lint/format, 128 commerce tests, inventory (128 unique identities), and git diff --check. The unchanged incoming develop test also passed: `uv run pytest tests/test_m8_emerging_direction_dispositions.py -x -q` (15 tests).
- All three exact-debt-ledger commands passed after merge against resolved origin/develop=eebe672ba4ef; the named CI failure is not reproduced.
- Exact vulture scan passed: 1251 findings, unclassified: 0, commerce-unused-function: 0. No ledger amendment is justified by this evidence.
- Pending merge is explainable: MERGE_HEAD is the exact supplied develop base, containing issue #2966 documentation and tests, not a second implementation lane.
### Lane L2966
- All validation green: `pytest tests/test_m8_emerging_direction_dispositions.py` 15/15; `check-suite-inventory.py --suite tests/` ok (7632); `check-doc-links.py` 0 broken; `ruff check .` / `ruff format --check .` clean; `tests/test_branch_policy.py` 12/12.
- Regression value proven: the new test run against HEAD's docs fails 8/15 (the four undispositioned notes + stale index labels); a 910 row-deletion mutation is caught loudly.
### RSI #2830
- develop's mutation-contract tests caught a REAL regression our rewrite introduced: `gateway.py` read `completion_tokens` from `completion_tokens_details` instead of top-level `usage`, so `gateway_token_split` logged `output_tokens=-3` for reasoning=3/completion=10. Fixed in `packages/maistro-rsi/src/maistro_rsi/gateway.py` (one line); all 6 gateway tests now pass.
- Same for `test_free_router.py::test_free_router_mutation_contracts`: only the seam (`fr._post` → `fr._run_model_chat`) needed adapting; every mutant-killing assertion preserved. 24/24 pass.
- Merge-interaction audit via `comm` of the two per-side diffs: both-sides-changed files were only ATTEMPT-RETRO.md, test_gateway.py, test_free_router.py, test_intervention.py (clean union — full rsi suite green), and the two quality ledgers.
- Final green: ruff check + format clean; CI-exact mypy `Success: no issues found in 1279 source files`; maistro-rsi `2010 passed, 4 skipped`; root tests/ `7486 passed, 146 skipped`; hive backend `5682 passed, 126 skipped`; vulture `1256 reviewed -> 1256 findings` exit 0; ratchet-provenance/shipped-surface-truth exit 0; direct-effects 42 sites all dispositioned; model-egress OK; suite-inventory 21 suites match; no conflict markers; doc links resolve; cross-package imports ok.

### Historical record from supplied develop base
- Both sync merges completed; tree clean; origin/develop tip is now an ancestor of HEAD (364ff7309b).
- PR-range gitleaks arm: "no leaks found", exit 0 — the named SAST / Gitleaks failure is repaired; the bandit/semgrep aggregator has zero Python delta vs develop to scan.
- Fitness suite 6 passed at the synced head; all five check scripts exited 0.

## What didn't

### Historical record from commerce branch
### Commerce #2864
- `uv run python scripts/check-execution-lifecycles.py` failed: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- The lifecycle failure persists after the merge against trusted base eebe672ba4ef. ADR-032 section 7 prohibits candidate-only authorization; no lifecycle ledger/grant edit was made.
- Validation emitted pytest deprecation warnings; no test failures. Hosted CI and live external acceptance were not executed.
- Finalized BookMaker export acceptance by the live Lulu sandbox and widget server-side governed-action reauthorization remain UNVERIFIED; existing tests use generated PDFs/stubbed HTTP and widget metadata.
### Lane L2966
- No `check-*.log` files exist in the job directory (prompt's verifier claim unverifiable; recorded, not guessed).
- First 910 disposition table had a 3-column separator under a 2-column header — caught by self-audit and fixed before commit.
### RSI #2830
- The prior attempts died mid-merge (rate limit / worker error), leaving 3 unresolved paths and a hand-edited ledger copy — the working-tree `quality/direct-effect-call-sites.json` did not match either merge stage, so it had to be rebuilt from `:2:`/`:3:` before `--update` could run.
- AC1 (raw model HTTP) needed more than the ledger: the remaining `client.post` in `free_router.py` is OpenRouter admin/credential discovery (`_post`/`_get` via guarded `sync_client`), not model chat — documented here so no future round mistakes it for a violation.

### Historical record from supplied develop base
- The full-history (--all) arm reports 3 leaks from commits 97e31c6268 and 6b7877a8f7 — but both are confined to the unmerged auto-1143 and m1-1176-b1 lane branches (not reachable from HEAD or develop; files at HEAD are clean). This is the rebase SHA-drift the ignore file's own header documents; the dispositions belong to those lanes, not this PR's range.
- D1–D4 decision ratification and native GitHub hierarchy reconciliation remain owner actions outside worker authority, so epic #2704 stays open at the epic level.

## What might work next

### Historical record from commerce branch
### Commerce #2864
- Policy owner must land the OrderStatus classification/grant on trusted develop before rerunning the unchanged lifecycle gate.
- Supply a finalized BookMaker export and approved sandbox credentials; capture a real shell submission receipt without recording secrets.
- Implement or demonstrate widget actions through the existing governed server-side boundary with denied-action tests; metadata is insufficient evidence.
### Lane L2966
- Slice 6 (`m8-milestone-reconciliation-closeout`) can now consume per-direction dispositions for M8-G..M8-M directly from the notes' tables.
- Supervisor may open GitHub leaf issues for 910's seven leaves; the note's Record section says opening leaves remains future work, so no doc change needed first.
- #905 (M8-F, still `WATCH (epic)`) belongs to slice 3 (`m8-routing-inference-closeout`), deliberately untouched here.
### RSI #2830
- Re-enqueue PR #2842: merge-base with origin/develop is now eebe672ba4 (develop tip), tree clean at a0403783e1 + the retro commit; all locally-runnable gates are green. Remaining unproven locally as before: docker-build / hive-conductor-e2e / wheel-imports (integration-scope) and the hive frontend npm lint/build (branch carries zero frontend diffs; develop's own CI covers them).
- Owner walkthrough for the issue's "Evidence required" line (real operator-recorded activation contract) remains outstanding — 5th retro in a row; not manufacturable locally.
- Residual (unchanged): an operator hand-edit with no journal entry between an interruption and recovery is indistinguishable from corruption (pinned by `test_recovers_corrupted_target_and_new_target_partial_writes`); pack proposal sources stay deterministic proxies until the pack-contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout.

## Historical appendix — retro from origin/develop 204e5e01d3 (lane L3115, epic #3115 decomposition deliverable, job 773b50dc6c01400b99f3a65ad64ae641)
- Inspected job dir with no check-*.log files (prior attempt died on a gemini provider 400); parsed dispatch-context.json (37 sources).
- Wrote `docs/planning/epic-3115-slices.md` + `.json` (5 slices) only; no product code. check-doc-links.py clean.
- Grounded slices in `canonical_store.py` (list_hitl_due, `_CANDIDATE_PAGES`, `TERMINAL_SETTLE_QUIET_PERIOD`), fair_scan/continuation/recovery/attempt_executor, ADR-081226-7248.

## Historical appendix — retro from origin/develop eebe672ba4 (lane L2966, issue #2966 slice m8-emerging-directions-disposition)
- Drove M8-G..M8-M emerging-direction families to terminal dispositions (#2966); docs(research) commit landed on develop as eebe672ba4.

### Historical record from supplied develop base
- Supervisor: re-run CI on the repaired head to confirm SAST / Gitleaks and the SAST aggregator go green; PR mergeability restored by the develop sync.
- Maintainainers of auto-1143 and m1-1176-b1: refresh their rebase-drifted fingerprints in the shared ignore file (or merge), else develop's full-history push arm keeps reporting their 3 findings.
- Downstream M7 work (B1 progressive conversion) stays gated on D1/D4 ratification and #1248 reconciliation.
