# ATTEMPT-RETRO — lane L2826, issue #2826 (pack-driven lanes), develop-sync + gate-repair round 4

## What I tried
- Resolved the preserved develop-sync block exactly as instructed: merged origin/develop
  (d1564fe1e275) into the branch; sole conflict was ATTEMPT-RETRO.md — resolved with this
  lane's retro primary and develop's #2829 retro as a labeled historical appendix (same
  pattern as 5d25a790ee); all other develop content (#2829 pack-search: pack_search service,
  promotion routes, tests, ADR-088, shipped-surface-truth) merged cleanly. Committed as
  f6482be4b5; worktree left clean.
- Ran the driver's vulture CI-repair step: `check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → 1204 findings, candidate-side
  unclassified 0 (branch ledger banks all 8 pack_lanes identities); fails only the
  trusted-side delta: baseline d1564fe1e275 lacks the 8 rows and develop's
  ratchet-authorizations.json has 0 pack_lanes grants.
- Evaluated each of the 8 identities against the issue AC: receipt
  budget_consumed/termination_reason/attempt_ids = AC "truthful receipt" + "Attempt
  reclaimed"; request attempt_index/permission_gate = AC "permissioned tools"; method
  reclaim_attempts = AC 5 (kill-mid-run reclaim); properties child_run/budget_consumed =
  composition-root read surface (#2831). None genuinely dead → nothing removed, no ledger
  amendment (the brief's "remove identities your fix eliminated" is vacuously satisfied;
  branch rows are already present and correct — verified via the diff vs develop showing
  exactly the 8 stable keys).
- Proved the four failing gates remain authorization-only with CI-exact invocations
  (vulture EXIT 1; check-execution-lifecycles EXIT 1 on PackLaneState;
  check-reachability-provenance + dispositions-provenance EXIT 1 on
  maistro.factory.pack_lanes; check-ratchet-provenance EXIT 1 aggregating both).
  Verified mechanically in scripts/ratchet_provenance.py: resolve_baseline() and
  load_authorizations() read from the merge base with origin/develop — no branch-side
  ledger edit can change the verdict ("Running --update in this branch cannot authorize
  it; land a reviewed grant first").
- Ran merge-integrity validation: ruff check + format --check clean (7959 files); mypy
  pack_lanes clean; pack-lane suite 44 passed; incoming #2829 suites 56 passed;
  merge-touched test files (pause-wakers + 3 hive suites) 98 passed/5 skipped;
  check-suite-inventory.py EXIT 0 (21 suites match); check-shipped-surface-truth.py EXIT 0.
- Reproduced the integration-scope aggregator deterministically with CI's exact commands
  (ci_base_revision.py with a simulated pull_request event @ d1564fe1 →
  ci_merge_group_scope.py → check-integration-scope.py): required = docker-build,
  hive-conductor-e2e, hive-conductor-e2e-ui, wheel-imports (broad classifier: any
  packages/quality change → docker_build; maistro-core → hive_e2e). "in_progress" in the
  dispatch is the aggregator waiting for CI evidence, not a defect. Proved the wheel-imports
  leg locally with CI's exact steps: `uv build` all 12 package wheels →
  verify-wheel-imports.py EXIT 0 ("All wheels import from a clean venv") →
  verify-minimum-dependencies.py EXIT 0 (all 13 deps at declared floors).
- Ran the root ledger-matching tests: convergence-matrix, reachability-dispositions,
  reachability-baseline-identity all green; test_check_execution_lifecycles fails solely by
  invoking the gate (same authorization-only cause), not a branch regression.

## What worked
- The develop-sync resolution: merge committed (f6482be4b5), tree clean, and the merge
  brought no regression — every locally-runnable gate and suite for the branch's and the
  incoming #2829 code is green (evidence above).
- wheel-imports specialized leg fully proven locally (both CI steps, exit 0) — new
  evidence; prior rounds never attempted it.
- The four quality gates' failures are now proven structural, not repairable from this
  lane: trusted-base reads originate in scripts/ratchet_provenance.py (resolve_baseline →
  _merge_base(base_sha), load_authorizations(base=trusted_ref.base_sha)); three prior
  retros and this round's runs converge on the same root cause.

## What didn't
- exact-debt-ledger, execution-lifecycles, reachability-provenance, and
  reachability-dispositions-provenance all still exit 1 — authorization-only (two-merge
  rule). No grant for pack_lanes exists on origin/develop (0 mentions in
  quality/ratchet-authorizations.json), and landing it is an owner-side merge this lane is
  prohibited from performing (no GitHub mutations). Branch-side banking cannot authorize;
  amending quality/vulture-baseline.json here was verified to be a no-op for the gate's
  trusted-side check.
- docker-build and hive-conductor-e2e(-ui) legs remain CI-only evidence (aggregator waits
  on them); no local reproduction attempted — the branch touches no Dockerfile/compose/hive
  runtime path, so a local multi-image build would produce no new signal for its cost.
- Issue-level acceptance criteria remain unproven (recorded in the test-file tail comment,
  packages/maistro-core/tests/factory/test_pack_lanes.py tail): end-to-end first-party pack
  run on a real repository with the egress ratchet; Blast Door landlock/seccomp integration
  tests at the lane level; UI/Agent/API parity harness; composition-root wiring
  (PackLaneAttemptRunner → RunExecutionService.execute_node, issue #2831).

## What might work next
1. Owner action (one grant merge on develop, per the two-merge rule — exactly as three
   prior retros prescribed): vulture → the 8 stable keys in
   packages/maistro-core/src/maistro/factory/pack_lanes.py::unused; execution-lifecycles →
   maistro.factory.pack_lanes::PackLaneState (PROJECTION rationale already drafted in the
   branch ledger, 42c388d9f2); reachability → maistro.factory.pack_lanes disposition
   (clears both provenance gates). Then re-merge develop into this branch and re-run the
   four gates with CI-exact arguments — the branch ledgers are complete, so they should go
   green immediately.
2. Land #2831's composition-root wiring (makes the module reachable, which additionally
   retires the reachability provenance gates without grants and gives the vulture
   identities real production consumers — the durable fix if owners prefer it over grants).
3. Substantive AC work per the tail comment: landlock/seccomp Blast Door integration tests
   at the lane level, end-to-end first-party pack run with the egress ratchet, UI/Agent/API
   parity harness; then the install-split consumer migration (AC 4).
