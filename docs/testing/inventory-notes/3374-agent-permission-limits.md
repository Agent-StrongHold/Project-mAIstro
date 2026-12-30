---
inventory-delta:
  packages/maistro-core/tests: +9
---

# Delegated agent permission limits (#3374)

- `tests/workspaces/test_agent_permission_limits.py` (+9): permission, tool and
  memory refusal; always-ask and user approval rules; real-money budget and
  split spend; model budget; unclassified actions; narrowing before the next
  effect; a task agent drawing on its parent's budget; and a governed
  invocation that refuses before the provider runs.
