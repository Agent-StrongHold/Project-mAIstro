# ATTEMPT-RETRO — #2888 repair round (lane auto-2888-2888-lightning-node-decision-1)

## What I tried

- Salvaged the preserved develop sync conflict: resolved `test_seed.py` (kept HEAD's #2888 slice-2 Lightning tests + develop's `test_curve_path_boundaries_...` verbatim; additive conflict), accepted develop's deletion of `ATTEMPT-RETRO.md`; committed merge `3501a43fcb` (parents 59ac575790 + 0857318467).
- Ran verifier failures' root cause to ground: all 5 check-*.log errors traced to the single conflicted `test_seed.py`.
- Ran the CI-exact battery: `uv sync --locked --all-extras`; ruff check/format; identity pytest; `scripts/check-suite-inventory.py`; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (no amendment needed — EXIT 0); `check-reachability.py`; `capture-baseline-provenance.py --mode verify`; `check-stale-baselines.py`; radon/workspace-retirement/principal-identity/contract-markers/reachability-dispositions/image-inventory/image-pins/workflow-inventory/execution-lifecycles/model-egress/backlog/wiring-reads/credential-authority/agent-store-writes/convergence-matrix/security-inventory/permission-matrix/route-permissions/enumerations/doc-links (all EXIT 0).
- Ran `check-ac-state.py --run-tests --ratchet` (EXIT 1) and `--run-tests --ratchet --mandate 0857318467` against real pgvector/pg18 Postgres on 127.0.0.1:5432 after `alembic upgrade head`.

- Parsed `dispatch-context.json` (job 65eed714...): issue body, parent epic #878, prior retro. Prior attempt (ba7beb7e...) died on a provider 429 before any work — started fresh.
- Recovered the retired slice ledger (`docs/planning/epic-878-slices.json`, removed in 72cb96dd27/#3092) from git history to fix the slice's scope prose.
- Assessed all seven family notes (906–912): 906/907/912 already carried per-direction terminal dispositions; 908/909/911 had only epic-level WATCH; 910 had leaves "to be opened".
- Added per-direction disposition tables to 908 (A–H), 909 (A–I), 911 (A–H), per-leaf table to 910 (7 leaves) — each WATCH with reason + next required evidence, grounded in the note's own recorded seams/probes; rewrote each epic-level Disposition paragraph to reference the table.
- Updated `docs/research/README.md` index labels (908/909 → `WATCH (per direction)`, 910 → `WATCH (per leaf)`, 911 → `WATCH (per family)`).
- Added `tests/test_m8_emerging_direction_dispositions.py` (15 cases: per-note candidate/disposition cross-checks, README index-label pins, README summary-count check) + inventory note `docs/testing/inventory-notes/2966-m8-emerging-directions-dispositions.md` (+15, recorded via `check-suite-inventory.py --update`).

## What worked

- Conflict resolution: ruff check (0 errors, was 22), ruff format (5067 files ok), identity suite 84 passed, suite inventory EXIT 0 (22546 in maistro-core/tests; existing note `auto-2888-...-c68a.md` documents slice-2 +4).
- 25/26 CI gates green at merge head, incl. vulture ledger (1256 reviewed identities → 1256 findings) and provenance verify ("reachability-baseline.json ... reproduce their derivations").
- Mandate half of acceptance-state fully green: criteria 2 claimed/0 unproven; chain 0/0/0; decision mandate "closed with owned evidence: 1" (ADR-027).

## What didn't

- acceptance-state RATCHET fails only on `design_coverage: 43.0099 falls below the floor of 46.3207` (grant `design_coverage@46.3207` at base) and `46.4747` (note fold max, e.g. `feat-2274-retire-legacy-routes.json`). Cause is inherited from develop's tip: its re-captured `quality/reachability-baseline.json` marks `maistro.decisions.nightly`, `maistro.decisions.refit`, `maistro.persistence.pg_decision_preferences` unreachable (byte-identical to develop's set; capture --mode verify EXIT 0 proves it faithful), plus new taken decisions. Develop's own corpus would measure ≈43.26 (75.267/174 simulated) — below its own grant floor. In-branch repair is mechanically forbidden: `--bank` writes only the candidate note (`_candidate_note_fold_weakening` flags 43.0099 < bounded base 46.3207 as inherited-evidence weakening); grants read at base (`authorized_floors`, check_ac_state_impl.py:1779); restoring evidence would require wiring develop's decision-engine modules to entry points (out of scope).
- No `check-*.log` files exist in the job directory (prompt's verifier claim unverifiable; recorded, not guessed).
- First 910 disposition table had a 3-column separator under a 2-column header — caught by self-audit and fixed before commit.

## What might work next

- SUPERVISOR (two-merge rule, precedented by the existing `design_coverage@46.3207` grant, `6c739f054f`/#2145, `e8793477ec`/#1853): land grant-only PR to develop `chore(quality): authorize design_coverage fall to measured 43.0099` (value is Fraction-stable at this corpus), then re-queue CI on this branch after re-syncing develop so the grant is in the base.
- Alternative (larger): restore evidence by wiring the three decision-engine modules to real entry points (#373-style connection work) — raises measured without a grant, but is develop-scope engineering, not this lane.
- Re-run `check-ac-state.py --run-tests --ratchet` locally after the grant lands; everything else is already green at `3501a43fcb`.
- Slice 6 (`m8-milestone-reconciliation-closeout`) can now consume per-direction dispositions for M8-G..M8-M directly from the notes' tables.
- Supervisor may open GitHub leaf issues for 910's seven leaves; the note's Record section says opening leaves remains future work, so no doc change needed first.
- #905 (M8-F, still `WATCH (epic)`) belongs to slice 3 (`m8-routing-inference-closeout`), deliberately untouched here.

## Historical appendix — retro from origin/develop 27748efc0 (develop sync, incoming lane records)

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
