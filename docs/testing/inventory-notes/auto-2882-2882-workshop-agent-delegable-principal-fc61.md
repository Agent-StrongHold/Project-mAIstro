---
inventory-delta:
  packages/maistro-core/tests: +36
---
# auto-2882-2882-workshop-agent-delegable-principal-fc61

## What moved and why

+36 node IDs in `packages/maistro-core/tests`, all from the new
`tests/workspaces/test_workshop_agent_delegation.py` (#2882, Workshop Agent
delegable principal):

- One `TestWorkshopAgentGrantModel` class with 3 tests (blank-identity
  refusal, task-service-principal refusal, model invariants; the blank-field
  case is parametrized ×3).
- One `TestWorkshopAgentDelegationConformance` class with 10 async tests,
  each parametrized over the three canonical grant-store backends
  (`memory` / `sqlite` / `postgres`) by the module-level `harness` fixture:
  10 × 3 = 30 node IDs. The `postgres` leg skips without
  `MAISTRO_TEST_PG_DSN` but still collects (recorded at collection time,
  matching how this suite's other PG-parametrized siblings are counted).

No existing test was removed or renamed; the +36 is purely additive. The
schema-parity, migration-chain, and installed-base tests that reference
revision 077 are edits inside already-counted node IDs, so they move no
counts.

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->
