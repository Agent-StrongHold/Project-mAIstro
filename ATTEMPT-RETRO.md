## What I tried
- Created `maistro.factory.pack_lanes` module implementing the pack-driven lane contract for issue #2826
- Defined core data structures: `PackLaneState`, `PackLaneBudget`, `PackLaneReceipt`, `PackLaneSpec`, `PackLane`
- Implemented budget ledger with tokens, micro-USD, wall-time tagged by Workspace/Project/Goal/Run/pack/model
- Integrated with existing systems: Pack instantiation (maistro.extensions.packs), Blast Door sandbox (maistro.sandbox), quota tracking (maistro.quota), child Runs (maistro.runs)
- Added factory function `create_pack_lane` for validated spec creation
- Added comprehensive unit tests in `test_pack_lanes.py` (13 tests covering budget, spec, receipt, state, errors)
- Fixed mypy type errors for GraphSnapshot, WorkloadPolicy, IsolationTier
- Fixed ruff linting issues (import sorting, unused variables, formatting)

## What worked
- All factory tests pass (64 tests including 13 new pack lane tests)
- All sandbox tests pass (257 passed, 40 skipped)
- All pack contract tests pass (134 tests)
- mypy type checking passes on the new module
- ruff linting and formatting passes
- Integration with existing Pack, Sandbox, Quota, Runs systems verified via imports

## What didn't
- The `PackLane._execute_with_budget_and_permissions` method was a stub - full execution integration with the canonical Run/NodeRun/Attempt spine requires additional dependency injection and sandbox integration
- Blast Door integration tests (network deny, write outside allowlist, credential unreadable, exec deny, SIGKILL cleanup) are not yet implemented as integration tests
- Budget enforcement mid-turn with truthful receipt requires integration with the quota tracker and invocation accounting
- Quota stop corruption protection not yet implemented
- Attempt reclamation per ADR-082826-08f0 not yet implemented
- UI/Agent/API behavioral parity not yet tested

## What might work next
1. Implement the core execution loop in `PackLane._execute_with_budget_and_permissions` with budget checks before each Attempt
2. Implement tool permission enforcement (allowed_tools vs permission decisions)
3. Integrate with `maistro.runs.store` for actual child Run creation and Attempt tracking
4. Add integration tests for Blast Door conformance (using existing sandbox test patterns)
5. Add budget exhaustion tests that verify truthful receipt emission
6. Add quota stop tests that verify receipt integrity
7. Add Attempt reclamation tests per ADR-082826-08f0
8. Add end-to-end test running a first-party pack through a lane on a real repository
