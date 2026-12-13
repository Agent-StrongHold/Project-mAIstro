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
