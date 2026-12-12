---
inventory-delta:
  packages/maistro-core/tests: +42
---
# auto-2826-2826-pack-driven-lanes-a-child-run-d821

The delta is the new `packages/maistro-core/tests/factory/test_pack_lanes.py`
suite for issue #2826 (pack-driven lanes): 42 tests, no tests removed
elsewhere, so the whole delta is additive.

- 13 data-contract tests (budget/spec/receipt/state/errors/factory) landed with
  the first scaffolding commit of this branch and were never recorded — they
  are the +13 the suite-inventory check first flagged.
- 29 tests added with the real execution-loop implementation: admission
  resolving the pack graph asset through the canonical `create_run` seam; the
  budget ledger accumulating per-Attempt usage and stopping at the ceiling
  before the next Attempt with a truthful receipt; the fleet quota gate
  hard-stopping with its own receipt without corrupting another lane's; the
  tool permission gate denying fail-closed on an empty or narrower allowlist;
  sandbox teardown routed through the backend handle that spawned the
  instance; lapsed-lease Attempt reclamation via the store's canonical
  `reclaim_expired_attempt` (live leases left to resume, terminal attempts
  untouched); and one end-to-end lane run against the reference
  `InMemoryRunStore` — a real parent Run, the pack graph instantiated as the
  child Run's Graph, the child Run walking the canonical lifecycle to
  COMPLETED with two durable NodeRuns beneath it.
