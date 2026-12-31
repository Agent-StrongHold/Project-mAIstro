---
inventory-delta:
  packages/maistro-core/tests: +34
  packages/maistro-server/tests: +4
---
# User-managed Workspace budgets (#3339)

- `packages/maistro-core/tests` (+34): create/read/change/remove, spend kept on
  a limit change, atomic reserve that names the exhausted budget, coverage-only
  matching, child draw from parent, Agent cannot raise a limit, unpriced money,
  skipped setup, SQLite restart, combined period, deleted budget, user price,
  period windows, container wiring, PostgreSQL parity, and the remaining
  admission, store, and wiring branches.
- `packages/maistro-server/tests` (+4): contributor CRUD and usage, member
  read-only, refusals, and admin/cross-Workspace access.
