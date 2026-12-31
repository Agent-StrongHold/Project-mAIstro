---
inventory-delta:
  tests/: +4
---
# cursor-credential-authority-grant-8551-0e5a

Adds 4 root tests for the credential-authority grant: an unauthorized ledger
addition still fails, a landed grant can authorize one new path, a candidate
grant does not authorize itself, and the maistro-server credential route's
owner-scope and catalog-list checks.
