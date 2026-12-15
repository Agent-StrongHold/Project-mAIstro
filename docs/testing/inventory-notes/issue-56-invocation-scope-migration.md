---
inventory-delta:
  tests/: +2
  packages/maistro-core/tests: +14
  packages/hive-conductor/backend/tests: +17
---

# Invocation scope migration

Two parametrized cases exercise the scope constraint, existing-row default,
logical-effect uniqueness, and migration up/down on SQLite and PostgreSQL.
Six core cases cover node wire compatibility, run round-trip, and invalid identities.
Two store cases exercise run-scope round-trip and SQL checks on SQLite and PostgreSQL.
Three cases cover run-scoped model egress, binder isolation, and approval refusal.
Seven Hive cases cover evaluator correlation and missing or out-of-scope authority.
Four more cover the substrate judge's admitted, refused and diagnostic paths and
JSON-store workflow listing. Two cases pin graph fallback refusal and ensure the
production graph facade does not pass the raw builder. One case verifies that
concurrent scores with different canonical scope cannot join a shared call;
one confirms missing canonical scope persists no verdict.
