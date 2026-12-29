---
inventory-delta:
  packages/maistro-core/tests: +98
  packages/maistro-server/tests: +8
---

# Server-held delegation keys and renewal (#3373)

- `tests/workspaces/test_delegation_custody.py` (+95): key custody, renewal,
  rotation, opt-out, resumed admission, and refusal audit on memory, SQLite
  and PostgreSQL. The four admission-audit cases are collected once per
  backend. The refusal-failure case is also collected once per backend.
  The opt-out case is collected once per backend, and the
  single-connection PostgreSQL write is collected once.
- `tests/api/test_agent_custody_api.py` (+8): public key rotation, access
  opt-out, the grant route issuing a chain, a grant refused while access
  is off, and chain issuance failing after the grant is stored.
- `tests/workspaces/test_workshop_agent_delegation.py` and
  `tests/api/test_workshop_agent_grants_api.py` keep their collected counts.
  Their admission legs now use stable agent IDs and server-held keys.
