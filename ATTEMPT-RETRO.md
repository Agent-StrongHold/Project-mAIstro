# ATTEMPT-RETRO — #2827 repair round 5 (L2827): develop sync + the coverage gate's real failure fixed with tests

## What I tried
- Read the verifier's check-*.log (all deterministic checks green: ruff, format, fusion pytest 49+1, suite inventories) and pulled the ACTUAL failing CI job log for run 49071821865 job 150952067434 (read-only `gh api .../jobs/.../logs`). The gate failure was never the publish-set floor (93% total passed) — it was the diff-coverage gate: 5 fusion files below the per-file floor (fan_out 84.0%, judge 80.2%, merge_back 89.6%, propose 78.6% branch arcs, test_run 83.1%).
- PR #2839 showed `mergeable: dirty`; merged origin/develop (c205346872, #2836 bootstrap split; only overlap ATTEMPT-RETRO.md), resolved keeping the L2827 retro primary with the #2824 round as a labeled appendix → merge commit `8387c2ed31`.
- Wrote 34 node-behavior tests covering exactly the CI-named uncovered lines: `test_fusion_fan_out.py` (new, 7), `test_fusion_test_run.py` (new, 4), `test_fusion_judge.py` (+5, incl. the governed binding path through the real model.chat egress with a captured gateway POST proving wire-level blindness), `test_fusion_merge_back.py` (+15 refusal paths), `test_fusion_propose.py` (+3 arcs). Left `fusion_judge.py:257` uncovered — provably unreachable defensive code (a JSON slice starting at `{` parses only to a dict or raises earlier).
- Reproduced the gate locally with CI's exact commands: coverage-unit core leg (full `packages/maistro-core/tests` under `coverage run --branch`, 19530 passed/1409 skipped/9 xfailed, 19m10s) + coverage-hive leg appended (5426 passed/123 skipped/1 known flake) → `coverage xml` → `scripts/check-diff-coverage.py coverage.xml --base c2053468724546` → **ok** (every measured file ≥90% lines / ≥80% branch arcs; fusion files at 94/94, 171/172, 229/230, 84/84, 77/77).
- Recorded the suite delta in `docs/testing/inventory-notes/2827-fusion-diff-coverage-repair.md` (+34) — first attempt missed the opening `---` front-matter delimiter and silently parsed as no-delta; fixed and re-verified.
- Full battery: ruff check/format clean repo-wide; fusion set 83 passed; parity test 1 passed; check-suite-inventory all suites ok (core 20948, hive 5550); check-vulture-baseline CI-exact exit 0 (1196 reviewed → 1195 findings, 0 unclassified); check-ratchet-provenance + check-shipped-surface-truth exit 0 (RATCHET_BASE_REV=origin/develop); `git diff --numstat origin/develop -- quality/` = 0+/1− (the pre-existing eliminated `overall` row only).

## What worked
- Deriving the repair from the real CI log instead of the truncated snippet in prior findings: the three `::error::` echo templates in the snippet were script dumps, and only the last lines of the log (`FAIL: 5 file(s) below the diff-coverage floor` with per-file uncovered line numbers) named the actual defect.
- Tests pin behavior, not walls: fan-out fails closed with `lanes_launched`; merge-back's CAS fast-forward refuses a real divergent lineage; the governed judge asserts lane ids absent from the posted payload and the required-test rule applied to model-ranked candidates; test_run's verdict comes from the exit code with counts from documented substring parsing.
- Develop's own quality run at exactly c205346872 is green (verified via `gh run list`), so the 87% publish-set floor survives the sync; my change only adds covered code.

