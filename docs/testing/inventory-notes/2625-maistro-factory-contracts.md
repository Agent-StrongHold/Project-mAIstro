---
inventory-delta:
  packages/maistro-core/tests: +51
---
# Issue #2625 maistro-factory contract leaves

The maistro-factory featureset lands its first surface: pure machine-contract
predicates under `packages/maistro-core/src/maistro/factory/` encoding the
five scar fix-classes from issue #2625 (contract-based certification,
dependency gates over machine state, finish_reason-based completion,
provisioning-mandatory provider bindings, close-at-merge reconciliation).

Test additions (one module per scar class, plus a surface boundary module):

- `packages/maistro-core/tests/factory/test_dependency_gates.py` (10 tests)
- `packages/maistro-core/tests/factory/test_completion.py` (10 tests)
- `packages/maistro-core/tests/factory/test_provider_bindings.py` (5 tests)
- `packages/maistro-core/tests/factory/test_certification.py` (13 tests)
- `packages/maistro-core/tests/factory/test_ledger_reconcile.py` (8 tests)
- `packages/maistro-core/tests/factory/test_package_surface.py` (5 tests)

51 collected node IDs total (parametrize expanded), verified with
`uv run pytest packages/maistro-core/tests/factory --collect-only -q`.
The new modules are classified as inactive contract leaves in
`scripts/check-reachability.py` per the #1893 precedent; the runtime consumer
is a separately reviewed Factory product slice.
