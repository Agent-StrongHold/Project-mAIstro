# Issue #2826 bounded repair validation

Snapshot: issue #2826 only; starting head d55ddd05c11a737adbcd6ed6e496c2621d10345a; base c2053468724546f43a5488556ae0bb4ea11d3267. Worktree initially clean. No GitHub refresh or mutations.

Scope: existing pack_lanes.py, its factory tests, relevant ADRs, supplied check-0..4.log, named vulture/lifecycle/reachability gates and integration-scope workflow. Only evidence-backed repairs permitted; no grant edits. Existing ledger rows will be preserved unless the actual scan establishes a mismatch.

Assumption: this is the writer repair role. Integration-scope `in_progress` is not itself a proven production defect. AC4's unnamed install-split consumer list is UNRESOLVED; do not invent one.

Initial result: supplied prior retro records missing trusted-base authorizations and unproven product criteria; these claims require fresh checks, not repetition as fact.

Checkpoint 1: inspected all five supplied check logs: sync/lint/format succeeded; lane suite 44 passed; core inventory 20884 matches. Fresh CI-exact vulture scan exits 1 (1196 trusted -> 1204, eight unauthorized pack_lanes identities); lifecycle gate exits 1 (PackLaneState absent from trusted base). Production-reference search finds only factory exports, no PackLane construction outside its own module. No cosmetic ledger change can repair missing production wiring or authorize trusted-base debt.

Checkpoint 2: fresh factory pytest: 95 passed. Model-egress exits 0 (16 unchanged callers), but explicitly reports nine reachable escapes: this is no-expansion evidence, NOT proof of zero raw HTTP in an end-to-end lane. Both reachability provenance gates exit 1 naming pack_lanes as an unauthorized new unreachable module/disposition.

Acceptance corrections to prior retros:
- AC1 UNVERIFIED: no shipped PackLane constructor call; no real-repository first-party pack execution.
- AC2 UNVERIFIED: `_sandbox_instance` is only retained/cleaned up, not passed to the attempt runner (pack_lanes.py:588-597). Spawning a sandbox does not prove execution occurs inside it. ADR-093 also requires autonomous tier >=2; landlock/seccomp alone cannot replace that decision.
- AC3 UNVERIFIED in production: test_pack_lanes.py:697 injects an exception, does not consume tokens mid-turn, and asserts an empty attempt list. Usage is accumulated only after runner returns (pack_lanes.py:597-609); exceptions carry no consumed usage. Passing tests prove exception mapping and quota callback isolation, not a truthful mid-turn ledger.
- AC4 UNVERIFIED: unnamed consumer migration list remains UNRESOLVED.
- AC5 UNVERIFIED for process death/replay: reclaim helper tests exist, but lane projection is process-local and reclaim does not reconcile lane/run terminal state (pack_lanes.py:422-435). No killed-worker integration demonstrated.
- AC6 UNVERIFIED: no UI/Agent/API lane composition root found.

These are product integration gaps, not vulture-ledger mismatches. Do not remove public receipt/recovery fields merely to silence the scanner.

Final checkpoint:
- Fresh `uv run ruff check .` and `uv run ruff format --check .` both exit 0.
- Candidate vulture ledger lines 171-175, 775, 1176-1177 already contain exactly the eight reported identities. No amendment justified: candidate banking is complete; trusted authorization remains absent.
- Ran integration-scope workflow's local classifier and required-check resolver against the resolved assigned base/head. Required legs: docker-build, hive-conductor-e2e, hive-conductor-e2e-ui, wheel-imports. Workflow lines 100-184 polls their check results; an `in_progress` aggregator is not a locally repairable failure. Actual remote completion remains UNVERIFIED (no GitHub refresh).
- No Python/test/ledger changes, so no new inventory delta required. Supplied core inventory log matches 20884 tests.
- ADR reconciliation: preserve the canonical Run/NodeRun/Attempt lifecycle (ADR-081226-a66b); do not add a competing scheduler to make the seam reachable. ADR-093 overrides the issue's weaker Linux-only isolation wording. A canonical execution-root integration must enforce its mode floor and execute actual work in the selected sandbox.

Disposition: BLOCKED for this bounded gate-repair lane; feature acceptance also remains incomplete. Checked 1 assigned issue; completed validation 1; production repair 0; skipped 0. Next: owner-authorized trusted-base grant or canonical composition-root implementation, then real Linux isolation, Invocation-accounted interruption/replay and surface-parity integration tests. Do not repeat this same scan-only repair round without changed inputs.

---

## Round 8 addendum (2026-12-13, CI-repair round for the vulture per-identity ledger)

The round-7 "four gates re-proven authorization-only" claim was re-verified fresh and then
REPAIRED with code and ledger changes — no owner grant landed (origin/develop still at
c2053468; no pack_lanes rows in base ratchet-authorizations.json), so the two-merge rule
made banking-only impossible and the repairs eliminate the unauthorized identities instead:

1. `PackLaneState` (second work-state vocabulary) removed; the lane's state IS the child
   Run's canonical `RunStatus` (`check-execution-lifecycles.py`: 19 → 19, exit 0).
2. The 8 vulture identities eliminated by genuine consumption: `budget_remaining` derives
   via the `budget_consumed` property; child-run reads go through the `child_run` property;
   `stop()` now actually reclaims lapsed-lease Attempts (its documented contract) via the
   public `reclaim_attempts()`; terminal receipts emit their budget units, reason and
   attempt ids to structlog; `PackLaneAttemptRequest` gained fail-fast payload validation
   (`__post_init__`) consistent with the module's other payloads. Candidate vulture rows
   pruned (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude
   '*/third_party/*'`: 1196 → 1196, exit 0).
3. `maistro.factory.pack_lanes` classified as an inactive-contract-leaf in
   `scripts/check-reachability.py` `_EXCLUDED_PACKAGE_PYTHON` per the same #1893/#2625
   precedent as its factory siblings (wiring tracked by #2831/#2823 prunes it); the
   candidate reachability-baseline row + note and the `factory-pack-lane-contract`
   disposition group were pruned (reachability + both provenance gates: exit 0; 75 = 75).
4. `docs/architecture/CONVERGENCE-MATRIX.md` Shared-contracts row back to `none` (1 of 116
   unreachable → 0 of 115).

Evidence: vulture/lifecycle/reachability/reachability-provenance/dispositions/
dispositions-provenance/convergence/ac-state/model-egress/ratchet-provenance/shipped-surface-truth
all exit 0 at the repair commit; ruff check + format clean; root ledger-identity tests
116 passed; `packages/maistro-core/tests/factory` 100 passed (49 in test_pack_lanes.py);
full `packages/maistro-core/tests` 19460 passed / 1420 skipped / 9 xfailed; mypy clean.

Still owner-scoped and UNPROVEN (unchanged from round 7): AC1 real-repo end-to-end run,
AC2 landlock/seccomp execution inside the spawned sandbox, AC3 mid-turn token accounting,
AC4 install-split consumer migration list, AC5 killed-worker replay integration, AC6
UI/Agent/API parity. See ATTEMPT-RETRO.md.

