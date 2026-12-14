Based on my investigation, the _find_approval method is not directly named in the codebase. Instead, it's implemented as the `find_effect` method in the `ApprovalStore` interface and its implementations.

The `find_effect` method is defined in the `ApprovalStore` protocol in `/home/dev/Git/wt/auto-2886-2886-should-run-scoped-unattended-effects-be/packages/maistro-core/src/maistro/capabilities/approval_store.py` at lines 284-308, and implemented in three classes:

1. `InMemoryApprovalStore` (lines 628-308) - uses an in-memory dictionary to store approvals
2. `SqliteApprovalStore` (lines 744-772) - uses SQLite database for persistent storage
3. `PgApprovalStore` (lines 947-975) - uses PostgreSQL database for persistent storage

The method signature is:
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

This method is used to look up existing approvals for a specific effect identity (composed of run_id, node_run_id, binding_id, effect_key, and optionally effect_scope).

The reconciliation process in the `InvocationExecutionService` uses `_require_reconcilable` to check if an invocation is still eligible for reconciliation, but the actual approval lookup would be done via the `find_effect` method when checking if an effect already has an approval that would prevent reconciliation.

The connection point is that when reconciliation is attempted, the system needs to check if there's an existing approval for the effect that would make reconciliation unnecessary or indicate that reconciliation is required.