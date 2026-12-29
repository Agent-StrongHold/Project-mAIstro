---
inventory-delta:
  packages/maistro-core/tests: +83
  packages/maistro-server/tests: +8
---

# Server-held delegation keys and renewal (#3373)

- `tests/workspaces/test_delegation_custody.py` (+83): key custody, renewal,
  rotation, opt-out and resumed admission on memory, SQLite and PostgreSQL.
  The opt-out case is collected once per backend, and the single-connection
  PostgreSQL write is collected once.
- `tests/api/test_agent_custody_api.py` (+8): public key rotation, access
  opt-out, the grant route issuing a chain, a grant refused while access
  is off, and chain issuance failing after the grant is stored.
