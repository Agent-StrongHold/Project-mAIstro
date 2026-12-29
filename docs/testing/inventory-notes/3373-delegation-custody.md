---
inventory-delta:
  packages/maistro-core/tests: +33
  packages/maistro-server/tests: +2
---

# Server-held delegation keys and renewal (#3373)

- `tests/workspaces/test_delegation_custody.py` (+33): key custody, renewal,
  rotation, opt-out and resumed admission on memory, SQLite and PostgreSQL.
- `tests/api/test_agent_custody_api.py` (+2): public key rotation and access opt-out.
