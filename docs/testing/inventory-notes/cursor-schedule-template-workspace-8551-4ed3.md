---
inventory-delta:
  packages/hive-conductor/backend/tests: +8
  packages/maistro-core/tests: +27
---
# cursor-schedule-template-workspace-8551-4ed3

Schedule Workspace isolation and per-firing authority (#3344). Core gained
ten tests covering foreign-template refusal, shared read-only templates,
membership, role, project, budget, contributor firing, and pause-reason
retention, then four more covering actor parsing, identical shared
re-registration, Workspace Agent firing, missing project and Workspace
rows, and the agent budget pause. The GraphTemplate store suite gained
three parametrized cases (memory, SQLite, PostgreSQL) for shared listing
and read-only writes, and three more for promoting a persisted seed to a
shared template. Those additions are the +23. Hive replaced the old
foreign-template reuse case with a refusal case and added one
shared-template firing case, then two more cases: a bundled seed fires in
a second Workspace, and a previously persisted unshared seed is promoted
before that foreign fire. Five further cases cover the Hive pause path:
membership loss on the evaluate and manual-fire doors, an unknown project,
a missing canonical row, and a schedule with no mission template. Those
Hive additions are the +8. Four further core cases cover the bundled-seed
promotion on the schedule admission path: a missing seed is registered
shared and fires in another Workspace, a legacy unshared seed is promoted
before that foreign fire, a private template that reused the seed id stays
private, and an unknown id or pinned version is left alone. Those four
bring the core delta to +27.
