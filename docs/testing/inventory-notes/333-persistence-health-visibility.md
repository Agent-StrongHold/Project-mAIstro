---
inventory-delta:
  packages/hive-conductor/backend/tests: +18
---
# 333-persistence-health-visibility

## What changed

#333's remaining gaps at this head were visibility and mixed-authority
prevention, not the acknowledgement primitive (that landed with #1238/#1179
and was already pinned by `test_state_commit_acknowledgement.py`):

- `services/persistence_health.py` (new): a per-family witness the
  acknowledged-write paths call. It records initialization/write failures and
  per-family recovery state (`ok`/`init-failed`/`write-failed`/`recovered`) as
  outcome records — exception class and timestamp only, never the message,
  because `/health` is unauthenticated and refusal text can echo payloads.
- `services/model_store.py`, `services/settings_store.py`,
  `services/profile_store.py`, `services/registration_policy.py`: every
  acknowledged write (including deletes and conflict-safe inserts) runs inside
  the witness; the caller's typed failure is re-raised untouched.
- `services/foundation.py`: `_init_state` snapshots every binding it makes
  and restores them on any failure, so a partial initialization (stores bound
  before they are loaded) cannot leave mixed durable/ephemeral authorities;
  init failures are recorded for health, and a successful init clears them.
- `routes/health.py`: the `persistence` map gains `backend` (the engine and
  file the live backend actually rides — the descriptor recorded at the
  `stores.configure_persistence` wiring seam from the db_path the same
  initialization step handed the live `State`), `errors`, and `recovery`,
  next to the existing per-family mode labels. The unreadable-map fallback
  keeps claiming nothing durable.
- `docs/architecture/CONDUCTOR-PERSISTENCE-MAP.md`: the health contract
  section now shows the extended shape and the error/recovery semantics.

## Tests

- `packages/hive-conductor/backend/tests/test_persistence_health.py` (+18,
  new): health reports the actual backend when configured and `null` in
  memory mode; the descriptor is pinned to the wiring seam (the db_path the
  live State was constructed with) even when configuration names another
  file; a failed acknowledged model-store write is visible as its
  family's write failure and a later successful write reports `recovered`
  with the last error still visible as history; a refused settings write is
  recorded against its own family without touching the others; the witness
  never carries error text; a partial-initialization failure (profile record
  store cannot build after settings were re-bound) fails closed, restores
  every prior binding (stores unbound, all three record stores ephemeral,
  DAG-run history process-local), and health claims no durability while
  recording `initialization` as the failing phase; a bad migration, a missing
  `maistro.state` import, and an unwritable state path each fail closed with
  the typed error recorded; a successful init clears a prior init failure;
  unbroken success stays `ok`, not `recovered`; the witness re-raises the
  caller's typed failure; and the store-snapshot fixture restores
  `audit_log._data` as the indexed `_AuditRows` mapper (a suite-order
  regression guard: rebinding it to a plain dict broke every later indexed
  audit read with `'dict' object has no attribute 'select'`). Two of the +16
  are that snapshot regression pair; the other +14 are the original health
  contract tests.

## Repair round (coverage gate)

CI's diff-coverage gate at 191c6acf816 (job 141283577322) failed two files
whose #333 fail-closed raise paths had no test executing them:
`profile_store.py:350-351` (the store refusing a delete outright, wrapped
into `ProfilePersistenceError`) and `registration_policy.py:332` (the
read-back observing a write that was not stored, raised as
`RegistrationPolicyError`). The two tests added in the repair round (+2,
delta above now +18) drive exactly those paths through real service calls —
a remove-refusing profile store and a torn-write registration store — and
pin the caller-visible typed failure, the store's own error as `__cause__`,
and the per-family `write-failed` record in `/health` with the other
families still `ok`.
- `packages/maistro-core/tests/state/test_persisted_store.py`: no net change
  against the baseline — the descriptor test moved to the hive-conductor
  suite (the descriptor's owner is the wiring seam in hive-conductor, not the
  library class), so the `TestDescribeBackend` removal below the line
  cancels against this file's earlier addition.
- `test_state_commit_acknowledgement.py`: the unreadable-persistence-probe
  assertion now pins the extended fallback shape (ack + backend + families +
  errors + recovery); no test count change.
