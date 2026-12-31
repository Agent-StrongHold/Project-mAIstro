---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
  packages/maistro-core/tests: +16
---
# cursor-schedule-template-workspace-8551-4ed3

Schedule Workspace isolation and per-firing authority (#3344). Core gained
ten tests covering foreign-template refusal, shared read-only templates,
membership, role, project, budget, contributor firing, and pause-reason
retention. The GraphTemplate store suite gained three parametrized cases
(memory, SQLite, PostgreSQL) for shared listing and read-only writes, which
is the rest of the +16. Hive replaced the old foreign-template reuse case
with a refusal case and added one shared-template firing case, for +1.
