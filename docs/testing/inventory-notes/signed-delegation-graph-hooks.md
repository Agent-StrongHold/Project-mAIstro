---
inventory-delta:
  packages/maistro-core/tests: +8
  packages/maistro-canvas/tests: +1
---

# Signed delegation for graph hooks (ADR-122826-8b40)

- `tests/graph/test_hooks.py` (+8): nine tests for signed triggers, reads,
  proposals, capability scoping and fail-closed paths replace the one refusal test.
- `tests/test_generation_hook.py` (+1): a signed delegate runs generation.
