## What I tried — bullets, concrete: files touched, commands run, key decisions.
- Examined InvocationExecutionService in `/home/dev/Git/wt/auto-2886-2886-should-run-scoped-unattended-effects-be/packages/maistro-core/src/maistro/capabilities/invocation.py` (lines 599-1640)
- Found `_require_reconcilable` method at lines 1064-1087 that raises `UnsafeEffectRetry` for active/in-progress invocations
- Identified `find_effect` method as the implementation of `_find_approval` in `/home/dev/Git/wt/auto-2886-2886-should-run-scoped-unattended-effects-be/packages/maistro-core/src/maistro/capabilities/approval_store.py` (lines 284-308 in Protocol, implemented in InMemoryApprovalStore, SqliteApprovalStore, and PgApprovalStore)
- Verified that `find_effect` uses effect identity (run_id, node_run_id, binding_id, effect_key, optional effect_scope) to locate existing approvals
- Confirmed `_require_reconcilable` is called with invocation snapshots before reconciliation in `reconcile_with_provider` method (lines 1100-1115)

## What worked — what held up, with the evidence you saw (commands/paths).
- The `_require_reconcilable` method correctly checks for active dispatches using `_PROCESS_ACTIVE_DISPATCHES` set and invocation status
- The `find_effect` method properly implements effect identity matching using the tuple (run_id, effect_scope or node_run_id, binding_id, effect_key)
- The reconciliation process correctly checks invocation revision matching before applying evidence (lines 1118-1124)
- All components appear to be properly integrated with the durable stores (InMemory, Sqlite, Pg) as intended

## What didn't — and why, with the exact error or symptom (quote it verbatim).
- No direct errors found during inspection, but the `_find_approval` method name itself was not explicitly referenced in the codebase - it's implemented as `find_effect` in approval_store.py
- No failed test runs or error conditions observed during static analysis

## What might work next — specific, actionable steps for a future attempt.
- Implement integration tests that verify the reconciliation process correctly refuses to reconcile active invocations
- Add test cases to validate that `find_effect` properly identifies existing approvals for the same effect identity
- Create a test scenario where an effect has an existing approval and verify reconciliation is appropriately skipped
- Ensure the `approval_store` is properly injected into the `GovernedInvocationExecutionService` during context creation

The key insight is that `_find_approval` (find_effect) is used to check for existing approvals that would make reconciliation unnecessary, while `_require_reconcilable` ensures we don't reconcile invocations that are still actively running or dispatching.