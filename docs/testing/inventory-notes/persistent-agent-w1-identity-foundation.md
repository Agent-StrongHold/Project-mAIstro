---
inventory-delta:
  packages/maistro-core/tests: +32
---
# persistent-agent-w1-identity-foundation

Delta-key note: the original front matter recorded the sub-path
`packages/maistro-core/tests/agents`, which has no collection recipe in
`scripts/check-suite-inventory.py` (the ledger gates suite keys, and the
`maistro-core/tests` recipe already collects this subdirectory). The key was
repaired to the parent suite in the #3196 production-wiring change; the
count is untouched.

Added three test files under `packages/maistro-core/tests/agents/` (+32 test
functions, 68 collected items with the PostgreSQL legs enabled, 0 removed) for
the W1 PersistentAgent identity foundation (GitHub #3231, epic #3220; spec
`docs/architecture/persistent-agent.md` §3.1/§3.3/§12.5; source
`packages/maistro-core/src/maistro/agents/persistent/`; Alembic migration
`083_persistent_agents`).

- `test_persistent_agent_store_conformance.py` (+18) — ONE parametrized
  conformance suite run across all three persistent-agent store backends
  (in-memory reference, SQLite twin, PostgreSQL twin), mirroring the User and
  agent-session store suites. Every backend carries a real canonical
  `UserStore`, so the identity door's owner validation is exercised through
  real user-store paths.
- `test_persistent_agent_identity.py` (+9) — identity invariants needing
  their own shape: restart idempotence over a fully closed then reopened
  SQLite file, the team-owner payload round-trip (schema team-compatible,
  AC-56) plus its reference-door refusal, model-level blank-field refusals,
  the pinned §12.5 v1 transition table, wiring backend selection (memory
  warning / SQLite / PostgreSQL), and in-memory concurrent `ensure`.
- `test_persistent_agent_pg_schema_agreement.py` (+5) — migration 083 vs
  `ensure_persistent_agent_schema` DDL held to one real-server catalogue
  (columns, PKs, indexes), mirroring
  `tests/users/test_user_pg_schema_agreement.py`; names the partial unique
  index `uq_persistent_agents_personal_owner` as the exactly-one invariant.

Coverage (conformance, all three backends):

- Create/read: agents start ACTIVE (no caller-supplied status), the whole
  record round-trips through a freshly opened durable store, `get`/`exists`
  answer `None`/`False` for missing ids, reads never create (the inverse of
  "restarting never creates a new identity"), `list_for_owner` scopes to the
  owner with limit/offset/limit=0 semantics.
- The identity door: exactly one personal agent per user (`PersonalAgentAlreadyExists`
  on a second create, first agent stands), duplicate `agent_id` refused as a
  distinct error (unique-violation translated by constraint identity — the
  PK refusal is not the owner invariant), `team` owner fails closed
  (`TeamOwnerUnavailable`, no row born), bogus owner id fails closed
  (`OwnerUserNotFound`), disabled/deleted owner fails closed
  (`OwnerUserDisabled` carrying the status) for both `create` and
  `ensure_personal_agent`.
- Idempotence and the race: `ensure_personal_agent` returns the same
  agent_id across repeated calls, changed create-path inputs (identity
  immutable: first caller's org stands), and a freshly reopened store;
  `asyncio.gather` of 8 concurrent `ensure` calls yields one agent_id and
  one row (unique index = race guard: one winner, losers re-read).
- Lifecycle (§12.5 v1 subset): pause↔resume and hibernate→wake round-trip
  through a reopened store; same-status is a no-op; paused↔hibernating
  direct moves are refused (`InvalidAgentTransition` naming current and
  requested); DISABLED reachable from every live state and terminal
  (nothing leaves it; the row stays readable); `AgentNotFound` for
  set_status on a missing id.
- Identity immutability: a full lifecycle walk (pause, resume, hibernate,
  wake, pause, disable) moves only `status`/`updated_at` — agent_id, org_id,
  owner, configuration_ref, created_at never move, in the instance and
  across a reopened store.

Runtime paths: real `aiosqlite` file databases (fresh connection per
`store()`; the restart case closes the first connection entirely before
opening the second); PostgreSQL legs run against `MAISTRO_TEST_PG_DSN` via
`maistro.testing.postgres.postgres_dsn` (skips when unset;
`MAISTRO_REQUIRE_PG_LEGS` makes absence loud); the schema-agreement test
renders migration 083 offline via `alembic --sql` (no connection) and
compares catalogues against `MAISTRO_TEST_DATABASE_URL`. The concurrent-race
case exercises the real partial unique index on the PostgreSQL leg (multiple
pool connections) and the operation lock on the in-memory/SQLite legs.
Pre-existing suite behavior untouched: the 1168 existing agents /
agent_session / users tests still pass alongside (1236 total in the targeted
battery).

Source: `packages/maistro-core/src/maistro/agents/persistent/`
(`model.py`, `store.py` Protocol + InMemory reference, `sqlite_store.py`,
`pg_store.py` with `ensure_persistent_agent_schema`, `wiring.py`,
`__init__.py`), advisory-lock key `0x6167_6e74` ("agnt") distinct from every
other store's key; Alembic revision `083`, down-revision `082`.
