---
inventory-delta:
  packages/maistro-core/tests: +79
  packages/maistro-server/tests: +5
---

# Server-held delegation keys and renewal (#3373)

- `tests/workspaces/test_delegation_custody.py` (+79): key custody, renewal,
  rotation, opt-out and resumed admission on memory, SQLite and PostgreSQL.
- `tests/api/test_agent_custody_api.py` (+5): public key rotation, access
  opt-out, and the grant route issuing a chain.
