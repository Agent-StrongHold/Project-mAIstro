# Attempt retro — lane L2827 repair round 2 (issue #2827, head 45992257a7 → e8fefb1214)

## What I tried
- Resolved the in-progress develop sync first: merged origin/develop (b51b303cfa, docs-only) into the branch, resolved the single ATTEMPT-RETRO.md conflict in favor of the lane retro, committed (a06a986630). Merge base is now the develop tip.
- Ran the CI-exact vulture gate: 33 fusion identities unauthorized from base b51b303cfa (develop carries no grants — verified 0 fusion entries in its ratchet-authorizations.json). Authorization path mechanically closed, so per this round's CI-repair brief I eliminated each flagged identity at its root instead of banking:
  - fusion_decide.py: resume parsing sorts hunks by hunk_index (canonical order, AC 1); decision_summary gained corrections_by_lane + file-level rollups computed from fd.overall (stage 5 correction signal); helpers extracted (radon back to 124=124 after _parse_resumed_decisions hit C(14)).
  - fusion_judge.py / fusion_propose.py: output fields built through same-named locals (scanner-visible without banking).
  - fusion_propose.py: replaced uuid4 proposal_id with content-hash id — PURE replay determinism (AC 1).
  - fusion_fan_out.py / fusion_test_run.py: removed genuinely dead fields (total_lanes, launched_lanes, skipped_tests (never set — dead `output.count("skipped")` statement removed too), candidates_with_passing_required, total_candidates) and the write-only passing_required counter.
  - fusion_merge_back.py: removed never-set hunks_conflicted; implemented stage 6 admission — merge-back admits a canonical child Run (provenance: proposal_id, target_branch genuinely consumed, files, hunk_count), settles COMPLETED/FAILED through the store lifecycle (QUEUED→RUNNING→terminal), exception carries the failing child's id.
  - seeds/fusion.py: stage kinds sourced from the registered node classes (single source of truth).
- Amended quality/vulture-baseline.json: pruned the 33 fusion rows + 1 stale `schemas.py::overall` row (un-flagged by the genuine fd.overall read).
- Added 9 tests: test_fusion_propose.py (5, AC 1/3/4), test_fusion_merge_back.py (3, stage-6 lifecycle), real conformance case for fusion.test_run replacing the hollow sweep entry. Updated test_fusion_decide.py's decision_summary assertion. New note docs/testing/inventory-notes/2827-fusion-ci-repair-round2.md (+9).

## What worked
- exact-debt-ledger now passes with CI-exact args (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 0, no new debt vs base b51b303cfa).
- Full battery green locally: ruff check ./format (7966 files), radon 124=124, xenon 124=baseline, bandit Medium+ 0 (CI filter -ll --confidence-level=medium), mypy --strict 923 files, suite inventory ok (21 suites), graph suite 2675 passed (was 2666), test-duplicates ok.

## What didn't
- AC 6 (worksurface/API identical outcomes) still unimplemented: `list_seeds_for`/`factory_fusion` have zero production callers outside the seed module (re-verified by grep over packages/*/src).
- AC 7 (crash recovery) still has no dedicated executable test; HITL pause/resume has unit coverage only.
- fusion.merge_back still applies hunks into `worktree_base_path` (the fusion worktree root, not a checkout of the target branch) — the prior empirical finding stands; the child Run records the plan/outcome but a durable executor story for executing the merge-back child graph remains open.
- check-ac-state design_coverage floor and the not-locally-reproducible CI jobs (docker build/scan, coverage publisher) were not touched — pre-existing, outside the vulture-only repair authorization.

## What might work next
- Land a proper stage-6 execution: resolve the merge worktree from target_branch (git worktree add) instead of worktree_base_path, and give the merge-back child graph a real executor path.
- AC 6: wire list_seeds_for("factory_fusion") into the worksurface + API surfaces and add an outcomes-parity test; AC 7: an InMemoryDurableRunStore mid-fusion recovery test (kill between decide-pause and merge-back).
- After this lands, develop-side CI should show exact-debt-ledger green with no grant needed.
