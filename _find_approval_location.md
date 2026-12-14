The _find_approval method is implemented as `find_effect` in the `ApprovalStore` interface and its concrete implementations:

1. **Location**: Defined in `/home/dev/Git/wt/auto-2886-2886-should-run-scoped-unattended-effects-be/packages/maistro-core/src/maistro/capabilities/approval_store.py` at lines 284-308 (Protocol) and implemented in:
   - `InMemoryApprovalStore` (lines 628-308)
   - `SqliteApprovalStore` (lines 744-772) 
   - `PgApprovalStore` (lines 947-975)

2. **Method signature**:
```python
async def find_effect(
    self,
    *,
    run_id: str,
    node_run_id: str,
    binding_id: str,
    effect_key: str,
    effect_scope: str | None = None,
) -> DurableApproval | None:
```

3. **Connection to reconciliation**:
   - The `InvocationExecutionService` (and `GovernedInvocationExecutionService`) receives an `ApprovalStore` instance via the `CapabilityEffectContext`
   - During reconciliation, the system checks if there's an existing approval for the effect using `find_effect`
   - This determines whether reconciliation is needed or if the effect is already approved
   - The `_require_reconcilable` method in `InvocationExecutionService` ensures reconciliation only proceeds on eligible invocations (not actively running/dispatched)

4. **Key connection point**: The `GovernedInvocationExecutionService` uses the `approval_store` to check for existing approvals that would affect reconciliation eligibility, while `_require_reconcilable` ensures we don't reconcile active/in-progress invocations.

This design ensures that approval checks and reconciliation eligibility checks are properly separated but coordinated through the same governance framework.