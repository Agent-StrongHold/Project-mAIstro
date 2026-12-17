---
inventory-delta:
  packages/hive-conductor/backend/tests: +204
---
# 3091-hive-coverage-tests

Adds 204 collected tests in `packages/hive-conductor/backend/tests` for the Hive backend files the scaling change touches. They exercise the session principal cache (expiry, capacity, eviction on invalidation events and on listener reconnect), PostgreSQL-backed session resolution and the auth middleware over HTTP (accepted and refused requests, activity sliding, elevation, audit rows), the shared auth rate limiter on the login and OAuth routes, the PostgreSQL conductor backend and its synchronous facade, direct multi-pod store persistence, the three event fanout tiers and the event stream generator, and the Foundation PostgreSQL start and stop paths, the setup marker read-back on PostgreSQL, review patch application against a real git checkout, and background-service shutdown. `tests/_scaling_pg_double.py` is a shared in-memory PostgreSQL double for these suites and collects no tests itself.