## What didn't
- `test_evolution_cadence_charter.py` failed once inside the full hive coverage run and passes standalone — the documented cross-process interference (the shared `maistro-hive-conductor` container is up and steals due runs; identical failure recorded in the #2829 retro). Not a fusion regression; not chased further.
- `fusion_judge.py:257` stays uncovered: `text[start:end+1]` starts at the first `{`, so a valid JSON slice there can only be an object — the `not an object` raise is unreachable. Did not delete it (defensive, touching production code for one line is not worth the churn).

## What might work next
- CI must be re-run on this head to confirm: diff-coverage should pass (proven locally with the gate's own script), and the charter flake may recur in coverage-hive (pre-existing, single-test rerun passes).
- Integration-scope surfaces (docker-build, hive-conductor-e2e, wheel-imports) remain locally unproven, as in all prior rounds.
- A first-fire inline consumption seam for multi-node schedule Runs (without a second execution authority) could remove the parity test's recovery-tick wait — owner decision.

## Historical appendix — #2827 round 4 retro (head 0266d0ff, job 1154287e)
- Salvage round: resolved mid-merge develop sync (d1564fe1e2) keeping this lane's retro primary; committed `6e69f7caef`; verified the 7 ACs first-hand (stage chain seeds/fusion.py:48-111; stage-6 branch merge fusion_merge_back.py:258,606; judge identity scrub fusion_judge.py:115-155; AC6 caller dag_agents.py:174); full gate battery green at `6e69f7caef`; post-merge ledger sanity -1 row only.

## Historical appendix — #2827 round 3 retro (head 36c2d8fbd4, job 5fdc436d)
- Salvaged prior uncommitted work (791-line patch), landed branch-resolved merge worktree + CAS fast-forward + line-anchored hunk application; worksurface registration of the fusion seed; propose→decide→merge-back content wiring; graph-level crash-recovery tests over the canonical spine; parity test ticked via `recover_stranded_registered_dag_runs`. All gates green that round too.

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer, job d08f4b77bbc7)
- Salvaged the preserved mid-merge develop sync (`5bb8cea87f`); re-proved exact-debt-ledger with CI's exact argv at that head; re-proved boundary/reachability root tests (130 passed), bootstrap 278/5skip, Hive install HTTP 3, model-egress OK; criteria-2 blocker re-verified against the new base (0/104 grants touch bootstrap; two-merge rule); sibling-lanes seam absence re-confirmed.

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer)
- Merged b51b303cfa cleanly; regenerated `types.gen.ts` for two missing pack-promotion route operations (`e30b67445b`); 5426 hive backend tests, 7123 root tests, 19422 maistro-core tests passed; PG legs on disposable pgvector:pg18 containers (shared stack DB steals due runs); `npm run gen:api` without `npm ci` silently no-ops.

### Historical appendix (nested) — retro from b51b303cfa (lane L41, coordination draft, job 730024d4)
- 41-draft stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired at 5eb655390f; owner decisions Q1-Q4 recorded on #1845; docs-only §8 amendment validated with check-doc-links.py. Remaining: owner answers Q5-Q7, two-process PG fault-injection proof, parent #41 reclose.

---

## Historical appendix — retro from 8bc668c4 (lane L2828 verification round at d9f8fc5cb4, PR #2835, preserved during develop sync)

# Attempt retro — lane L2828, independent verification round at head d9f8fc5cb4 (PR #2835)

