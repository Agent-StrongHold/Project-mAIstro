---
inventory-delta:
  packages/maistro-core/tests: +78
  packages/maistro-server/tests: +19
---
# 2886-self-improvement-evaluation

Tests for the Workspace self-improvement flag and Run evaluation (ADR-122826-b452):

- `packages/maistro-core/tests/workspaces/test_self_improvement.py` covers the flag's
  default, owner-only changes, durability and loss of ownership.
- `packages/maistro-core/tests/workspaces/test_workspace_store_conformance.py` adds six
  cases proving every store revokes the grant when its enabler loses ownership.
- `packages/maistro-core/tests/runs/test_self_improvement.py` covers evaluation,
  per-scope evaluator Bindings, malformed judge output and its bounded retries,
  deduplication and the standing approval on run-scoped effects.
- `packages/maistro-server/tests/api/test_self_improvement_api.py` covers API
  authorization, error mapping and lifespan wiring.
