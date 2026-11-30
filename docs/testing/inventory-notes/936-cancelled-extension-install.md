---
inventory-delta:
  packages/maistro-core/tests: +2
---
# Cancelled extension activation remains auditable and recoverable (#936)

Adds two parametrized cases in `extensions/test_install_lifecycle.py` (first
install and upgrade). An event-synchronized host loader is cancelled through
its installing asyncio task. Cancellation must propagate unchanged while the
existing install service records `FAILED`, retains actor/scope/version/reason
in its audit trail, preserves the prior active version (or no active version),
and allows retry only with the same artifact and frozen grant.

No tests are removed or renamed. This is an in-memory activation-service
regression, not proof of process-crash recovery, loader-side-effect rollback,
durable activation state, or complete M9 milestone acceptance.
