---
inventory-delta:
  tests/: +6
---
# cursor-credential-authority-grant-8551-0e5a

Adds 6 root tests for the credential-authority grant: an unauthorized ledger
addition still fails, a landed grant can authorize one new path, a candidate
grant does not authorize itself, the maistro-server credential route's
owner-scope and catalog-list checks, a provenance rejection fails closed, and
a non-list reachable section fails closed.
