---
inventory-delta:
  packages/maistro-core/tests: +4
---

# Grants DDL self-provisions on PostgreSQL without the spine (#3244)

`tests/workspaces/test_workshop_agent_delegation.py` gains
`TestPgGrantSchemaSelfProvisioning` (3 tests): a bare throwaway PostgreSQL
database (new shared helper `maistro.testing.postgres.temp_postgres_database`)
provisions `canonical_workshop_agent_grants` through `ensure_schema()` with
**no** foreign key to the absent `canonical_workspaces` (asserted through
`pg_constraint`); a database holding the spine (migration 019's shape) gets
the migration-079-identical DDL with the `ON DELETE CASCADE` foreign key,
proven by `confdeltype = 'c'` plus an actual workspace-delete cascade; and a
divergence guard holds `POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA` to
`POSTGRES_WORKSHOP_AGENT_GRANTS_SCHEMA_NO_SPINE` plus exactly the `REFERENCES`
clause so the two constants cannot drift. The PG legs skip without
`MAISTRO_TEST_PG_DSN` and refuse to skip under `MAISTRO_REQUIRE_PG_LEGS`,
matching the suite's existing convention.

`tests/events/test_container_pg_durable_events.py` gains
`test_container_wires_on_a_bare_pool_the_spine_has_not_reached`: the exact
`create_container(_config(), pg_pool=...)` call the durable-events CI job
failed on, replayed against a temp database holding the event schema and no
alembic spine — wiring must succeed and expose a `PgWorkshopAgentGrantStore`.
Skips without `MAISTRO_TEST_DATABASE_URL` under the file's existing
convention.

The recording-pool wiring tests now assert the `_NO_SPINE` DDL constant: the
fake pool answers the new spine probe like a bare database, which is the
shape those tests always simulated.
