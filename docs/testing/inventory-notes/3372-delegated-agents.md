---
inventory-delta:
  packages/maistro-core/tests: +75
  packages/maistro-server/tests: +2
---

# Delegated agent IDs and authority records (#3372)

- `tests/workspaces/test_delegated_agents.py` (+75): ID encoding, limit
  containment, and the record contract on memory, SQLite and PostgreSQL.
- `tests/api/test_delegated_agents_api.py` (+2): owner management and isolation.
