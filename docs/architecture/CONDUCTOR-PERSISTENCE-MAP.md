# Conductor Persistence Map — durability and acknowledgement modes

**Status:** living document. Structural counterpart: `docs/architecture/CONVERGENCE-MATRIX.md` (persistence *owners*); this map records the durability/ack *contract* per store family. Referenced by the persistence convergence effort (#1135) and owned by #333/#1179.
**Scope:** every user-visible mutation surface in `packages/hive-conductor/backend` — the model stores, JSON stores, and record stores that HTTP routes write through — plus the one internal subsystem that has a persistence authority of its own (the Reactor, #1178).

## The acknowledgement contract

Every mutation that claims durable success acknowledges at the configured durable backend's commit:

- **Single-node / Laptop / Mini-PC (`SqliteConductorBackend`):** `SPEC-010` singleton writer (`State.submit_sync`, #1238). The write APIs return only after the SQLite WAL commit lands and raise writer failures (`ack: "state-commit"`).
- **Multi-Pod (`PostgresConductorBackend`, Alembic `081_conductor_durable_state`):** activated automatically when `DATABASE_URL` / `CONDUCTOR_DATABASE_URL` is `postgresql://...` (`ack: "postgres-commit"`). Writes route through `services/conductor_persistence.py` to normalized PostgreSQL tables (`conductor_users`, `conductor_sessions`, `conductor_profiles`, `conductor_settings`, `conductor_registration_policy`, `conductor_kv_records`, and `conductor_rate_limit_windows`) with `bypass_local_cache = True` (zero stale process-local dict caches across pods), atomic `ON CONFLICT DO NOTHING` conflict-safe claims (#1248), 60-second throttled `last_activity_at` session writes, and shared `RateLimiterBackend` (`PostgresRateLimiter` or optional `RedisRateLimiter` when `REDIS_URL` is set).

- **`durable-ack`** — the write returns only after the durable commit (SQLite WAL or PostgreSQL transaction); a failed write raises to the caller (routes answer 5xx, never a 2xx carrying the mutation as stored).
- **`ephemeral` / `memory`** — process-lifetime only, labelled as such by the API and by `/health`; an in-memory write never wears the shape of a durable one (#333).
- **`fire-and-forget`** — queued without acknowledgement. Exists only on internal subsystem paths that return no durable-success claim to a user (see Reactor below); no HTTP mutation surface uses it.

## Where the mode is visible

`GET /health` reports the current mode per family under `persistence`, alongside what has *actually happened* to each family — the storage engine it rides (the descriptor recorded at the `stores.configure_persistence` wiring seam, from the same db_path the initialization step handed the live `State` — never re-read from configuration), the last initialization/write failures, and each family's recovery state:

```json
"persistence": {
  "ack": "state-commit",
  "backend": {"engine": "sqlite", "path": "/data/state.db"},
  "families": {
    "model_json_stores": "durable-ack",
    "settings": "durable-ack",
    "profiles": "durable-ack",
    "registration_policy": "durable-ack",
    "reactor": "fire-and-forget"
  },
  "errors": {
    "settings": [{"phase": "write", "error_class": "SettingsPersistenceError", "at": "..."}]
  },
  "recovery": {
    "model_json_stores": "ok",
    "settings": "write-failed",
    "profiles": "ok",
    "registration_policy": "ok"
  }
}
```

With no state database configured (`memory://` deployments, tests), `ack` is `process-memory`, `backend` is `null`, and the families read `memory`/`ephemeral`. An unreadable state reports `unknown`, never durable.

The error and recovery records (`services/persistence_health.py`) are written by the acknowledged-write paths themselves: a raised write is filed against its family as `write-failed`, a later successful acknowledged write marks it `recovered`, and a failed foundation initialization marks every family `init-failed` and files the error under `errors.initialization` (a successful initialization clears it). Records carry the exception **class** and timestamp only — never the message — because `/health` is an unauthenticated liveness probe and refusal text can echo payloads; the full failure is in the logs at the same timestamp. One successful write after a failure is the whole definition of `recovered`; a family that never failed stays `ok`, and unbroken success never wears the label.

The `reactor` family is the Reactor's persistence authority (#1178): `fire-and-forget` because the Reactor's events ride the canonical `State` writer — one writer on the configured state database — and no durable-success claim is returned to a caller; `unavailable` when there is no Reactor, or a Reactor with no `State` bound, so a deployment never wears a durable label for a store it does not have.

## Store families

All writes below route through `services/model_store.py` (`ModelStore`/`JsonStore`) or the three record-store services; all persistence goes through `maistro.state.PersistedStore` over the single `kv_store` table (`State.submit_sync`).

### Model stores (`ModelStore`, `stores._all_model_stores`)

| Store | Model | Mode | Notes |
|---|---|---|---|
| `missions` | `Mission` | durable-ack | |
| `schedules` | `Schedule` | durable-ack | |
| `skills` | `Skill` | durable-ack | |
| `agents` | `Agent` | durable-ack | product projection, one writer (`services.agent_materialization`) |
| `mcp_servers` | `MCPServer` | durable-ack | |
| `mcp_tools` | `MCPTool` | durable-ack | |
| `containers` | `Container` | durable-ack | |
| `memory_entries` | `MemoryEntry` | durable-ack | |
| `chat_sessions` | `ChatSession` | durable-ack | |
| `users` | `HiveUser` | durable-ack | unique-field writes wait on the claim transaction (`put_model_unique`) |
| `workspaces` | `Workspace` | durable-ack | |
| `persona_feedback` | `PersonaFeedback` | durable-ack | |

`__setitem__` persists **before** mutating memory: a refused write raises with memory still coherent with disk, and `pop`/`discard`/`retire_record` delete durably before dropping the cache entry.

### JSON stores (`JsonStore`, `stores._all_json_stores`)

`mission_steps`, `cli_sessions`, `sessions`, `program_contexts`, `brief_interviews`, `work_item_drafts`, `dags`, `messages`, `audit_log`, `eval_verdicts`, `optimizer_proposals`, `user_provider_config`, `dashboard_layouts`, `oauth_identity_links`, `dag_runs`, `registration_invitations`, `username_claims` — all **durable-ack** via acknowledged `put_raw`/`delete`; conflict-safe inserts (`put_if_absent`, invitations, username claims) wait on the durable single-winner decision (`put_raw_if_absent`, claim-and-row in one transaction).

### Record stores (single-document services)

| Service | Store name | Mode | Failure surface |
|---|---|---|---|
| `services/settings_store.py` | `conductor_settings` | durable-ack | `SettingsPersistenceError` → `503` (`routes/settings.py`) |
| `services/profile_store.py` | `user_profiles` | durable-ack | `ProfilePersistenceError` → `503` (`routes/profile.py`, chat tools report the failure) |
| `services/registration_policy.py` | `registration_policy` | durable-ack | write raises; an admin's mode change is never acknowledged on a refused write |

Each record store does write-then-read-back and refuses to acknowledge a write the store does not hold. There is no per-store `flush`: the shared acknowledgement primitive is `State.submit_sync` inside `PersistedStore.put_raw`/`put`/`delete` (#1179 removed the injected-flush wiring that predated it).

### Internal subsystems (not user-visible mutations)

| Subsystem | Mode | Notes |
|---|---|---|
| Reactor event persist (`maistro.reactor.state_submit`) | fire-and-forget | internal event loop, no durable-success claim returned; the write authority is the canonical `State` (one writer on the configured state database), not a store of its own — `/health` reports this family as `persistence.families.reactor` (#1178) |
| `State.flush()` callers | drain barrier only | startup seeding drain (`services/foundation.py`) and CLI paths; never an acknowledgement |

## Crash semantics

- Crash **after** a `durable-ack` response: the commit is already in the WAL; a fresh `State` over the same file reads the mutation (pinned by restart probes in `packages/maistro-core/tests/state/test_write_acknowledgment.py` and `packages/hive-conductor/backend/tests/test_state_commit_acknowledgement.py`).
- Crash **before** the acknowledgement: the write was queued at best; no 2xx was returned, so nothing was presented as committed. A failed commit is rolled back and raises to the awaiting mutation.
- Initialization **failure** of any forcing class (unwritable data dir, failed migration, import failure, a record store that cannot build): startup fails closed (`STATE_UNAVAILABLE`) and the foundation restores every binding it had made, so no state family is left claiming durability — or serving memory-written rows under a durable label — for a dataset another family holds durably (pinned in `packages/hive-conductor/backend/tests/test_persistence_health.py`).
