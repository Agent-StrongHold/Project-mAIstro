# ATTEMPT-RETRO — L2870 (#2870): cadence under delegated authority, stacked generations, cascading approval

## What I tried

- Repair round at `e84ca9c5` with the prior attempt's uncommitted work present (10 files, 403 insertions). Backed it up first (`../incoming-2870.patch`), then verified rather than rewrote: the diff addresses all 5 Codex review findings on PR #2875 (fresh approval chain after rejection; generation-head recovery across restart; workspace-scoped Attention projection; rejection correction as declared cycle input on tournament+pack paths; Attention UI decision wiring) plus 5 new tests and the inventory-note delta (+10 → +15).
- Re-ran the driver battery: `uv run ruff check .` / `ruff format --check .` clean; pytest (charter + generation-stack + evolution-service) 58 passed; `check-suite-inventory.py --suite packages/hive-conductor/backend/tests` 5564 OK. Broadened to 136 passing incl. pack-search-domain, attention-projection, model-correlation.
- CI gates with exact argv: mypy (7 package srcs) "Success: no issues found in 1108 source files"; `check-ratchet-provenance.py` full battery OK (lifecycle 0→0); `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196 = 1196; `check-api-route-contracts.py` 365 handlers OK; frontend `npm run lint` + `npm run build` + `check-frontend-accessibility.py` all pass.
- Counterfactual proof: extracted HEAD versions of the 4 changed service files (`git show HEAD:...`), re-ran the 5 new tests — all 5 FAILED against pre-fix code; restored from backup, verified `git diff` byte-identical to the salvage patch.
- Full suite: `uv run pytest packages/hive-conductor/backend/tests -q` → 5440 passed, 124 skipped (env-gated).
- Found and fixed two real CI-gate failures at this head: (1) stale `packages/hive-conductor/frontend/src/api/types.gen.ts` — the branch added `/v1/evolution/generations*` routes without regenerating; re-ran CI's exact sequence (`dump-hive-openapi.py` + `gen:api`), committed the 190-line regen. (2) `check-shipped-surface-truth.py --require-clean` exit 1: the 3 new POST generation routes were unclassified; added exact domain-state entries to `quality/shipped-surface-truth.json` (gate's own classification data for surfaces this branch added — not a debt-ledger amendment), gate now exit 0.
- Develop sync: merged `origin/develop` (`c8580af36f`, 4 commits: #2880 backup isolation, #2878 M1 closeout, #2839 fusion graph, #2869 workshop packs) into the branch; single `ATTEMPT-RETRO.md` conflict resolved L2870-primary with the develop-side round preserved as the appendix below; `quality/` row counts verified unchanged against `origin/develop` (vulture multiset identical, shipped-surface-truth additions only).

## What worked

- Salvage-then-verify: the prior attempt's diff was coherent, complete for the Codex findings, and passed everything; committing it preserved three attempts' work instead of repeating it.
- The counterfactual run proves each new test fails against the regression it names (fresh chain, head recovery, no resurrection, correction input, pack correction consumption) — not passing for the wrong reason.
- `list_recent_runs` is documented newest-first (`packages/maistro-core/src/maistro/runs/store.py:605`), so the recovery can't resurrect the first-ever generation; the rejected-head guard reads the real decision stream.

## What didn't

- First `check-shipped-surface-truth.py` run: exit 1 — `unclassified backend surface: .../routes/evolution.py:POST:/generations/...` ×3; the prior retros never ran this gate at this head.
- First `gen:api` run revealed the stale types.gen.ts (CI's #1048 `git diff --exit-code` gate would fail).
- Attention decision UI has no unit test (hive-conductor frontend has no vitest target; CI gates are lint/build/accessibility — all green).

## What might work next

- Compose a durable decision-stream store into the hive registry (#2828) so generation decisions survive restarts cross-process; the in-memory registry + canonical Run state is the proven semantic seam.
- Once #804's delegation machinery lands, swap the membership-grant-only charter check for the canonical delegation record (no behavior change expected).
- `recover_generation_head` answers None on store failure by design (availability, never fabricated head); a bounded scan limit of 25 is honest but could be documented alongside the runs/ archive policy if the stack ever outlives the hot window.

---

## Appendix — develop-side round preserved from the merge (`c8580af36f`, #2827 repair round 7)

- Resolved the moved develop base first: merged `origin/develop` `48254f8d24` (#2869 M3-E workshop packs) into the branch; single ATTEMPT-RETRO-file conflict resolved L2827-primary with the #2869 round as a labeled appendix → `81ecc50aea`; `git diff --numstat origin/develop -- quality/` = 0+/1− (the documented `overall` row only).
- Confirmed all five verifier findings real at this head by reading the code (`fusion_test_run.py` out-model + substring counter, `fusion_judge.py:131-153` verbatim `test_results`, `fusion_merge_back.py` uncontained join, `fusion_fan_out.py` unused budget/hardcoded resolver/`run_id is not None` counting, `fusion_propose.py` judge metadata from `candidates[0]`).
- **F1**: fixed within the canonical immediate-predecessor by-field-name merge (executor untouched): `FusionTestRunOut` emits judge-shaped `candidates` (TestResult dump + lane metadata + lane child-run work content), `FanOutLane` captures the child run's terminal completed node output, `FusionJudgeOut` forwards `test_results` and the offline ranking passes through lane-recorded `file_changes`/hunks (inventing nothing), `FusionProposeIn` reads judge metadata from the judge output's own fields, `FusionProposeOut` carries top-level `ranked_candidates` for decide. Live probe on the bare seed: fan_out 4 completed lanes → test_run 4 candidates → judge 4 ranked (fallback_used recorded) → propose 4 ranked + 4 test_results_by_lane + real judge metadata (all were empty before).
- **F2**: `_anonymized_test_results` recursively scrubs lane identity (drops lane_id/run_id keys, scrubs the lane id out of free text wherever it sits, including list-shaped records — the list case was a real hole caught by the extended probe). Old-vs-new probe: 3 leaks (lane_id, run_id, worktree path) → 0.
- **F3**: `_apply_hunks_to_file` refuses paths resolving outside the merge worktree (absolute, `..`, symlink-out) with status `error`; the verifier's own `../escaped.txt` probe now returns refused with nothing written; symlink and absolute-path tests added.
- **F4**: pytest counts parse from numeric summary wording (`3 passed` → 3; a warning's "error" is not a failure); `_required_tests_passed` fails closed (missing/verdict-less → cannot outrank proven).
- **F5**: `total_budget_seconds` bounds the fan-out (stage deadline + per-lane `asyncio.timeout`, budget-exhausted lanes recorded without a worktree); template lane graphs receive brief/pack_id/lane_id/worktree_path as launch inputs recorded in the admission snapshot (`durable_graph_launch_provenance(inputs=...)`, so the durable launch-state contract holds); the default lane node resolver resolves the node's own kind; the fallback lane graph became an executable no-op (`transform.alias_keys`) because the old `agent.spawn_harness` placeholder could never validate; a FAILED child Run is no longer counted as launched.
- Un-masked the crash-recovery replay: the HITL answer now names only hunk index/decision — content and provenance are asserted to come from the pipeline-produced proposal (lane template → test_run → judge → propose → decide → merge-back), replacing the answer-injected content that masked the stage-2→3 disconnect.
- Fixed collateral gate findings from my own edits: radon C(11) blocks split (`_offline_file_provenance`/`_lane_recorded_hunks`, `_apply_hunks_to_lines`), the budget test's clock made to actually exhaust, and the radon split's lost `hunks_applied` local read restored to the base-authorized shape — vulture then passed with **no ledger amendment**.
- Worked: the by-field-name merge contract made the wiring fix local to the fusion nodes, verified by a live `run_durable_graph(fusion_seed())` probe; non-vacuity probes (old judge code leaked lane_id/run_id/worktree path, new scrub returns 0); scoped `coverage run --branch` over the fusion files found two uncovered branches and a constant-clock mock, both fixed.
- Didn't: first probe attempt ran the seed against the monorepo checkout and timed out (probes must run in a throwaway repo); radon and vulture gates failed on first-pass code and were fixed rather than banked; the bare-seed pipeline still ends with empty `proposed_files` (template-less lanes record no work content); hosted CI has not run on the new head.
- Next: hosted CI re-run on the fusion head; the owner decision recorded in round 5 (first-fire inline consumption seam for multi-node schedule Runs, without a second execution authority) remains open.

## Historical appendices (full text preserved in git history)

- **Round 6 (`ee8ad91bc1`)**: develop sync to `f5bf1e6b1d` + unrecorded fan-out template-test delta (+2) recorded; all AC test files re-passed.
- **Round 5 (`cf5be8d`)**: diff-coverage gate fixed with 34 node-behavior tests; AC1–AC7 verified first-hand by the independent verifier at `b6b0562`.
- **Rounds 1–4**: fusion implementation, CI-repair (vulture identities, deterministic propose id, canonical merge-back child run), stage-6 merge + worksurface parity + crash recovery, develop-sync resolution.
- **L2828 verification round** (`8bc668c`): merge-queue failures fixed; AC-5/AC-6 worksurface decision-stream composition remains unproven for that issue.
- **#2869/#2867 round** (`48254f8d`): M3-E workshop packs, payload_model fail-closed KeyError fix, pack-listing pin 8→12, inventory notes +8/+2.
