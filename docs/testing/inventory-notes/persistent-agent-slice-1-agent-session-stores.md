---
inventory-delta:
  packages/maistro-core/tests: +15
---
# persistent-agent-slice-1-agent-session-stores

Delta-key note: the original front matter recorded the sub-path
`packages/maistro-core/tests/agent_session`, which has no collection recipe in
`scripts/check-suite-inventory.py` (the ledger gates suite keys, and the
`maistro-core/tests` recipe already collects this subdirectory). The key was
repaired to the parent suite in the #3196 production-wiring change; the
count is untouched.

Added `packages/maistro-core/tests/agent_session/test_agent_session_store_conformance.py`
(+15 tests, 0 removed) — ONE parametrized conformance suite run across all
three agent-session store backends (in-memory reference, SQLite twin,
PostgreSQL twin), mirroring `tests/users/test_user_store_conformance.py`.
Persistent-agent architecture slice 1 (`docs/architecture/persistent-agent.md`
§7 step 1; spec commit ffc24ca62e).

Coverage:

- Create/read: sessions start ACTIVE (no caller-supplied status), focus and
  config round-trip whole through a reopened durable store, `get_session`
  answers `None` for missing ids, `list_sessions_by_user` scopes to the user
  with created-order + id tiebreak, limit/offset/limit=0 semantics.
- Focus: whole-document replacement (not a patch), `updated_at` bump, config
  untouched; allowed while PAUSED (pause suspends the loop, not the record);
  refused on CLOSED with `InvalidTransition`.
- Lifecycle: pause/resume reversibility, same-status noop, `CLOSED`
  reachable only through `set_status`, CLOSED is terminal (both typed
  refusal attributes asserted), CLOSED rows stay readable.
- Actions: append-only (no update/delete surface on any backend, duplicate
  `action_id` refused, first write stands), newest-first ordering + `limit`
  + `limit=0`, refusal for a missing session (`SessionNotFound`).
- Ledger: chain order (oldest first; entry N's candidate is entry N+1's
  baseline), verdict/evaluation/`goal_id=None` round-trips, refusal for a
  missing session.
- Duplicate `session_id` refused with `AgentSessionError`.

Runtime paths: real `aiosqlite` file database reopened per leg (durability,
not dictionary behavior); PostgreSQL leg runs against `MAISTRO_TEST_PG_DSN`
via `maistro.testing.postgres.postgres_dsn` (skips when unset,
`MAISTRO_REQUIRE_PG_LEGS` guard makes absence loud). Ordering tests use
5 ms sleeps between appends so µs-resolution `created_at` values strictly
increase on every backend.

Source: `packages/maistro-core/src/maistro/agent_session/` (model.py,
store.py Protocol + InMemory reference, sqlite_store.py, pg_store.py with
`ensure_agent_session_schema`, `__init__.py`), advisory-lock key `0x7365_7373`
("sess") distinct from every other store's key.
