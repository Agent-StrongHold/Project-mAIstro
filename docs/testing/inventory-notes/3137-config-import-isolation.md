---
inventory-delta:
  packages/maistro-core/tests: +10
---
# 3137-config-import-isolation (+10)

Issue #3137 ([PI-6]) removes the configuration back-import:
`maistro.config.database.require_database_url` formatted its "not a PostgreSQL
URL" refusal by lazily importing `_redact_url` from `maistro.container`, so
error formatting pulled the container's entire import cone into any process
that asked alembic about a sqlite runtime. The redactor moved to
`maistro.config.redaction`, below both config and container.

The new cases live in
`packages/maistro-core/tests/config/test_config_import_isolation.py` and split
by what each acceptance criterion needs:

- 2 fresh-process isolation proofs (child interpreter with a meta-path hook
  that *blocks* `maistro.container`, not an in-process `sys.modules` check,
  which sibling tests that import the container would defeat): the plain
  `import maistro.config` path, and the refusal path — error formatting is
  exactly where the back-import fired.
- 4 parametrized refusal cases exercising invalid URLs (`mysql://` with user
  and password, password-only `redis://`, one-slash `postgres:/`, and an
  unparseable bracket URL) against one planted secret sentinel, asserting the
  sentinel never reaches the message and the redacted form does.
- 3 parametrized fresh-process resolutions — empty, explicit SQLite, composed
  PostgreSQL — each asserting the exact resolved URL with the container
  blocked.
- 1 case pinning that the refusal interpolates exactly what the shared
  `redact_url` produces, so the config error and the container's redaction
  cannot drift apart.

No case removed, renamed, or unparametrized elsewhere; no other suite moved.
The redactor's own behavioral coverage is unchanged —
`packages/maistro-core/tests/test_container_database_config.py` keeps its
count, only its import line moved to the new canonical location.
