# Data Ownership and Linkage — the per-person fact map

**Repo:** Project-mAIstro monorepo, worktree `Git/wt/maistro-server-merge`, HEAD `dd06180b58`
("feat(core): add PgUserStore; rename User.preferences -> User.settings").
**Scope:** every durable store, table, collection, or JSON file set that is keyed on, scoped
to, or attributed to a person; what key it uses today; whether that key is validated against
anything; and what making `maistro.users.User.id` (`packages/maistro-core/src/maistro/users/`)
the real root key would require.

**Method:** every claim below cites `path:line` read from this worktree at the commit above.
Claims that could not be confirmed from code are marked **UNVERIFIED**. No design proposals
appear in §2–§6; §7 states requirements only; §8 lists decisions reserved for the owner.

**Why this document exists.** `maistro.users` was just added
(`packages/maistro-core/src/maistro/users/model.py:24-28`): *"A User is the human principal
every per-person fact in the product hangs off of: Workspace memberships, chat sessions,
decision preferences, user-model memories, Goals they author, Runs they admit. Until this
module existed each of those carried an opaque `user_id: str` that nothing owned — a foreign
key with no referenced table. This is that table's model."* That sentence is the hypothesis
this document tests, store by store.

---

## 1. Executive summary

1. **22 distinct durable stores/collections hold per-person data** (§2): 17 relational tables
   groups under `alembic/versions/` (86 migrations, `001`–`080`), 2 session stores
   (`sessions`, `session_turns`), and 4+ hive-conductor JSON/SQLite file stores
   (`packages/hive-conductor/backend/stores.py:86-148`).
2. **Exactly one foreign key in the entire system references a user-shaped key**:
   `security_violations.user_id REFERENCES security_strikes(user_id)`
   (`packages/maistro-core/src/maistro/security/pg_strikes.py:50-52`). No store references
   `canonical_users.id`; most stores' user keys are not validated against anything at all.
3. **Top exposure #1 — sessions have no owner.** `sessions` rows
   (`alembic/versions/005_engine_runtime_tables.py:60-70`) and `session_turns` rows
   (`alembic/versions/023_session_turns.py:39-50`) carry no user/principal column, the read
   API takes no caller (`maistro/protocols/memory.py:451-459`), and the chat door accepts a
   client-supplied `session_id` with **optional** authentication
   (`packages/maistro-server/src/maistro_server/api/chat_completions.py:110-118, 401, 433`).
   User A can read user B's conversation by id (§3, answered definitively).
4. **Top exposure #2 — at least five different string namespaces are all called
   `user_id`** (§5): API-key principal names (`"conductor"`, `"dev"`), JWT `sub` claims,
   `HiveAccount.id`, `HiveAccount.user_id` (both fields exist side by side,
   `packages/hive-conductor/backend/models/schemas.py:326-327`), and literal fallbacks
   (`"dev"`, `"system"`, `""`). Wiring any of them to `users.id` without a mapping table
   collides (migration `068` is the in-repo precedent for doing it right).
5. **Top exposure #3 — the decision-learning tables are keyed on a namespace that is
   neither of the above**: `decision_preference_heads.user_id` is PRIMARY KEY over whatever
   string the hive conductor's `staging_snapshot(user_id=...)` caller passes
   (`packages/hive-conductor/backend/services/decision_routing.py:55-80`,
   `alembic/versions/080_decision_preference_learning.py:37-44`), created lazily on first
   save, with no nightly refit iterator over any user list in production code (§4).
6. `canonical_users` itself has **no alembic migration** — its DDL lives in the store's
   idempotent `ensure_schema` (`packages/maistro-core/src/maistro/users/pg_store.py:60-85`),
   breaking the chain convention that "the migration chain owns `CREATE TABLE` for every
   canonical durable table" (`alembic/versions/067_delegation_grants.py:8-14`).
7. The `"dev"` fallback principal (`packages/maistro-core/src/maistro/workspaces/wiring.py:52`)
   plus the installer-era `"default"` principal that migration `068` renamed to
   `"conductor"` mean existing ownership rows already encode two generations of synthetic
   principals that a real-user migration must reassign (§6).

---

## 2. The per-user data inventory

Read legend — **validated**: the store (or an authorization seam) checks the user-key value
against a known identity before accepting it; **FK**: a database-level foreign key;
**cascade**: `ON DELETE` behavior of the user linkage (row-internal FKs are noted only when
they touch the user key).

### 2.1 Master table

