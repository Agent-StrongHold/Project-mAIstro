---
inventory-delta:
  packages/maistro-core/tests: +11
  packages/maistro-server/tests: +1
  tests/: +1
---

# Run creation rechecks Workspace membership (#3343)

- `packages/maistro-core/tests` (+8): memory and SQLite refuse an outsider and
  a removed member; a current member and the Workspace's own Agent can admit;
  SQLite admits that Agent on the insert connection; PostgreSQL rechecks
  membership in the insert and on an effect claim. Helper refusals, a Run
  store without a Workspace binder, and the queue's effective Workspace
  cover the remaining admission branches.
- `packages/maistro-server/tests` (+1): two new HTTP cases prove default-install
  admission for a member and refusal without membership. Older scope-key cases
  were rewritten around that membership check, for a net gain of one.
- `tests/` (+1): `WORKSPACE_SCOPE_KEY` and `TASK_DELEGATION_KEY` are gone from
  core, `maistro-server`, and deployment config.
