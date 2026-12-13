# Issue #2826: focused writer revalidation

Snapshot: issue #2826 only, HEAD `38fc3a7de0eebc4368e8d89d54b7ace55397a7df`, assigned base `45850601b46e9afdbef7790ebf71b769ce264179`. Initially clean. No GitHub refresh, mutations, ledger edits or production edits.

## Supplied evidence inspected

Job `8070b527628145c39d0fd63807b84204`: check-0 dependency sync successful; check-1 lint passed; check-2 format passed (7971 files); check-3 lane tests 49 passed; check-4 core inventory 20911 unique tests matches. These logs establish mechanics, not product acceptance.

## Production acceptance inspection

- AC1 UNVERIFIED: `rg -n 'PackLane\(|create_pack_lane_spec\(|pack_lanes' packages/*/src --glob '*.py'` finds only the factory export. No production composition root constructing the lane was found. No real-repository first-party pack execution demonstrated.
- AC2 UNVERIFIED: `pack_lanes.py:626-643` delegates a request containing no sandbox instance/backend. The instance is spawned at 563-586 and destroyed at 705-713, but no execution binding exists. Tests use FakeSandboxBackend (test_pack_lanes.py:120), not kernel denial or SIGKILL/mount cleanup evidence.
- AC3 UNVERIFIED: `pack_lanes.py:643-656` extracts usage after runner return. Mid-turn enforcement is delegated by a ceiling snapshot, not implemented by a production consumer. Missing metrics default to zero at 199-217. Exception mapping is not proof of consumed usage or fleet receipt integrity.
- AC4 UNVERIFIED: issue's unnamed install-split consumer list is unresolved. Do not invent consumers or infer migration from passing tests.
- AC5 UNVERIFIED: reclaim helper and fake-store tests do not demonstrate killed-worker durable replay and terminal/resumed reconciliation.
- AC6 UNVERIFIED: no UI/Agent/API lane composition root found. No parity execution or owner walkthrough supplied/proven.

## ADR reconciliation

ADR-081226-a66b owns Run -> NodeRun -> Attempt state and recovery; a repair must not introduce another scheduler or execution authority. ADR-093 requires autonomous tier 2 or better, overriding the issue's weaker Linux-only isolation wording. The next implementation must bind the canonical physical executor to the selected sandbox and Invocation accounting, not merely add an import to change reachability classifications.

## Gate diagnosis

The supplied `integration-scope: in_progress` is not a failing assertion. `.github/workflows/integration-scope.yml:100-184` polls specialized remote checks, fails closed on failed/missing evidence, and cannot be proven complete from a local classifier. No workflow weakening justified.

Fresh commands (all exit 0):
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1196 reviewed identities, 1196 findings; no unbanked identity. No ledger amendment justified.
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 100 passed, one anyio deprecation warning. These remain contract tests, not production acceptance.
- `uv run python scripts/check-model-egress.py`: unchanged 16 callers, including `9 reachable escape(s) awaiting #56 migration`; no-expansion is NOT zero raw model HTTP proof.
- `uv run ruff check .`; `uv run ruff format --check .`: clean.
- `uv run python scripts/check-execution-lifecycles.py`: 19 classified/discovered lifecycles.
- `uv run python scripts/check-convergence-matrix.py`: 52 subsystems classify 1618 modules.
- `uv run python scripts/check-reachability-dispositions.py`: 75 modules dispositioned.
- Ran integration-scope classifier and required-check resolver on the exact assigned base-to-HEAD diff: requires docker-build, hive-conductor-e2e, hive-conductor-e2e-ui, wheel-imports. Remote completion UNVERIFIED; no re-fetch performed.

No tests added/changed; inventory delta unnecessary. Full core suite not rerun; scoped factory tests executed. Driver core inventory log independently inspected (20911 identities).

Disposition: NEEDS-DEEP-REVIEW. Checked 1, done 0 product repairs, skipped 0, errors 0 local validation commands. Production acceptance and owner walkthrough remain UNVERIFIED. Next: define/authorize the canonical composition root and install-split consumer list, then implement sandbox-bound execution with streaming Invocation usage and meaningful Linux isolation/crash/parity integration tests. This is an evidence-only handoff, not integration approval.