| # | Store | Table / collection | User-key field(s) | String shape | Validated? | FK? | Cascade | Conformance suite |
|---|-------|--------------------|-------------------|--------------|------------|-----|---------|-------------------|
| 1 | `maistro.users` (new) | `canonical_users` | `id` (its own PK) | `uuid4().hex` (`users/model.py:52-53`) | Self (PK; `username_key` UNIQUE, `pg_store.py:60-68`) | — (is the referent) | — | **none found** (`packages/maistro-core/tests/` has no `users/` suite; UNVERIFIED whether deliberate) |
| 2 | `maistro.workspaces` | `canonical_workspace_memberships` | `user_id` (PK half) | API-key principal name (`019_canonical_workspaces.py:64-72`) | App-level authz only (`workspaces/authorization.py:86`) | None | None | UNVERIFIED |
| 3 | `maistro.workspaces` | `canonical_workspaces` | owner implied by membership `role='owner'` partial index (`019:84-91`) | principal name | App-level (`authorization.py`) | None | None | UNVERIFIED |
| 4 | `maistro.workspaces` (projects) | `canonical_project_memberships` | `principal_id` (unique index half, `012:73-84`) | principal name | App-level only | None (project FK is table-internal) | None | UNVERIFIED |
| 5 | `maistro.goals` | `canonical_goals` | `agent_id` column (`063:66-79`); `author` / transition `actor` live in `payload` JSONB | opaque strings; model requires non-empty (`goals/model.py:106-111,139,195-207`) | Non-empty check only | None (goal-internal parent CASCADE) | parent goal CASCADE (`063:70-72`) | UNVERIFIED |
| 6 | `maistro.runs` | `canonical_runs` / `canonical_node_runs` / attempts | `actor_principal_id`, `initiating_principal_id`, `acting_principal_id` — in `payload` JSONB, projected on the model (`runs/model.py:48-73, 351-359`) | principal name | Consistency validator only (actor must project acting, `model.py:52-61`) | None (project FK RESTRICT, `012:119-121`) | RESTRICT on project delete | `tests/runs/test_pg_store_internals.py` (PG internals) |
| 7 | `maistro.sessions` | `sessions` | **none** — PK `(session_id, seq)` (`005:60-70`) | n/a | n/a | None | TTL purge only (`pg_sessions.py:26-41`) | `packages/maistro-core/tests/sessions/test_store.py` |
| 8 | `maistro.sessions` | `session_turns` | **none** — PK `(session_id, turn_id)` (`023:39-50`); 028 adds run provenance columns | n/a | n/a | None | TTL purge (`pg_sessions.py:26-41`) | same |
| 9 | `maistro.decisions` | `decision_preference_heads` | `user_id` (PRIMARY KEY, `080:37-44`) | hive-caller string (`decision_routing.py:55,70`) | No | None | none | `packages/maistro-core/tests/decisions/` |
| 10 | `maistro.decisions` | `decision_feedback_events` | `user_id NOT NULL`, `session_id NOT NULL` (`080:46-63`) | same | No | None | append-only | same |
| 11 | `maistro.memory.user_model` | `user_model_facts` | `owner_user_id VARCHAR(128) NOT NULL` (`056:63-87`) | principal name; legacy `"default"` merged to `"conductor"` by `068` | Tombstone/lineage logic only | None | append-only revisions | `packages/maistro-core/tests/memory/user_model/test_pg_store.py` |
| 12 | `maistro.memory.user_model` | `user_model_statement_keys` | `owner_user_id VARCHAR(128) NOT NULL` (`056:94-105`) | same | same | None | rows never deleted (`056:24-28`) | same |
| 13 | `maistro.memory.episodic` | `episodic_memories` | `user_id String(200) NULLABLE`, `scope` column (`001:101-125`) | caller-passed; scope filter at read (`memory/scopes.py:20-61`) | No | None | soft delete flag | UNVERIFIED |
| 14 | `maistro.memory.learnings` | `learnings` | `user_id String(200) NULLABLE`, `scope` (`001:84-99`) | caller-passed | No | None | status column only | UNVERIFIED |
| 15 | `maistro.memory` outcomes | `outcomes` | `user_id String(200) NOT NULL DEFAULT ''` (`001:128-148`) | caller-passed; **empty-string sentinel shipped** | No | None | none | UNVERIFIED |
| 16 | working memory | `memory_entries` | **none** — workspace-scoped (`001:43-53`: `workspace`, `layer`, `content`, …) | n/a | n/a | None | none | UNVERIFIED |
| 17 | `maistro.identity` elevation | `elevation_grants` | `principal_id TEXT NOT NULL` (`046:42-56`); `task_id` added `077` | principal name | lifecycle checks in `identity/lifecycle.py` (UNVERIFIED detail) | None | expiry-based | UNVERIFIED |
| 18 | `maistro.workshop` delegation | `delegation_grants` | `principal_id TEXT NOT NULL` (`067:34-56`) | principal name | app-level | None | `expires_at` index | UNVERIFIED |
| 19 | `maistro.workshop` agent grants | `canonical_workshop_agent_grants` | `agent_principal_id TEXT NOT NULL` (`079:32-49`) | agent principal id | DB-level partial unique (one live grant per agent principal, `079:12-13,49`) | None | `revoked_at IS NULL` semantics | `tests/conformance/test_workshop_conformance.py` |
| 20 | audit log | `audit_log` | `user_id TEXT NOT NULL DEFAULT ''`, `agent_id`, `org_id` (`005:75-97`; org scope `036`; `pg_audit.py:53-67,165-173`) | `AuthContext.user_id` at write time; empty-string allowed | No | None | append-only | `tests/migrations/test_audit_scope_migration.py` |
| 21 | `maistro.security` strikes | `security_strikes` / `security_violations` / `security_rate_limits` | `user_id` — PK on strikes; **FK** on violations (`pg_strikes.py:37-59`) | `AuthContext.user_id` = principal name (`chat_completions.py:183-196`) | PK existence only (of the strike row, not of a user) | **violations → strikes** (the only real user-key FK in the system) | none noted | UNVERIFIED |
| 22 | `maistro.quota` | quota usage/estimate tables | `principal_id` (required, `quota/invocation_quota.py:59-86`; `pg_invocation_quota.py:152,234,274-285`) | principal resolved from canonical Run (`invocation_quota.py:3`) | `require_identifier` (non-empty only, `invocation_quota.py:86`) | None | none | `tests/migrations/test_quota_and_session_stores.py` |
| 23 | `maistro.scheduling` | `schedules` | **none** — `workspace_id`, `project_id` only (`016:39-62`) | n/a | n/a | None | deletions table `069` | UNVERIFIED |
| 24 | `maistro.workspaces.backlog` | backlog items + claims | `owner_principal_id` (`backlog/model.py:91`), `claimant_principal_id` (`:109,245`) — nullable | principal name | fence/lease checks in store | None | lease TTL (`model.py:168`) | `packages/maistro-core/tests/backlog/` |
| 25 | `maistro.interactions` | (no durable table) | process-local (`interactions/store.py:109`); external submissions attribute a `principal` string (`interactions/external_surface.py:507,2112-2147`) | principal name | non-empty required (`:2130-2132`) | n/a | derives from durable Runs at read time | UNVERIFIED |
| 26 | hive `chat_sessions` | `chat_sessions` (JSON/SQLite `ModelStore`) | `ChatSession.user_id` (`hive models/schemas.py:31-41`); seeded ids `f"{SEED_SESSION_PREFIX}{user_id}"` (`stores.py:659-676`) | hive session user | app-level only | None (file store) | none | `tests/hive_conductor/` (repo root) |
| 27 | hive accounts | `users` (`ModelStore("users", HiveAccount)`, `stores.py:115`) | `HiveAccount.id` **and** a second field `HiveAccount.user_id` (`schemas.py:326-327`) | hive id + free string | username UNIQUE via store `unique_fields` (`stores.py:115`) | None | none | UNVERIFIED |
| 28 | hive per-user config | `user_provider_config` | key shape `f"{user_id}:{provider_id}"` (`stores.py:128-129`) | hive user id | No | None | none | UNVERIFIED |
| 29 | hive identity links | `oauth_identity_links`, `registration_invitations`, `username_claims` (`stores.py:136-148`) | carry user/username fields (UNVERIFIED field detail) | hive ids / usernames | app-level | None | none | UNVERIFIED |
| 30 | hive misc | `dashboard_layouts`, `messages`, `cli_sessions`, `persona_feedback`, `audit_log` (IndexedAuditStore), etc. (`stores.py:86-148`) | various user/owner fields (spot-verified for chat_sessions/users only) | hive ids | No | None (JSON files; SQLite when `PersistedStore` configured, `services/model_store.py:1-8`) | none | UNVERIFIED |

