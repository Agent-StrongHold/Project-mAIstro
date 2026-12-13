# Issue #2826 repair snapshot

Scope frozen: issue #2826 only, starting HEAD 5301aee2b3f58f09dfce6982e157e1ce1eecc3cb, supplied job 3d891315fc1f4b2f8a6c58010e05bd9f and its five check logs. No GitHub mutations or enumeration. Assigned worktree was clean at start.

Writer assumption: this is the explicitly permitted vulture-ledger repair round; no other grant/ledger edits are authorized. Acceptance must be checked, not inferred from prior attempts. Production wiring across other issues is not implicitly authorized.

Checkpoint: all five supplied logs inspected: dependency sync, lint, format, 49 lane tests and inventory (20889) pass. Fresh requested exact vulture command exits 0: 1196 reviewed identities -> 1196 findings, no unbanked identity. No ledger amendment is warranted. Fresh `uv run pytest packages/maistro-core/tests/factory -x -q`: 100 passed; `uv run ruff check .` and `uv run ruff format --check .`: pass. No tests added, so no inventory delta needed.

Production evidence: pack_lanes.py:588-615 passes budget and permission callback but no sandbox instance to the runner; usage accumulates only after it returns. Reclaim helper at :710-724 calls store reclaim without canonical lifecycle reconciliation. These are actual incomplete feature behavior, not proof of current CI gate debt. Previous authorization-only blockers must not be repeated as current evidence.

Final focused gate results: execution-lifecycles, convergence-matrix, reachability, reachability-dispositions and model-egress all exit 0 with workflow arguments. Model-egress explicitly reports `9 reachable escape(s) awaiting #56 migration`; passing means no expansion, not zero raw HTTP. Source search across packages finds only factory exports and the factory function definition, no production lane construction. scripts/check-reachability.py:103 deliberately excludes pack_lanes as an inactive contract leaf.

## Acceptance assessment
- AC1 UNVERIFIED: no reachable production lane construction or real-repository first-party pack walkthrough. Passing egress ratchet does not execute a lane.
- AC2 UNVERIFIED: request at pack_lanes.py:588-596 has no sandbox handle; runner at :605 is unconstrained by the spawned sandbox. Tests use FakeSandboxSelector, not Linux escape/SIGKILL integration.
- AC3 UNVERIFIED: usage added only after runner returns (:605-620). test_pack_lanes.py:729-746 raises an injected exception, consumes no actual Invocation usage and expects no Attempt identity; it does not prove a truthful mid-turn ledger.
- AC4 UNVERIFIED: install-split consumer list is not identified in the assigned issue; no migration proof.
- AC5 UNVERIFIED: :710-724 reclaims without AttemptLifecycleReconciler; no killed-process/reopened-store replay proof. ADR-082826-08f0 requires reconciliation through the canonical lifecycle seam.
- AC6 UNVERIFIED: no UI/Agent/API production composition root or parity test found.

ADR reconciliation: ADR-093 requires at least user-space-kernel isolation for unattended execution, not merely Linux Landlock/seccomp. ADR-082826-d9f5 keeps RunStore as sole execution authority; do not add a competing lane scheduler or store to make the feature reachable.

Disposition: NEEDS-REPAIR for issue acceptance, not a current vulture failure. No source, test, grant or quality-ledger edits are justified by the requested gate evidence. A production implementation spanning canonical runner/sandbox/Invocation/recovery and caller integration is needed; the earlier work must not be presented as acceptance-complete. Owner walkthrough and merged-commit acceptance evidence remain UNVERIFIED. `integration-scope: in_progress` is not a failed command and remote completion was not refreshed.

Progress: checked 1, validation done 1, feature repairs done 0, skipped 0, errors 0. Next: implement canonical production integration with real Linux/process-death tests, without weakening scanner exclusions or adding debt grants. This round changes only this evidence note and the mandatory retrospective.
