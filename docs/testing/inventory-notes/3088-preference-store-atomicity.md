---
inventory-delta:
  packages/maistro-core/tests: +9
---
# 3088-preference-store-atomicity

Nine node IDs added to `packages/maistro-core/tests/decisions/test_preference_store_twins.py`
(twenty-two collected before, thirty-one after) when the SQLite and PostgreSQL preference stores
made the versioned head save a single conditional statement and `reset_user` began forgetting only
that user's consolidated-session markers. Nothing was removed or moved between suites.

- `test_two_interleaved_writers_holding_one_version_cannot_both_win` (six node IDs: memory, SQLite
  and PostgreSQL, each with no row yet and with an existing row) pins that two writers holding the
  same expected version cannot both report success.
- `test_reset_forgets_that_users_consolidated_sessions_and_only_theirs` (three node IDs, one per
  backend) pins that a reset drops the user's markers and keeps other users'.

The PostgreSQL legs need `MAISTRO_TEST_PG_DSN` and skip without it. They are collected either way,
so the count does not depend on whether a server is present.