### 2.2 Notes per store group (evidence beyond the table)

**Users (row 1).** `User.id` is `uuid4().hex` (`users/model.py:52-53`); `username_key` is
derived case-folded (`model.py:44-51,118-130`) and UNIQUE at the DB
(`pg_store.py:60-68`, constraint `canonical_users_username_key_key` at `:60`). Lifecycle is
`active | disabled | deleted` (`model.py:57-62`); disabling revokes without deleting so
attributions survive (`model.py:32-36`). The store validates accounts — `UserNotFound`,
`UsernameTaken`, `UserDisabled`, `InvalidCredentials` (`model.py:159-189`). But the schema
is **not in the alembic chain**: `grep canonical_users alembic/versions/` returns nothing;
the table is created by the store's guarded `CREATE TABLE IF NOT EXISTS`
(`pg_store.py:66-85`). Migration `067` states the convention this breaks
(`067_delegation_grants.py:8-14`).

**Workspaces and memberships (rows 2-4).** `canonical_workspace_memberships` is keyed
`(workspace_id, user_id)` with a `role` column and a partial index answering "does this
Workspace still have an owner" (`019:64-99`). Nothing constrains `user_id` to any user
table; the authorization seam resolves membership by principal
(`workspaces/authorization.py:86`). Migration `068` is the existence proof that this
namespace is administrative, not personal: it **rewrites** `user_id = 'default'` rows to
`'conductor'` via `jsonb_set(payload, '{user_id}', ...)` and `DELETE`s the legacy rows
(`068:94-135`). Projects split memberships the same way keyed on `principal_id`
(`012:73-84`).

**Goals (row 5).** The durable columns carry `agent_id` (`063:70`); the human-facing facts —
revision `author` and transition `actor` — are **inside `payload` JSONB**
(`063:83-100`; model fields `goals/model.py:106-111` and `:195-207` enforce non-empty
strings only). A revision is written by whoever calls the authorized seam; nothing ties
`author` to a `users.id`, a principal, or even to `agent_id`.

