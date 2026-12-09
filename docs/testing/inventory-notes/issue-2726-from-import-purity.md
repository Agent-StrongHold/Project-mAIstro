---
inventory-delta:
  packages/maistro-core/tests: +6
---
# Issue #2726: close the AC5 parent-import blind spot

At starting candidate `ac55f5760bb16d5a31631607f45946f154c4b667`, the
commercial-purity detector returned no violations for `from maistro import
referral`, `from maistro.protocols import coins`, and `from .. import adoption`.
It checked only `ImportFrom.module`, omitting the imported child names.

Added six parametrized cases to
`packages/maistro-core/tests/fitness/test_graph_runtime_commercial_purity.py`:
absolute imports with aliases, relative imports with/without a parent module,
nested modules, and package `__init__.py`. Each asserts the exact forbidden
child path and includes allowed provider-quota, governance-promotion, and
coinswarm child imports to prevent false positives. All six failed against
the original detector before the repair. The existing tests are preserved.

The detector now checks both the resolved parent and each non-star original
child name (not its alias). This is conservative name-based static evidence:
Python syntax alone cannot distinguish an imported submodule from an attribute.
It does not resolve re-exports, transitive imports, or dynamic imports, and does
not certify the commercial production funnel. No production authority, policy,
quality ledger, or inventory baseline changes are part of this repair.

Validation results and remaining acceptance gaps are recorded in
`docs/testing/issue-2726-from-import-validation.md`.
