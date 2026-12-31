---
inventory-delta:
  packages/maistro-core/tests: +23
---

# Delegated agent permission limits (#3374)

- `tests/workspaces/test_agent_permission_limits.py` (+23): permission, tool and
  memory refusal; always-ask and user approval rules, including spend; real-money
  budget, split spend, and charges that span runs; approved over-budget spend
  recorded against the next purchase; model budget on a `ModelChatRequest` and
  on completed usage; unclassified actions; narrowing before the next effect; a
  task agent drawing on its parent's budget; host capability winning over a
  caller's declared action; dead or overreaching agents; and governed
  invocations that refuse, ask, or charge before and after the provider runs.