**Runs (row 6).** `canonical_runs` durable columns are `run_id`, `workspace_id`,
`project_id`, lineage, `status`, `payload` (`012:106-122`). The three principal fields are
payload-projected model fields with a consistency rule ("`actor_principal_id` must project
`acting_principal_id`", `runs/model.py:48-73`) — an intra-record check, not an identity
check. Project deletion is refused (`ondelete="RESTRICT"`, `012:119-121`) because Run
history is the audit record; there is no equivalent protection on the person linkage
because none exists in columns.

**Sessions (rows 7-8).** See §3.

**Decisions (rows 9-10).** See §4.

**User-model facts (rows 11-12).** `owner_user_id VARCHAR(128) NOT NULL`, indexed
(`056:63-105`). Facts are owner-bound via `fact_key(owner_user_id, normalize_statement)`
(`056:27-28`; mirrored byte-identically in migration `068`'s `_fact_key`, `068:46-58`).
Migration `068` merged owner `"default"` into `"conductor"` across these tables — again
treating the key as a renameable administrative principal. The `maistro.users` docstring
already promises this table will key on `User.id`
(`users/model.py` module docstring, lines 24-28), but no column or migration changes that
yet.

**Memory: episodic / learnings / outcomes / working (rows 13-16).** All four were born in
migration `001` with org/team/user/scope columns (`001:84-148`). `user_id` is nullable in
`learnings`/`episodic_memories`; `outcomes` made it `NOT NULL DEFAULT ''` — an
empty-string sentinel that migration `028` later criticized in a sibling table as "the
over-claim" (`028:41-44`, on `NOT NULL DEFAULT ''` in general). Scope filtering is OR-based
over `(org, team, user, agent)` values with a leak guard on TEAM scope
(`memory/scopes.py:20-61`) — it filters by whatever strings the caller passes; it never
validates them. `memory_entries` (working memory) is workspace-scoped with no person column
at all (`001:43-53`).

**Elevation / delegation / workshop grants (rows 17-19).** Three grant tables, three
principal columns (`046:42-56`, `067:34-56`, `079:32-49`), none referencing a user table.
`079` adds the strongest DB-level guarantee anywhere in this inventory — a partial unique
index enforcing one live grant per Workshop Agent principal (`079:12-13,49`) — but that
guarantee is about grant arity, not identity truth.

**Audit (row 20).** `audit_log.user_id TEXT NOT NULL DEFAULT ''` from birth
(`005:80-83`); `036` backfilled `org_id` to `''` (`036:48-57`) showing the pattern: audit
accepts whatever the boundary recorded, including empties. `pg_audit.py` inserts
`user_id, org_id, team_id, agent_id, ..., principal_id, policy_snapshot, ...,
decision_signature` (`pg_audit.py:165-173`) — it records attribution; it never checks it.

**Strikes (row 21).** `security_strikes.user_id` is PRIMARY KEY;
`security_violations.user_id REFERENCES security_strikes(user_id)` — **the single
database-level FK on a user-shaped key in the entire repo** (`pg_strikes.py:37-59`). The
`user_id` it keys on is `AuthContext.user_id`, which `chat_completions.py:183-196`
describes as "The identity every strike path keys on" and which, for API-key auth, is the
configured principal *name*. A strike against principal `"conductor"` would silently
detach from the human if principals become users.

**Quota (row 22).** The quota door resolves the principal "from the canonical Run"
(`invocation_quota.py:3`) and requires it non-empty (`:86`). Budgets match
`budget.principal_id == principal_id` (`pg_invocation_quota.py:274-285`). Same namespace
problem as strikes, without even the FK.

**Schedules (row 23).** No person column; `workspace_id`/`project_id` only
(`016:39-62`). Ownership of a schedule is inherited transitively from workspace
membership — i.e., from the same unvalidated principal namespace.

**Backlog (row 24).** `owner_principal_id` and `claimant_principal_id`, both nullable,
with a fenced lease model ("A claim is not Goal ownership either (#100): it is a temporary,
fenced lease", `backlog/model.py:9-11`). The claim lease binds a principal to an item for a
bounded window (`model.py:168,211`); nothing binds the principal to a person record.

**Interactions (row 25).** No durable table of its own; state is projected at read time
from the Run's durable evidence (`hive services/interactions.py:5-10`: "there is no second
interaction store and no second resolution authority"). External submissions must name a
`principal` ("every external submission is attributed", `interactions/external_surface.py:2130-2132`)
— a required non-empty string, unchecked.

**hive-conductor JSON stores (rows 26-30).** `stores.py` declares ~30 `ModelStore` /
`JsonStore` instances (`stores.py:86-148`). They are in-memory dicts backed by SQLite only
when `configure_persistence()` is called (`services/model_store.py:1-8`); there is **no
alembic migration path** — persistence shape is whatever the dataclass serializes. Person
fields verified in code: `ChatSession.user_id` (`models/schemas.py:31-41`),
`HiveAccount.id` + `HiveAccount.user_id` (`schemas.py:323-335`),
`user_provider_config` composite key `f"{user_id}:{provider_id}"` (`stores.py:128-129`),
seeded chat ids `f"{SEED_SESSION_PREFIX}{user_id}"` (`stores.py:659-676`),
`oauth_identity_links` / `registration_invitations` / `username_claims` (`stores.py:136-148`,
field detail UNVERIFIED). The remaining stores (`dashboard_layouts`, `messages`,
`cli_sessions`, `persona_feedback`, `eval_verdicts`, `optimizer_proposals`, `dag_runs`,
`missions`, `skills`, `agents`, …) carry user/owner fields in UNVERIFIED shapes — the file
names are the claim; field-level verification was out of budget for this pass.

### 2.3 Tally

- Stores holding per-person data: **22 store groups / 30 table-or-collection rows** above.
- Rows whose user-key is validated against a user identity: **1** (the `users` store
  itself, rows 1; `canonical_users` is self-validating only).
- Rows with a real FK touching the user key: **1** (row 21, and the FK points at the
  strikes table, not at users).
- Rows with **no user key at all** (ownership purely implicit): rows 7, 8 (sessions),
  16 (working memory), 23 (schedules).
- Rows where the user key is nullable or empty-string-by-default: rows 13, 14, 15, 20, 24.


### 2.4 Conformance-suite inventory (what actually pins each store)

The repo's store pattern is Protocol + reference twin + durable twins under one conformance
suite. What was found per store group, read from the tree:

| Store group | Suite / test file found | What it pins |
|---|---|---|
| sessions (rows 7-8) | `packages/maistro-core/tests/sessions/test_store.py`, `test_search.py` | twin behavior incl. turn idempotency and TTL (suite exists; no owner cases exist — none possible today, §3) |
| decisions (rows 9-10) | `packages/maistro-core/tests/decisions/` (incl. `test_nightly_refit_and_promotion.py`) | head CAS, promotion gating, cold start |
| user model (rows 11-12) | `packages/maistro-core/tests/memory/user_model/test_pg_store.py` | PG fact store incl. tombstone/lineage behavior |
| runs (row 6) | `packages/maistro-core/tests/runs/test_pg_store_internals.py` | PG internals; principal fields not identity-checked anywhere |
| quota + sessions (migration-era) | `tests/migrations/test_quota_and_session_stores.py` | DDL/identity invariants across the chain |
| audit (row 20) | `tests/migrations/test_audit_scope_migration.py` | `org_id` backfill behavior (036) |
| workshop grants (row 19) | `tests/conformance/test_workshop_conformance.py` (+ `_workshop_contract.py`) | grant arity incl. the 079 partial-unique rule |
| approval / invocation | `tests/conformance/test_approval_store_conformance.py`, `test_invocation_store_conformance.py` | store conformance teeth (`test_conformance_teeth.py`) |
| backlog (row 24) | `packages/maistro-core/tests/backlog/` | lease/fence behavior |
| **users (row 1)** | **none found** (`packages/maistro-core/tests/` has no `users/`; repo-wide `UserStore` test grep: no dedicated suite) | — |

The last row is the punchline of this subsection: the newest store — the one every other
store is supposed to hang off — is the only one without a suite. R3 (§7) exists because of
this row.

### 2.5 The attempts table and the spine's strongest constraint

`canonical_attempts` (`012:162-185`) carries no person field at all — `attempt_id`,
`node_run_id`, `ordinal`, `status`, `payload` — with the node-run FK `ondelete="RESTRICT"`
(`012:170-172`) and the partial index enforcing "at most one Attempt per NodeRun may be
non-terminal" (`012:180-185`). This is worth recording next to §2.1 row 6: the execution
spine has database-enforced integrity for *machine* relationships (project→run→node_run→
attempt, all RESTRICT or CASCADE as designed) and none whatsoever for *person*
relationships. The asymmetry is not an accident of neglect — it is because no person table
existed to reference until `maistro.users` landed this week.

### 2.6 The SQLite twins (parity obligations)

- `canonical_users` SQLite twin: `id TEXT PRIMARY KEY, username_key TEXT NOT NULL UNIQUE`
  (`users/sqlite_store.py:43-45`), `UsernameTaken` raised by constraint-name match on
  `username_key` (`sqlite_store.py:13,120-121`) — the same guarantee the PG twin gets from
  the named constraint (`pg_store.py:60`), achieved by error-message sniffing. Any owner
  column added later must appear in **both** twins plus a conformance case, or the twins
  diverge silently.
- Sessions SQLite twin: `session_turns` PK `(session_id, turn_id)`
  (`persistence/sqlite_sessions.py:30-20` region; PK visible at `:37-44`) with turn
  provenance columns `("run_id", "node_run_id", "attempt_id")` added by an idempotent
  column-upgrade path (`sqlite_sessions.py:_TURN_PROVENANCE_COLUMNS`). Same shape, same
  absence: no owner.

---

## 3. The `SessionStore` exposure — definitive answer

**Question:** `SessionStore.get_history(session_id)` has no caller/owner parameter. Who
mints `session_id`, and does any authorization check a caller against a session before
reading it? Can user A read user B's conversation by id?

### 3.1 The contract has no owner

```python
# maistro/protocols/memory.py:451-459
class SessionStore(Protocol):
    """Conversation history storage."""
    async def get_history(
        self,
        session_id: str,
        max_messages: int | None = None,
        ttl_seconds: int | None = None,
    ) -> list[dict[str, str]]:
```

No caller, no principal, no workspace. The PG implementation filters on the session id and
nothing else (`persistence/pg_sessions.py:75-92`):
`SELECT role, content FROM sessions WHERE session_id = $1 AND timestamp > to_timestamp($2)`.
The in-memory twin is a dict lookup by the same key (`sessions/store.py:37-51`); the SQLite
twin's DDL likewise has no owner column (`persistence/sqlite_sessions.py:30-44`,
PK `(session_id, turn_id)` on turns).

### 3.2 The rows have no owner either

```sql
-- alembic/versions/005_engine_runtime_tables.py:60-70
CREATE TABLE sessions (
    session_id TEXT,  -- PK half
    seq        INTEGER,  -- PK half
    role, content, timestamp ...
);
```

`session_turns` (023) and the 028 provenance columns (`run_id`, `node_run_id`,
`attempt_id`; `outcomes.session_id`) add execution linkage, never ownership
(`023_session_turns.py:39-50`; `028` header and columns). There is no column on which an
authorization check *could* be expressed today.

### 3.3 Who mints `session_id`: the client

```python
# maistro-server/src/maistro_server/api/chat_completions.py:110-118
class ChatCompletionRequest(BaseModel):
    ...
    # Optional Maistro correlation for clients that already have a session.
    session_id: str | None = None
```

The value flows verbatim: endpoint (`chat_completions.py:401,433` — `auth: Principal | None
= None`, authentication is **optional**) → `_admit_turn` / `_route` (`:244-247, :290-292`
pass `session_id=request.session_id`) → `Container.route_request`
(`container.py:832-940`) → `_admit_chat_turn` (`container.py:1051-1130`) →
`admitter.admit(messages, session_id=session_id, ..., actor_principal_id=principal,
authorization=authorization)` (`:1099-1106`). The session id is recorded on the Run as
opaque provenance (`chat_completions.py:232-235`: "`session_id` keeps the conversation
identity on the Run"); it is never compared to the principal.

### 3.4 The only identity checks on the path — and what they do NOT cover

- `_resolve_chat_auth` (`container.py:816-830`): `auth=None` becomes `ANONYMOUS_AUTH`
  (`security/_types.py:87`, an `AuthContext` whose `user_id` defaults to `""`,
  `_types.py:28`). This gates **tool calls and armed-control enforcement**, not sessions.
- `_admit_chat_turn` (`container.py:1088-1096`): resolves the actor principal and — only
  when authenticated — builds run `authorization`. These gate admission and the
  permission/strike tables (`chat_completions.py:183-196`: `AuthContext` is "The identity
  every strike path keys on").
- **No step asks: does this principal own this `session_id`?** The read that consumes the
  history happens deeper, with even less context: `agents/base.py:525-543`
  (`_inject_session_history`) calls `self._session_store.get_history(session_id)` and
  prepends the result to the messages. `conductor_agent.py:94` takes `session_id` as a bare
  parameter the same way.

### 3.5 Answer

**Yes. User A can read user B's conversation by id, today, on every backend.** With auth
disabled or an anonymous request, `route_request` runs the turn as `ANONYMOUS_AUTH`
(`container.py:830`) and nothing in admission, routing, or history injection binds
`session_id` to any identity — supplying another user's session id injects their retained
messages into the attacker's turn (`agents/base.py:525-543`). With an authenticated caller
the situation is unchanged, because there is no owner to compare against: the session row
has no owner column (`005:60-70`) and the store API has no owner parameter
(`protocols/memory.py:451-459`). The only de-facto mitigations are the opacity of
client-chosen ids, TTL retention (`pg_sessions.py:26-41`), and admission ceilings —
obscurity, not authorization. The hive side is worse: it *mints* predictable ids,
`f"{SEED_SESSION_PREFIX}{user_id}"` (`hive stores.py:659-676`), so knowing a username
approximates a session id. This is an IDOR-shaped exposure on conversation content, and it
is the first thing a `users.id` rollout must close (§7, R4).


### 3.6 The two "session" systems already disagree about ownership

There are two unrelated "session" concepts in this repo, and they hold opposite positions
on the exact question this document exists for:

1. **Core conversation sessions** (`sessions` table, §3.1-3.5): no owner column, no owner
   parameter, client-supplied ids. Ownership: none.
2. **hive chat sessions** (`hive stores.py:113`, `ChatSession`,
   `hive models/schemas.py:31-41`): every row carries `user_id: str = ""` and
   `workspace_id: str | None`, and `seed_chat_for(user_id)` mints ids derived from the
   user (`stores.py:659-676`). Ownership: a plain field, unvalidated, defaulting to empty.

So the same product concept — "a chat session" — is owner-less in the canonical store and
owner-tagged-but-unvalidated in the conductor projection. Any R4 work (§7) must define
which of these is authoritative and migrate the other; the hive side cannot simply be
declared the model, because its `user_id=""` default is exactly the empty-string over-claim
migration `028` warned against (`028:41-44`).


### 3.7 Why this is reachable in practice

Three already-verified facts compose into the exposure, none of them hypothetical:

1. **The door works without an identity.** `chat_completions.py:401,433` type the auth
   dependency as `Principal | None = None`, and `container.py:816-830` routes identity-free
   turns as `ANONYMOUS_AUTH` rather than refusing them — so the unauthenticated path is a
   supported configuration, not a bug.
2. **The read is keyed on client input alone.** `ChatCompletionRequest.session_id`
   (`chat_completions.py:110-118`) travels unmodified through admission
   (`container.py:1099-1106`) into history injection (`agents/base.py:525-543`) — the one
   place conversation content is read — where the only selector is the id itself.
3. **Ids are not uniformly secret.** The canonical store's ids are client-chosen opaque
   strings, but the hive conductor mints deterministic ones from usernames
   (`stores.py:671`, `f"{SEED_SESSION_PREFIX}{user_id}"`), and hive sessions are the
   product surface a Workshop-style client talks to (§3.6).

What blunts it today, and why that is not a defense: TTL retention bounds the window
(`pg_sessions.py:26-41`), active-Run ceilings bound volume (`container.py:1077-1087`), and
canonical ids are usually random — but each of those is rate-limiting or obscurity. None
of them distinguishes "the owner reading their own conversation" from "a stranger who
learned the id." The fix class is §7 R4; the decision it needs from the owner is §8 Q3.

---

## 4. How the decision model keys on user

**Tables** (`alembic/versions/080_decision_preference_learning.py:37-64`):
`decision_preference_heads(user_id TEXT PRIMARY KEY, state_json, version)` — one head per
user string, globally, no family column on the head; and
`decision_feedback_events(event_id PK, user_id NOT NULL, session_id NOT NULL, family,
option_id, kind, reward, propensity, features_json, recorded_at, metadata_json)`, indexed
`(user_id, recorded_at DESC)`. PG persistence twin: `persistence/pg_decision_preferences.py`;
SQLite twin: `decisions/preference_store.py:138-240`; in-memory twin `:88-131`.

**Where `user_id` originates.** `DecisionContext.user_id` is defined in
`decisions/types.py:37-38`. The only production construction site found in the repo is the
hive conductor: `services/decision_routing.py:55-80`, `staging_snapshot(*, user_id,
workspace_id, session_id, ...)` builds `DecisionContext(user_id=user_id, ...)` from its
caller's argument. `staging_snapshot`'s callers are hive services; **no construction site
exists under `maistro-server` or the core chat path** (repo-wide grep for
`DecisionContext(` outside tests returns only `decision_routing.py:70`). So the head
namespace is whatever the hive session layer passes — *not* `AuthContext.user_id`, *not*
`users.id`. Consequence: `load_head`/`save_head`/`FeedbackEvent` on the maistro-server side
of the house would silently cold-start every turn; personalization only exists where hive
supplies its own user string. (Claim limited by grep coverage: UNVERIFIED whether another
seam constructs contexts dynamically.)

**Lazy creation and cold start.** Heads are created lazily on first `save_head` — the
SQLite twin upserts (`preference_store.py:202-207`,
`INSERT ... ON CONFLICT(user_id) DO UPDATE`), guarded by expected version. A brand-new user
needs no provisioning: `RoutingPreferenceCoordinator._load_head` returns the store's
cold-start prior on a miss, on a missing store, or on a read error
(`decisions/routing.py:127-145`: "A user with no saved head gets the store's cold start...
A store that cannot be read must not stop routing"). Cold start is `linear_ts.py:42-43`:
`version=0, global_prior=list(zeros)`.

**`global_prior` / `promoted_revision` / who bumps them.** `global_prior` is the zero
vector the head is regularized toward (`linear_ts.py:42-43,117`); a scored update bumps
`version` and rewrites `theta`/`precision` (`linear_ts.py:110`). Promotion is decided by
`refit.py`: `evaluate_head` (`:124`) and `judge_promotion` (`:157`) compare a refit
candidate against the incumbent on a holdout; `nightly.py:24-65`
(`run_nightly_refit_for_user(store, user_id, ...)`) loads events via
`store.list_feedback_since(user_id)` (`:45`), refits, and saves the promoted head with
compare-and-swap (`:58`). "Who bumps": any chat turn that records a feedback event bumps
the live head through `save_head`; the promoted_revision path bumps it in the nightly refit.

**Does nightly iterate all users — from which list?** **No production iterator exists.**
The only callers of `run_nightly_refit_for_user` found are tests
(`packages/maistro-core/tests/decisions/test_nightly_refit_and_promotion.py:135,146`).
There is no scheduler and no enumeration source: with no `users` table until this week,
there was nothing to iterate, and `decision_feedback_events` is not walked with a
`DISTINCT user_id` anywhere in `src`. The refit is per-user, by explicit id, and currently
test-only. Any "refit all users nightly" plan must first answer *what the list of users
is* — which is precisely the §8 question.


### 4.6 Store twins and the feature dimension

The PG twin imports `PREFERENCE_FEATURE_DIM` from `linear_ts`
(`persistence/pg_decision_preferences.py:8-9`) — the head's vector width is defined once,
next to the cold start (`linear_ts.py:42-43`) — so a head saved by one twin reads back in
another only if the dimension matches; the conformance suite pins this across
in-memory/SQLite/PG (`packages/maistro-core/tests/decisions/`). Practical consequence for
linkage: `user_id` is the *only* partition key of the whole subsystem — every table,
twin, and index in §4 partitions on that one string. Changing its namespace (R5) is a
single-point change with total-system effect, unlike the JSONB-buried keys of §5 which
must be rewritten value-by-value.

---

## 5. "Same string, different meaning" hazards

Every row below is a real `user_id`-shaped value in the code. The test: if all of them were
replaced by `maistro.users.User.id`, would meanings collide?

| Location | What the string actually is | Collides if unified to `users.id`? |
|---|---|---|
| `maistro/identity/principal.py:54` `Principal.user_id` | **API-key principal name** from `API_KEYS=["principal:secret"]` (`maistro-server/api/auth.py:111-136`) — e.g. `conductor`, `ops`. Administrative identity, not a person row. | Yes — would silently rename every Run actor, membership, strike, quota key to a principal-name that is not a UUID hex id. Needs mapping. |
| `maistro-server/api/auth.py:283-292` `_principal_from_identity(user_id=identity.user_id, ...)` | OIDC/OAuth provider identity projected onto a Principal — i.e. the **JWT `sub`**. | Yes — a third namespace (issuer-scoped subject) that is neither principal name nor `users.id`. |
| `maistro/security/auth_jwt.py:73-84` `user_id = claims.get("sub", ...)` | JWT `sub`, with `preferred_username` fallback for display. | Yes — same as above; also username-fallback makes it mutable identity. |
| `maistro/security/auth_demo_cookie.py:70` `user_id=claims.get("sub", "")` | Demo-mode JWT sub. | Yes. |
| `hive models/schemas.py:326-327` `HiveAccount.id` **and** `HiveAccount.user_id` | Two different fields on one account model: the hive account key and a free `user_id: str = ""`. | Yes — internally inconsistent today; whichever becomes `users.id`, the other needs migration or deletion. |
| `hive services/decision_routing.py:55,70` `DecisionContext.user_id` | Hive session user string, lands as PRIMARY KEY of `decision_preference_heads`. | Yes — decision heads would silently fork from maistro-server identities. |
| `maistro/workspaces/wiring.py:52` `DEFAULT_WORKSPACE_OWNER = "dev"` | Literal fallback owner for dev-mode workspaces. | Yes — a `"dev"` user row would aggregate every dev-mode workspace ever created (§6). |
| `hive services/tool_primitives.py:56-58` `actor_id() or "dev"`; `user.get("id") or user.get("username") or "dev"` | Tool-call actor fallback chain ending in `"dev"`. | Yes — same aggregation hazard, in attribution fields. |
| `maistro/security/_types.py:71` `user_id="system"` | The `system` AuthContext used for system-actor paths. | Yes — needs either a synthetic `system` user row or an explicit non-user sentinel retained. |
| `maistro/security/_types.py:28,87` `AuthContext.user_id: str = ""`; `ANONYMOUS_AUTH` | Empty string / anonymous principal for identity-free turns (`container.py:816-830`). | Yes — anonymous must stay a sentinel, never a user row; empty-string keys must be rejected once users is authoritative. |
| installer-era `"default"` → `"conductor"` (`068_legacy_principal_ownership.py:60-135`) | Principal renamed by migration with a mapping table `principal_identity_mappings` and row merges. | Already collided once — `068` is the in-repo template for the required mapping-table pattern. |
| `chat_completions.py:183-196` `AuthContext(user_id=auth.user_id, ...)` | Principal name flowing into strikes/permissions. | Yes — see strike row, §2 row 21. |
| `hive stores.py:128-129` `f"{user_id}:{provider_id}"` | Composite file-store key embedding the user id in the key string. | Yes — key-shaped user references need rewriting, not just column updates. |
| `hive stores.py:671` `sid = f"{SEED_SESSION_PREFIX}{user_id}"` | Deterministic session id embedding the user id. | Yes — session ids would leak/change meaning under unification (§3). |
| `workspaces/referral_attribution/service.py:48-59` `customer_owner_id` | Workspace-owner principal used for referral attribution self-deal checks. | Yes — attribution logic compares two owner strings; both sides must move together. |
| `runs/model.py:351-359` `actor_principal_id` (payload) | Principal name inside Run payloads. | Yes — payload backfill required; JSONB values are invisible to column migrations. |
| `goals` payload `author` / `actor` (`goals/model.py:106,195`; `063:83-100`) | Free strings inside revision/transition payloads. | Yes — same JSONB backfill problem as Runs. |

**Pattern to name:** the system consistently uses *whatever string the boundary had* as the
person key. Three namespaces are live (principal names, JWT subs, hive ids), three
sentinels are live (`"dev"`, `"system"`, `""`/anonymous), one rename has already been
migrated by hand (`068`), and the newest table in the chain (`080`) keyed on yet another
caller-supplied string. Unifying on `users.id` without a mapping table + backfill would
fragment history across all of these at once.


### 5.1 Two dataclasses, one field name, already divergent

`Principal.user_id` (`maistro/identity/principal.py:51-63`) and `AuthContext.user_id`
(`maistro/security/_types.py:28`) are different objects carrying the same-named field.
`Principal` is the boundary identity (`principal.py:52`: "One principal crosses each
service boundary"); `AuthContext` is the flattened identity the policy/strike paths consume
(built by `chat_completions.py:183-196`). They agree today because the latter is copied
from the former — but `AuthContext.user_id` defaults to `""` (`_types.py:28`) while
`Principal.user_id` has no default, and only one of them carries `org_id`/`team_ids`/
`workspace_ids` as fields. A `users.id` rollout that renames or repurposes one field and
not the other will split strike attribution (keyed on `AuthContext`) from run attribution
(keyed on `Principal`) without any type error to warn about it.

---

## 6. `"dev"` — the unauthenticated principal

**Where `"dev"` is produced:**

1. `packages/maistro-core/src/maistro/workspaces/wiring.py:52` —
   `DEFAULT_WORKSPACE_OWNER: Final = "dev"`. The canonical fallback: dev-mode workspace
   provisioning creates workspaces whose owner membership row is `user_id='dev'`
   (via `canonical_workspace_memberships`, §2 row 2).
2. `packages/hive-conductor/backend/services/tool_primitives.py:56-58` — actor resolution
   ends in `"dev"` when no session user and no user dict are in scope:
   `cls(state_user.actor_id() or "dev")` / `cls(str(user.get("id") or user.get("username")
   or "dev"))`.
3. `packages/hive-conductor/backend/services/chat_completion.py:1621` — historical note in
   code: "The old `user_id or "dev"` pooled every unidentified caller into one" — evidence
   the pattern existed at the chat seam and was at least partially removed there.
4. **`tasks._owner_id` (named in the tasking brief): NOT FOUND.** Repo-wide grep of
   `packages/maistro-core/src` returns no `_owner_id` symbol; the nearest name is
   `customer_owner_id` in `workspaces/referral_attribution/service.py:48` (a
   workspace-owner principal, §5). Recorded as not-found rather than guessed.

**Related sentinels in the same family** (not `"dev"` but equally non-person):
`"system"` (`security/_types.py:71`), `""`/anonymous (`_types.py:28,87`,
`container.py:816-830`), `"default"` (renamed to `"conductor"` by `068`, with surviving
rows in payloads and any table `068` did not cover).

**What dev-mode data is owned by `"dev"`:** every workspace created before an authenticated
principal exists (owner membership rows), plus tool-call attributions in hive. Because
memberships are the authorization root (`workspaces/authorization.py:86`), a `"dev"`-owned
workspace is owned by — nobody. It is readable/writable per whatever fallback rules the
seams apply when the owner string matches no one.

**Migration story (requirements only; precedent exists):** migration `068` is the exact
template the `"dev"` reassignment will need — a mapping table
(`principal_identity_mappings`, `068:68-80`), payload rewrites via `jsonb_set`
(`068:94-114`), membership row merges with `ON CONFLICT` (`068:94-102`), and a final
`DELETE` of the legacy rows (`068:128`). For `"dev"` the target is a real `users.id`, so
the campaign spans: `canonical_workspace_memberships`, `canonical_project_memberships`,
goal payload `author`/`actor`, Run payload principals, audit rows recorded under
`"dev"`, hive attributions, and any `user_provider_config` / seeded chat keys embedding
`"dev"` in the key string (`stores.py:128-129,671`). Whether `"dev"` data should instead be
declared disposable (dev environments are rebuilt anyway) is an §8 question — migration `068`
chose preservation for `"default"` because it was the *supported installer* principal
(`068:31-34`); dev-mode may not deserve the same.

---

## 7. Linkage requirements (numbered; no implementation)

**R1 — One canonical key per store.** Every row in §2.1 that carries a person fact must
name `users.id` (or a mapped principal id with an explicit, queryable mapping) in a real
column — not payload JSONB. Affects at minimum: runs (row 6), goals author/actor (row 5),
all hive stores with embedded-key user references (rows 28, and §5 key-shape rows).

**R2 — `canonical_users` must enter the alembic chain.** The migration chain owns
`CREATE TABLE` for canonical durable tables (`067:8-14`); today the users table exists only
via `pg_store.py:66-85` idempotent DDL, and the SQLite twin likewise
(`users/sqlite_store.py`). Until it is migrated, replicas and stamp-back repair paths
(`046:19-23`) do not agree on whether the users table exists.

**R3 — A UserStore conformance suite.** The established pattern is one conformance suite
across store twins (`packages/maistro-core/tests/sessions/test_store.py` for sessions;
`tests/conformance/test_approval_store_conformance.py` et al. for workshop/approval). No
users suite was found (`packages/maistro-core/tests/` has no `users/` directory). All
future FK-or-check decisions depend on the twins behaving identically.

**R4 — Sessions need an owner and a read-time check.** Add an owner column to `sessions`
(and bind it at admission in `_admit_chat_turn`, `container.py:1051-1130`), parameterize
the read (`protocols/memory.py:451-459`), and enforce it in `get_history`/
`_inject_session_history` (`agents/base.py:525-543`). Include a regression test: principal
A admits a session, principal B attempts to read it, B must not receive content. This
closes the §3 exposure and is the highest-severity requirement in this list.

**R5 — Decide the decision-table namespace.** `decision_preference_heads.user_id` /
`decision_feedback_events.user_id` must be defined as `users.id` (or hive-account-mapped),
with a story for existing rows (they are currently hive-caller strings,
`decision_routing.py:55,70`). The nightly refit (§4) needs a defined enumeration source
before it can run in production at all.

**R6 — Principal namespace unification for accounting keys.** Strikes (`pg_strikes.py:37-59`),
quota (`invocation_quota.py:59-86`), audit (`005:80-83`), elevation/delegation grants
(`046`, `067`, `079`), backlog (`backlog/model.py:91,109,245`) all key on
`AuthContext.user_id`-shaped principal names. Either these become `users.id` end-to-end
(auth resolves principal→user once, at `auth.py:283-292`), or each gets an explicit
documented mapping. The strikes FK (the only one) shows the DB can carry this; the rest of
the system must pick a side.

**R7 — Kill the empty-string and nullable person keys or justify them.** `outcomes.user_id
NOT NULL DEFAULT ''` (`001:143`), `audit_log.user_id DEFAULT ''` (`005:80-83`),
`learnings`/`episodic` nullable user ids (`001:88,108`), backlog nullable principals
(`model.py:91,109`). Once `users.id` is the root, empty string is no longer a meaningful
value — either nullable-with-documented-anonymity or NOT NULL with validation.

**R8 — Sentinel principals need explicit treatment.** `"dev"` (§6), `"system"`
(`_types.py:71`), anonymous (`_types.py:87`), legacy `"default"` (post-`068` remnants in
payloads). Decide: synthetic user rows, retained sentinels excluded from FKs, or backfill.
The `068` mapping-table pattern (`068:68-135`) is the template.

**R9 — hive stores need a migration path or a cutover story.** hive persistence is
JSON/SQLite file stores with no alembic chain (`services/model_store.py:1-8`,
`stores.py:86-148`) while the config comment calls the backend "a flat-layout app being
retired" (`pyrightconfig.json`, repo root). If hive outlives the retirement: each
person-bearing store (rows 26-30) needs an ownership-field contract plus one-time
migration. If not: declare the cutover and stop investing.

**R10 — A backfill inventory must precede any FK.** Adding FKs before backfill strands
existing rows. Counted backfill targets: audit rows with `user_id=''`, outcomes with
`user_id=''`, membership rows for `"dev"`/`"default"`/`"conductor"`, decision heads/events
keyed on hive strings, episodic/learnings NULLs, Run/goal payload principals. All FK
decisions (R6) are blocked on this.

**R11 — Authorization seams must resolve principal→user once.** Every seam that currently
accepts an opaque string (`workspace_access.user_id`, `authorization.py:86`,
`interactions/external_surface.py:2130-2132`) should resolve through the users store and
refuse orphans once users is authoritative — otherwise "validated against anything"
stays false for the inventory majority.

**R12 — Conformance suites grow a user-linkage dimension.** Existing suites
(`tests/migrations/test_quota_and_session_stores.py`,
`tests/migrations/test_audit_scope_migration.py`,
`packages/maistro-core/tests/memory/user_model/test_pg_store.py`,
`tests/conformance/test_workshop_conformance.py`) each pin store behavior; each needs the
new-owner-column cases (owner set at write, owner honored at read, owner survives TTL/lease
paths).

---

## 8. Open questions for the owner

1. **Is `users.id` the single root, or do hive accounts remain a parallel identity?**
   `HiveAccount` has its own `id`, `username`, `password_hash`, `role`
   (`schemas.py:323-335`) — a complete second account system. Merge, link
   (`oauth_identity_links`, `stores.py:136`), or retire?
2. **What is an API-key principal once users exist** — a synthetic user row, or a
   credential attached to a human user? This decides R6 for every accounting table.
3. **Sessions (§3):** must every session have an owner going forward, or do anonymous
   sessions remain legal (expiry-only)? Is the exposure accepted until R4 lands?
4. **Decision personalization for anonymous turns** (`container.py:816-830`): per-anonymous
   pooled head, no personalization, or refuse? Today it silently cold-starts.
5. **Nightly refit enumeration source:** iterate `canonical_users`, or
   `SELECT DISTINCT user_id FROM decision_feedback_events`? The latter works pre-backfill;
   the former is the honest end state.
6. **Backfill policy for `''`/NULL person keys** (R7/R10): reassign, anonymize as a real
   `unknown` user row, or leave NULL and exclude from per-person queries?
7. **`"dev"`-owned dev-mode data (§6):** migrate per the `068` template, or declare dev
   data disposable and rebuild?
8. **Strike/quota attribution sharing:** may one human's API key and interactive session
   share strike/quota buckets, or are principals still separate debtors after unification?
9. **FK policy:** DB-level foreign keys (strikes precedent) or application-level checks
   (everything else)? A mixed policy needs written criteria.
10. **hive backend end-state** (R9): does "being retired" (`pyrightconfig.json` comment)
    mean its stores never get migrations, and what is the cutover date that makes R9
    either real or moot?

---

*End of document. Evidence collected read-only from worktree `Git/wt/maistro-server-merge`
at HEAD `dd06180b58`; line numbers refer to that snapshot.*

---

## 9. Document control and verification log

- **Commit:** `dd06180b58` ("feat(core): add PgUserStore; rename User.preferences ->
  User.settings"); parent `71632d2769` ("feat(core): add maistro.users — canonical User
  model + UserStore protocol").
- **Method:** read-only evidence pass. Every `path:line` was read from this worktree at
  that commit; DDL was read from `alembic/versions/` and from store `ensure_schema`
  blocks; caller traces were followed by grep across `packages/maistro-core/src`,
  `packages/maistro-server/src`, and `packages/hive-conductor/backend`.
- **Not covered (UNVERIFIED by budget, not by omission of effort):** field-level shapes of
  the remaining hive JSON stores (§2.1 rows 29-30 — names verified at `stores.py:136-148`,
  field detail not read); `identity/lifecycle.py` grant-check detail (§2.1 row 17);
  per-store conformance coverage claims for backlog/backlog_history and
  referral_attribution; whether any dynamic `DecisionContext` construction exists outside
  `hive services/decision_routing.py:70` (repo-wide grep found none; grep coverage is the
  limit of the claim).
- **Known named-symbol miss:** `tasks._owner_id` from the tasking brief does not exist in
  `packages/maistro-core/src` (§6); nearest real symbol is
  `workspaces/referral_attribution/service.py:48` `customer_owner_id`.
- **Doc tooling:** this file is the only file written in this pass; the worktree remains
  clean otherwise (`git status --porcelain` empty on tracked code paths throughout).
