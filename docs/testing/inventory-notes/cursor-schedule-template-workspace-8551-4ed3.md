---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +20
---
# cursor-schedule-template-workspace-8551-4ed3

Schedule Workspace isolation and per-firing authority (#3344). Core gained
ten tests covering foreign-template refusal, shared read-only templates,
membership, role, project, budget, contributor firing, and pause-reason
retention, then four more covering actor parsing, identical shared
re-registration, Workspace Agent firing, missing project and Workspace
rows, and the agent budget pause. The GraphTemplate store suite gained
three parametrized cases (memory, SQLite, PostgreSQL) for shared listing
and read-only writes. Those additions are the +20. Hive replaced the old
foreign-template reuse case with a refusal case and added one
shared-template firing case, for +1.