## What I tried
- Read the full issue (#2828), dispatch context, driver check logs (check-0..4: uv sync, ruff, fleet_comms 45-subset, inventory — all pass), and the inherited NEEDS-DEEP-REVIEW block from job 4be90db99e.
- Re-proved every named merge-queue failure at this exact head with CI's exact argv: `check-durable-table-inventory.py` -> "ok: 136 durable tables" + `tests/test_check_durable_table_inventory.py` 37 passed (the `test` job failure); `check-frontend-typed-client.py` exit 0 "none new" + mypy 10-package argv "Success: no issues found in 1215 source files" (lint-and-type-check); bandit security.yml argv Medium+ 0 (SAST); suite inventory 21/21 ok / 41207 unique; ruff check + format --check clean; provenance/shipped-surface/vulture 1196/1196 all exit 0, no ledger amendment.
- Ran the fleet_comms suite (90 passed), inspected the AC-mapped tests for meaning (cross-root store echo, two real CLI subprocesses, restart replay, invalidation stamping, audit).
- Ran independent cross-process acceptance probes (`python -m maistro.fleet_comms --decision-store`): second process's contradicting decision returns already-decided with the first outcome; corrective_result carries the reason verbatim + retry-differently; a rev-4 decision stamps the rev-3 approval invalid and the rev-3 corrective says it no longer applies; audit replays with a stable decision id. Without the store, two processes still contradict (memory default process-local by design).
- Verified inventory notes (2828-decision-stream.md +14, 2828-decision-stream-durability.md +8) are honest with verification-limits sections; no test changes this round so no new note.
- Confirmed the architecture facts: zero FleetComms references in packages/hive-conductor (grep exit 1); production permission path is the HITL answer route settling the Container-selected ApprovalStore (routes/hitl.py:240); #1049 services/attention.py projects hitl/failed-run/message/optimizer/pack-promotion/discovery sources only.
- Recorded round-4 evidence in REPAIR-2828-NOTES.md; no code edits.

## What worked
- Every named CI failure from the last merge-queue evaluation is fixed at this head and reproducibly green: the durable-table retention entries (136), the bandit-clean SELECT literals, and the develop-merge cure for the typed-client ratchet.
- The "Event loop is closed" errors in the CI test log are documented pre-existing teardown noise, not failures (.github/workflows/quality.yml:114-116) — the only real assertion failure was the durable-table test, now passing.
- The AC-1..AC-4 tests are meaningful, and the durable store behaves as claimed at real process boundaries, confirmed by probes independent of the test suite.

## What didn't
- AC-5 and AC-6 remain unproven product work: no worksurface composes the stream (owner walkthrough is a human artifact the issue demands), and hive-conductor has zero FleetComms references — routes/attention.py still projects services.attention and no route reads the durable decision store. Three consecutive retros agree; not closable by CI repair from this lane.

## What might work next
- AC-6: project the decision stream into the #1049 Workspace attention — extend services/attention.py's projection (a decision-stream source_kind backed by the same durable rows) and/or extend the ApprovalStore/HITL authority with revision/reason metadata per the prior retro's sanctioned direction; never fork the authority. Prove two product surfaces (chat HITL route + one worksurface route) deciding one row.
- AC-5: add the worksurface with keyboard/screen-reader deciding paths (existing hive frontend a11y suite patterns), then obtain the owner walkthrough the issue requires.
- Re-run hosted CI on PR #2835 at this lineage: the previously failed checks (test, lint-and-type-check, coverage, SAST) should pass; docker-build/e2e integration-scope jobs remain locally unproven.

## Historical appendix
Rounds 1-3 (durable stream + corrective delivery; develop syncs; CI-gate repair) are recorded in REPAIR-2828-NOTES.md and the prior retro preserved in git history (d9f8fc5cb4: ATTEMPT-RETRO.md), including the memory-store counterexample reproduction and the CI argv evidence at 5d6d09c33e/634cb6fd52.

---

## Historical appendix — retro from origin/develop f5bf1e6b1d (#2826 pack-lanes spawn-refusal repair, preserved during develop sync)

## What I tried
- Reproduced execution after sandbox spawn refusal in `packages/maistro-core/tests/factory/test_pack_lanes.py`. The regression calls `execute()` after catching the admission exception.
- In `packages/maistro-core/src/maistro/factory/pack_lanes.py`, cancel the created Run on spawn refusal and refuse dispatch without an active sandbox. CREATED → CANCELLED is a direct canonical transition; the child never ran.
- Updated the branch's existing `docs/testing/inventory-notes/auto-2826-2826-pack-driven-lanes-a-child-run-d821.md`.

## What worked
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 101 passed; the regression now asserts the stored reason, sole transition, and zero runner requests.
- `uv run ruff check .` and `uv run ruff format --check .` passed. Scoped suite inventory matched 20912.
- CI-argument vulture scan: 1196 reviewed identities → 1196 findings, zero unclassified. No ledger edit justified.
- `node --test tests/ci/integration-scope.test.cjs`: 14 passed; this tests the checker, not the hosted head-SHA evidence.

## What didn't
- Before repair: `Failed: DID NOT RAISE PackLaneError`; the runner reported `termination_reason='pack execution completed'` despite spawn refusal.
- `rg -n 'PackLane\(' packages -g '!**/tests/**'` returned no matches. This repair does not provide a production runner or bind successful tool/model execution to a sandbox.
- The dispatch reports `integration-scope: in_progress`, not a failed specialized check. No successful hosted result or owner walkthrough supplied.

## What might work next
- Wire the governed child Attempt runner at the builders execution root to the selected sandbox backend, reusing the existing execution authority and ADR-093 mode floors.
- Prove streamed Invocation usage and SIGKILL recovery with a real pack/repo fixture, then run it through each named consumer and UI/Agent/API entry point.
