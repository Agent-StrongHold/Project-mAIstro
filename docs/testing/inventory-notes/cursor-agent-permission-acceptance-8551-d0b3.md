---
inventory-delta:
  packages/maistro-core/tests: +4
---
# cursor-agent-permission-acceptance-8551-d0b3

- `tests/quota/test_agent_hold_ledger.py` (+2): SQLite and PostgreSQL agent
  holds reserve, settle, release, re-hold, and charge once.
- `tests/workspaces/test_agent_permission_acceptance.py` (+2): replayed holds,
  unheld charges, a refused hold, a failed provider call that releases the
  hold, and a gate that cannot release.
