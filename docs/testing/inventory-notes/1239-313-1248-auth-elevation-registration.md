---
inventory-delta:
  packages/maistro-core/tests: +10
  packages/hive-conductor/backend/tests: +6
---
# Issues #1239, #313, #1248 — task-scoped elevation and registration integrity

Adds 16 regression tests across `maistro-core` (+10) and `hive-conductor` (+6):

- `packages/maistro-core/tests/security/test_elevation_grants.py` (+6): task-scoped
  `ElevationGrant.is_valid`, unbound-grant fail-closed for task-scoped actions,
  scoped-2FA task+args binding, blank `task_id` rejection, audit `task_id`
  recording, and `Sentinel.authorize(..., task_id=...)` isolation.
- `packages/maistro-core/tests/security/test_elevation_durable.py` (+3): durable
  SQLite and PostgreSQL `task_id` persistence across restarts and idempotent
  SQLite schema upgrade for legacy `elevation_grants` rows.
- `packages/maistro-core/tests/identity/test_principal_legacy_dict.py` (+1):
  task-scoped `Principal.has_permission(..., task_id=...)` isolation.
- `packages/hive-conductor/backend/tests/test_auth_routes.py` (+4): HTTP
  middleware + `/v1/auth/elevate` task-bound elevation isolation (task A vs task
  B, missing/fabricated/foreign/blank/conflicting task IDs, ungranted permission,
  terminal/delete revocation, and missing/expired TTL fail-closed).
- `packages/hive-conductor/backend/tests/test_registration_policy.py` (+2):
  expired-invitation exclusion from `pending_invitations` (#313) and concurrent
  distinct invitations racing case variants of one username (#313, #1248).
