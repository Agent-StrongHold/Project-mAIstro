# ATTEMPT RETRO — lane L2936 (epic #20, Slice D5: explicit deferrals + final disposition)

## What I tried

- Froze scope to Slice 5 (`epic-20-d5-product-truth-semantics`, #2936): the retired plan's
  scope text (`git show 72cb96dd27^:docs/planning/epic-20-slices.md`) — deferral log, #96/#440
  truth, stale `#346`/`#347` and `#492` wording in `KNOWN-GAPS.md`, final #20 disposition.
- Re-derived state instead of trusting it: read 69 issues + 9 PRs with `gh issue/pr view`
  (capture 2026-12-20T11:13:24Z, read-only); grepped the tree for every KNOWN-GAPS claim.
- Found seven KNOWN-GAPS/release-notes claims the tree contradicts (not just the two the plan
  named): timezone column shipped (PR #266), resilience primitives wired (PR #2330),
  `PgCanvasStore` bound by the shipped lifespan (#851, so "503 in the shipped configuration"
  is false), "#286 lane" closed, "F3 (#302)" is an RSI issue, "#82/#103" closed, #325 decided.
- Wrote `docs/planning/epic-20-m3-b-disposition.md`: §1 disposition (#20 stays open; #93/#94/
  #95/#773 open, 16 closed, nested 4 closed), §2 deferral log D1–D20 (owner/target/evidence),
  §3 repairs, §4 extension rules, §5 verified references.
- Repaired `KNOWN-GAPS.md` (15 entries), `SECURITY.md`'s two `(#346)` owner cites, `docs/README.md`.
- Added `tests/test_epic_20_disposition_references.py` (12 node IDs) + inventory note (+12).
- Validation: ruff check/format clean; `check-doc-links` 0 broken; backlog, retired-guidance,
  security-inventory, release-consistency, shipped-surface-truth, adr-index, adr-status-language,
  durable-table-inventory, direct_effects, design-model-egress gates OK; suite inventory 7629=7629.
- Anchors: hive `test_version_negotiation/test_entra_*/test_degraded_mode_surface/
  test_canvas_model_egress/test_scheduler` 179 passed; core `test_llm_gateway_resilience_connect/
  test_node/test_retry_policy/test_exposure_mode/test_write_authority_conformance/api_versioning`
  178 passed; with a dedicated `pgvector/pgvector:pg18` (port 15936, `alembic upgrade head` → 080):
  `test_canvas_supported_path` 10 passed, task-restart/cross-replica/conformance 45 passed,
  0 PG skips; root README/doc gate tests 171 passed. Container removed afterwards.

## What worked

- Reading GitHub read-only per issue was cheap and decisive: it exposed that tracker #7 is
  OPEN again (the retired plan said closed) and that #93/#94/#95/#773 are reopened, which sets
  the disposition to "stays open" rather than the plan's "close when proof passes".
- The reference test fails for the right reasons: 14 defects on the pre-repair `KNOWN-GAPS.md`
  (`git show HEAD:KNOWN-GAPS.md`), and `cited but not in the verified-reference table: ['#1046']`
  / `cited paths that do not exist: [.../graph/n0de.py]` on a mutated copy of the doc.
- `check-suite-inventory.py --suite tests` ran locally in 13 s, so the `tests/: +12` note is
  measured, not hand-waved.

## What didn't

- Slices #2932–#2935 had landed nothing, so §2 was seeded from my own re-proof; append-only (§4).
- No `check-*.log` verifier files exist in the job directory; ran the battery directly.
- Playwright e2e specs (`degraded-mode.spec.ts`, `design-studio-truthfulness.spec.ts`) were
  verified present on tree, not executed in a browser stack — that deployed-stack proof is
  itself the deferred residual (D5), not something this docs lane can discharge.
- Left untouched on purpose: `ADR-082126-f69c`'s stale "timezone column: Not yet" row (ADR
  edit outside the slice; recorded in KNOWN-GAPS + D7), `SECURITY.md:35` and `README.md:208`
  `(#346)`/`(#347)` tokens on skill-scanning claims (outside the three controls; flagged in §3).

## What might work next

- Owner review of D1–D20: eleven rows are "Unassigned under #449" because their cited owner
  issues closed (#91/#1690, #97, #63/#668, #333 chain, #82/#103, #492, #1195/#55, #325); each
  needs a dedicated issue filed before its KNOWN-GAPS entry can close.
- When #2932–#2935 land, append their residuals as D21+ and add new refs to §5 in the same
  commit (the test enforces both).
- A one-line ADR follow-up: flip ADR-082126-f69c's timezone row to "Shipped (PR #266)".
- Verify the skill-tier/skill-scan claims behind `SECURITY.md:35` and `README.md:208` before
  repairing their `#346`/`#347` tokens the same way.


---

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


# Attempt retrospective — L2704 repair (job a0910be8f33a4260ba87a053e42a1747)

## What I tried
- Diagnosed the preserved block: an interrupted develop-sync merge of the epic-22 lane commit (444e6f4a5d) sat mid-conflict on the shared retrospective file; the prior gitleaks repair (ddd2fe9313, fingerprint for commit 1fbb7d28d3) was already committed.
- Resolved the retrospective conflict to this lane's version, completed the merge, then merged origin/develop tip 321354779f (declared base, #2785) — the second merge re-conflicted on the same shared retro file and was resolved the same way (git-show redirect, no restore/clean).
- Re-ran the driver battery plus gates with CI's exact arguments: ruff check and format, the gitleaks PR-range arm (321354779f..HEAD), the protected-branch full-history arm, the M7 commercial-boundary fitness suite (6 passed), doc-links, adr-index, backlog consistency (167 items), the vulture ledger with the CI scan arguments (1196 identities exact), and suite inventory (21 suites).
- Verified the branch's net diff vs develop is exactly three non-code files (ignore entry, shared retro, epic-2704 decision-gate table) and that product code is byte-identical to the measured head 98ed831603, so the table's AST counts stay valid.

## What worked
- Both sync merges completed; tree clean; origin/develop tip is now an ancestor of HEAD (364ff7309b).
- PR-range gitleaks arm: "no leaks found", exit 0 — the named SAST / Gitleaks failure is repaired; the bandit/semgrep aggregator has zero Python delta vs develop to scan.
- Fitness suite 6 passed at the synced head; all five check scripts exited 0.

## What didn't
- The full-history (--all) arm reports 3 leaks from commits 97e31c6268 and 6b7877a8f7 — but both are confined to the unmerged auto-1143 and m1-1176-b1 lane branches (not reachable from HEAD or develop; files at HEAD are clean). This is the rebase SHA-drift the ignore file's own header documents; the dispositions belong to those lanes, not this PR's range.
- D1–D4 decision ratification and native GitHub hierarchy reconciliation remain owner actions outside worker authority, so epic #2704 stays open at the epic level.

## What might work next
- Supervisor: re-run CI on the repaired head to confirm SAST / Gitleaks and the SAST aggregator go green; PR mergeability restored by the develop sync.
- Maintainainers of auto-1143 and m1-1176-b1: refresh their rebase-drifted fingerprints in the shared ignore file (or merge), else develop's full-history push arm keeps reporting their 3 findings.
- Downstream M7 work (B1 progressive conversion) stays gated on D1/D4 ratification and #1248 reconciliation.

---


# Attempt retrospective — lane L3115 (epic #3115 decomposition)

## What I tried
- Inspected job dir `/home/dev/maistro/jobs/773b50dc6c01400b99f3a65ad64ae641`: no `check-*.log` files exist (prior attempt died on a gemini provider 400 before any checks; prior `result.json` shows `checks: []`).
- Parsed `dispatch-context.json` (37 sources): epic #3115 body/ACs, sub-issues #3123/#3124/#3125, refs #3114/#62/#53/#459/#3113.
- Grounded every slice in code at head 0857318467: `canonical_store.py` (list_hitl_due 1271-1311, `_CANDIDATE_PAGES` L86, `TERMINAL_SETTLE_QUIET_PERIOD` L82, generic diagnostic 770-775, `terminal_recovery_event` 813-822), `fair_scan.py`, `continuation.py`, `recovery.py`, `attempt_executor.py`, ADR-081226-7248, shipped reachability in `hive-conductor/backend/routes/hitl.py:728`.
- Wrote the two contracted deliverables only: `docs/planning/epic-3115-slices.md` + `docs/planning/epic-3115-slices.json` (5 slices; existing #3123/#3124/#3125 mapped as reconciles-with owners, plus evidence and closeout slices for epic ACs 2 and 3). No product code touched.
- Validation: JSON contract check (5 items, exact `{"slug","title","p"}` keys, kebab slugs, P0-P3), line-anchor grep verification, `uv run python scripts/check-doc-links.py` (900 md files, 0 broken links).

## What worked
- One-shot context extraction from the cached dispatch JSON made zero GitHub API calls necessary.
- The head already contains partial fixes (`_CANDIDATE_PAGES`, quiet period, fair_scan), so slices are framed as proof-first, matching each sub-issue's "required skipped cases cannot establish completion" language.
- `check-doc-links.py` passed both before and after citation fixes.

## What didn't
- The prompt's "check-*.log files" do not exist for this lane — nothing to reproduce; recorded instead of guessing scanner findings.
- Issue line refs point at develop `0c2de7f5`; two of my first-pass citations were off by ~12 lines and were corrected against the head file.

## What might work next
- Supervisor: seed the 5 JSON slices into the backlog, then reconcile each against its existing GitHub owner (#3123/#3124/#3125) per `epic-3115-slices.md` §2 to avoid duplicate issues.
- Implementation lanes: start with slice 1 (`epic-3115-fair-deadline-progress`) and slice 2 in parallel; reuse `fair_scan.py` and #459's PG harness rather than new fixtures.
