# ATTEMPT-RETRO — #2827 salvage round 4 (L2827): develop-sync merge + independent AC verification

## What I tried
- Salvage-first: found the worktree mid-merge (MERGE_HEAD=d1564fe1e2, `UU ATTEMPT-RETRO.md`, develop side = #2829/#2841 WIP); resolved the single conflict in place keeping this lane's round-3 retro primary and develop's #2829 retro as a labeled appendix (matching develop's own precedent); committed the merge as `6e69f7caef` (parents 36c2d8fbd4 + d1564fe1e2). No destructive git used.
- No check-*.log verifier files existed in the job directory (`checks: []`), so all acceptance validation below was executed first-hand at the merged head.
- Verified the 7 ACs against production code + tests: stage chain `fan_out→test_run→judge→propose→decide→merge_back` (seeds/fusion.py:48-111); stage-6 branch merge (`git worktree add --detach <target_branch>` + CAS fast-forward, fusion_merge_back.py:258,606); judge identity scrub (`_scrub_identity`/`_anonymize_candidates`, fusion_judge.py:115-155); AC6 wiring `list_seeds_for("factory_fusion")` production caller at dag_agents.py:174.
- Full battery: ruff check/format, canonical mypy, pytest (fusion node 27, fusion graph-level 22, maistro-core/tests/graph 2684 passed/155 skipped/4 xfailed, hive merge-adjacent suites 121 passed/5 skipped, parity test 1 passed), check-ratchet-provenance (RATCHET_BASE_REV=origin/develop), check-shipped-surface-truth, check-vulture-baseline (CI-exact args), check-suite-inventory, check-test-duplicates, check-promotion-surface, check-reachability, check-backlog-consistency.
- Post-merge ledger sanity per AGENTS.md: `git diff --numstat origin/develop -- quality/` → vulture-baseline -1 row only (the eliminated `overall` identity; 1196→1195 reviewed, unclassified 0, no grant needed).

## What worked
- All gates green at merged head `6e69f7caef`: mypy "Success: no issues found in 1043 source files"; suite inventory "21 suite(s) match the recorded inventory" (41237 node IDs); vulture CI-exact exit 0.
- Tests are structural, not tautological: crash-recovery pins `git rev-parse main` across kill/resume (`tip_before` assertions, test_fusion_crash_recovery.py:157,182); parity test asserts zero `fusion.merge_back` NodeRuns pre-decision (test_fusion_factory_surface_parity.py:205-206,313); tests run over the canonical spine (CanonicalDurableRunStore + resume_durable_graph).
- The earlier prior-finding "stage 6 applies hunks to the wrong tree" is fixed in production: merge-back now targets `target_branch` via detached worktree, never `worktree_base_path` by default (fusion_merge_back.py:8-9,58-63,245-267).

## What didn't
- Nothing new failed this round; the only blocker entering it was the unmerged ATTEMPT-RETRO.md conflict, now resolved. Residual non-blockers inherited: multi-node schedule Runs still wait for the durable-graph traversal tick (up-to-10s cadence) in the parity test — owner decision, out of lane; CI on the branch head not observed (no push allowed).

## What might work next
- Owner/develop-side: prune nothing further — vulture ledger is already consistent (1196 reviewed → 1195 findings, the `overall` row legitimately eliminated by the fusion read).
- A first-fire inline consumption seam for multi-node schedule Runs (without a second execution authority) could remove the parity test's recovery-tick wait — owner decision.
- Integration-scope surfaces (docker-build, hive-conductor-e2e, wheel-imports) remain locally unproven, as in all prior rounds.

## Historical appendix — #2827 round 3 retro (head 36c2d8fbd4, job 5fdc436d)
- Salvaged prior uncommitted work (791-line patch), landed branch-resolved merge worktree + CAS fast-forward + line-anchored hunk application; worksurface registration of the fusion seed; propose→decide→merge-back content wiring; graph-level crash-recovery tests over the canonical spine; parity test ticked via `recover_stranded_registered_dag_runs`. All gates green that round too.

## Historical appendix — retro from origin/develop c205346872 (#2824 salvage + develop-sync round, writer, job d08f4b77bbc7)
- Salvaged the preserved mid-merge develop sync: `MERGE_HEAD` was `origin/develop` (`d1564fe1e2`, #2841 pack search) with one unmerged path. Resolved `ATTEMPT-RETRO.md` by keeping that lane's retro primary and the incoming #2829 / L41 retros as labeled appendices; committed merge `5bb8cea87f` (all #2829/#2841 content staged cleanly, nothing discarded).
- Re-proved `exact-debt-ledger` (the assigned CI gate) with CI's exact argv at merged head `5bb8cea87f`, `RATCHET_BASE_REV=origin/develop`: `scripts/check-ratchet-provenance.py`, `scripts/check-shipped-surface-truth.py`, `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` — all exit 0 (1196/1196 reviewed, unclassified 0, 56 provenance consumers, reachability green).
- Re-proved the named root tests: `tests/test_check_bootstrap_boundary.py tests/test_check_reachability.py tests/test_reachability_baseline_identity.py tests/test_check_required_checks.py` → 130 passed; `packages/maistro-bootstrap/tests` → 278 passed/5 skipped; Hive `test_api.py -k install_` → 3 passed; boundary gate OK (12/8); model-egress OK (16 callers); suite inventory OK; ruff check + format --check clean; SPEC-180 CLI `--json` probe parsed `maistro_install_plan`.
- Re-verified the criteria-2 blocker against the NEW base: 0 of 104 base vulture grants touch bootstrap/install; banked wizard identities live at `maistro_bootstrap/...` paths; `_enforce_trusted` reads baseline+authorizations from the merge base → relocation renames rows into unauthorized new debt; grant must land on develop first (two-merge rule).
- Checked the sibling-lanes seam: `maistro-core/src/maistro/factory/completion.py` is eval finish_reason semantics (#2625), not a governed one-shot completion client — criteria 3-4 stay blocked on the lanes issue; issue non-goals forbid building the replacement there.

## Historical appendix — retro from origin/develop d1564fe1e2 (#2829 repair round, writer)
- Merged b51b303cfa cleanly; regenerated `types.gen.ts` with CI's exact commands for two missing pack-promotion route operations (`e30b67445b`); proved exact-debt-ledger with CI's exact three steps; 5426 hive backend tests, 7123 root tests, 19422 maistro-core tests passed; bandit Medium+ 0; PG legs on disposable pgvector:pg18 containers (shared stack DB steals due runs — `assert 0 == 1` on `resumed` was cross-process interference); `npm run gen:api` without `npm ci` silently no-ops.
- Residual: pack proposal sources stay deterministic proxies until the pack contract lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout (retirement 2027-03-31).

### Historical appendix (nested) — retro from b51b303cfa (lane L41, coordination draft, job 730024d4)
- 41-draft stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired at 5eb655390f; owner decisions Q1-Q4 recorded on #1845; docs-only §8 amendment validated with check-doc-links.py. Remaining: owner answers Q5-Q7, two-process PG fault-injection proof, parent #41 reclose.
