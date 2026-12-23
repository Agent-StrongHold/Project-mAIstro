# IDENTITY AND USERS — the current state of "who is calling"

Scope: monorepo at HEAD `dd06180b58` (feat(core): add PgUserStore; rename User.preferences -> User.settings; parent `71632d2769` added `maistro.users`).
This document describes what IS, from code, with `path:line` evidence. It does not propose. Section 6 states requirements the owner set for the new module to become the root; it names obligations, not designs. Everything not directly verified is marked **UNVERIFIED**.

Method note: greps for identifier counts exclude tests and `__pycache__`. All line numbers are from this worktree at the HEAD above.

---

## Executive summary (read this first)

1. The codebase today mints "user ids" in **at least five unrelated authorities**: API-key config strings (`principal:secret` entries), OIDC `sub` claims, hive-conductor account rows (`HiveAccount.id`), OAuth link records (`local_user_id`), and the auth-disabled sentinel `"dev"`. None of them reference a `users` table, because none existed.
2. `maistro.users` (new: `packages/maistro-core/src/maistro/users/`) is the first real users table — `canonical_users` with `username_key UNIQUE` — but it is **wired nowhere**: zero imports of `UserStore`/`wire_user_store` in maistro-server, hive-conductor, or maistro-workshop (grep, this worktree).
3. There are **four distinct `Principal` types** with three different identity fields: `maistro.identity.Principal` (`user_id`), sentinel `authz_types.Principal` (`id` + `kind` + `owner`), and an episodic-memory `Principal` Protocol — plus the hive-conductor session **dict** that `Principal.from_legacy_dict` exists to bridge.
4. Every durable store that claims a user reference does so with a **bare string**; exactly one (user-model facts, `owner_user_id`) even documents that the string should be "the canonical user id", and nothing enforces it.
5. **Sessions have no owner.** The `sessions` table (`alembic/versions/005_engine_runtime_tables.py:59-72`) is keyed `(session_id, seq)` with no user column; `SessionStore.get_history(session_id)` cannot express an ACL, and both durable implementations filter on `session_id` and TTL only.
6. Chat clients supply their own `session_id` (`chat_completions.py:118`) and it travels onto Run provenance; hive-conductor has a user-scoped session *registry* on top, but the raw store below it is owner-less.
7. `"dev"` — the auth-disabled admin identity — is hardcoded or defaulted in **18 non-test sites** across both backends; it is an implicit superuser account that no store row describes.
8. Authorization exists in **two unreconciled vocabularies**: hive-conductor's ~19 flat permission strings with task-bound TTL elevation (`dags.write`, `credentials.write`, …), and maistro-server's two workspace actions (`VIEW`/`ADMINISTER`). hive's `authorization.py` already consumes the maistro `Principal` (cutover begun), but `HiveAccount.permissions` has no mapping into workspace actions.
9. `PrivilegeMiddleware` — the "middleware boundary" in hive-conductor — is a **no-op placeholder** (`middleware/privilege.py:15-24`); the real HTTP gate is the `required_permission` table, which is routing-level, not middleware.
10. The three-things-called-preference distinction is settled and documented in code (`users/model.py:20-33`): explicit `User.settings`, learned Linear-TS heads in `decision_preference_heads` (migration 080), and per-option bias that is **sampled, never stored**. `load_head(user_id)` is lazy — it returns a fresh default head for an unknown id; no backfill is required, none exists.

---

## 1. The identity landscape today

### 1.1 Inventory table

| # | Concept | Where defined | String shape | Who mints it | Who validates it |
|---|---------|---------------|--------------|--------------|------------------|
| 1 | Canonical `User.id` | `packages/maistro-core/src/maistro/users/model.py:77` (`id: str = Field(default_factory=_new_id)`, uuid4 hex per `:49-50`) | uuid4 hex (32 chars) | `UserStore.create` (`users/store.py:50-69`), caller may pin via `user_id=` param (`:59`) | Uniqueness of `username_key` only (`pg_store.py:66-68`, `sqlite_store.py:43-45`); `id` collisions raise in-memory (`store.py:156-157`) |
| 2 | API-key principal | `packages/maistro-server/src/maistro_server/api/auth.py:111` — entry format `principal:secret` (#843); parser `:114-136` | Arbitrary config string left of first colon | Deployment config: `settings.api_keys` / `settings.admin_api_keys` (`:216-219`) | `_build_token_index` (`:388-423`) — secret equality; ambiguous credentials fail closed to `None` (#1095, `:402-422`) |
| 3 | OIDC/JWT identity | `packages/maistro-core/src/maistro/security/auth_jwt.py:73-95` — `user_id = claims["sub"]` (`:73`), username from `preferred_username`/`name` (`:74`) | Issuer's `sub` (opaque) | External identity provider | Provider signature + `AuthError` on missing `sub` (`:87`) |
| 4 | Server `Principal` | `packages/maistro-core/src/maistro/identity/principal.py:50-63`; re-exported as `maistro_server.api.principal.Principal` (`packages/maistro-server/src/maistro_server/api/principal.py:5-8`) | `user_id` = whatever the provider produced (2 or 3 above), or `"dev"` | `verify_api_key` / `resolve_principal` (`api/auth.py:339-366`, `:426-478`) | Nobody checks it exists anywhere; `WorkspaceAuthorizer` only blanks-check it (`workspaces/authorization.py:77-78`) |
| 5 | Sentinel `Principal` (authorization tier ladder) | `packages/maistro-core/src/maistro/security/sentinel/authz_types.py:21-35` | `id: str`, `kind: human\|agent`, `owner` required when agent (`:34-35`) | Callers of the tier ladder (ADR-068) | `__post_init__` shape checks only (`:31-35`) |
| 6 | Episodic-memory `Principal` | `packages/maistro-core/src/maistro/memory/episodic/sharing.py:15-20` (Protocol: `scope`, `agent_id`, `user_id`) | Structural duck type | Any memory reader | Scope/consent checks in same module (`:39+`) |
| 7 | `HiveAccount` | `packages/hive-conductor/backend/models/schemas.py:323-344` | `id` (`:326`) plus a **second, optional `user_id` field defaulting `""`** (`:327`) | hive register route (`routes/auth.py` `/register`, `:1227`) | `UsernameRegistry` claim index (below) |
| 8 | Hive username claim | `packages/hive-conductor/backend/services/username_registry.py:19` (`CLAIM_STORE = "username_claims"`), key format `username:<casefolded>` (`:39-40`) | `username:<casefolded>` record with `user_id` (`:43-51`) | `UsernameRegistry` under `put_raw_with_unique_claims` atomic path (`:191-201`) | `resolve()` re-checks claim status, normalized match, and the durable row's username (`:120-136`) |
| 9 | OAuth linked identity | `packages/hive-conductor/backend/services/oauth_login.py` — `OAuthIdentity(subject=…, local_user_id=…)` (`:187-195`); link record must be exactly `{provider, subject, local_user_id}` (`:257-263`); link key = `provider + subject` (`:241-243`) | `(provider, subject)` → `local_user_id` | OAuth callback/convert routes (`routes/auth.py:1023`, `:1157`) | Single-use TTL conversion tickets, process-local (`PendingConversionStore`, `:114-168`) |
| 10 | Hive auth session dict | `routes/auth.py` `_issue_session` `:616-629` — cookie session holding `user_id`, `username`, `role`, elevation grant maps | Server-generated session id; payload is a plain dict | `POST /login` (`:1305`) | `_resolve_session` (`:338+`); `get_current_user` projects it to a dict principal (`:512-575`) |
| 11 | Browser BFF session | `packages/maistro-server/src/maistro_server/api/session_auth.py:121` — `session_id = uuid.uuid4().hex` | uuid4 hex cookie id | Server at login | Session-auth module (same file) |
| 12 | `"dev"` sentinel | `api/auth.py:380` and `:449` — `Principal(user_id="dev", roles={"admin","user"})` when auth is disabled | Literal `"dev"` |Constructed at request time when `auth_enabled()` is false (`:376-380`) | Nothing — it is admin by construction |
| 13 | Chat `session_id` (client-supplied) | `packages/maistro-server/src/maistro_server/api/chat_completions.py:118` (`session_id: str \| None = None` in request model) | Any client string | The client | None on the id itself; carried onto Run provenance (`:245`, `:291`) |

### 1.2 The four Principal types (do not conflate)

| Type | Module | Fields | Used by |
|------|--------|--------|---------|
| `maistro.identity.Principal` | `maistro/identity/principal.py:50-63` | `user_id`, `roles`, `scopes`, `workspace_ids`, `org_id`, `team_ids`, `username`, `permissions`, `elevated_permissions`, `elevated_task_grants` | All maistro-server HTTP auth (`api/auth.py`), workspace authorizer, hive `authorization.py:12` |
| sentinel `Principal` | `maistro/security/sentinel/authz_types.py:21-35` | `id`, `kind` (`human`/`agent`), `roles`, `scopes`, `owner` (required for agents) | Authorization tier ladder (SPEC-245/ADR-068), runs admission (`runs/access.py:34-83` — see §3) |
| episodic `Principal` Protocol | `maistro/memory/episodic/sharing.py:15-20` | `scope`, `agent_id`, `user_id` | Episodic sharing/consent checks |
| hive session dict (not a class) | `hive-conductor/backend/routes/auth.py:616-629`, projected `:512-575` | `id`, `username`, `role`, `permissions`, `elevated_*` maps | hive route handlers; bridged by `Principal.from_legacy_dict` (`identity/principal.py:104-121`, docstring: "Bridge hive session dicts during cutover") |

`identity.Principal.actor_id()` returns `user_id or username` (`principal.py:75-77`) — i.e. for a key-index principal whose `username` was never set (`_build_token_index` constructs `Principal(user_id=…, roles=…)` with no username, `api/auth.py:415`), the stable id IS the config string. There is no type or table preventing `user_id="ops"` (an API-key label) from colliding with a future `User.id`.

### 1.3 API-key principals (#843)

- Entry syntax is exactly `principal:secret` (`API_KEY_ENTRY_DOC`, `api/auth.py:111`). The parser splits at the **first** colon so later colons stay secret material (`:117-136`).
- `sk-`-prefixed entries and the legacy `principal:admin:` shape are rejected as configuration defects (`:124`, `:133-135`; classifier `_entry_defect`, `:139-154`).
- Administrator authority comes from which list supplied the entry (`_configured_entries`, `:216-219`) — never from text in the key.
- Both the bare secret and the full `principal:secret` entry authenticate (`:395-400`); this is the documented migration path from legacy plain keys.
- One credential authenticating as two identities maps to `None` — authenticates nobody — both at startup (`ambiguous_api_key_entries`, `:170-213`) and at resolution time (`_build_token_index`, `:402-422`).
- Consequence for identity: these principal names live only in process configuration. Restarting with a changed `API_KEYS` list silently re-keys every fact previously written under the old principal string.

### 1.4 JWT / OIDC

`auth_jwt.py:73-95`: the JWT `sub` becomes `Principal.user_id` verbatim; `preferred_username` or `name` becomes `username`; a missing `sub` is an `AuthError` (`:87`). So today **the issuer's namespace is the user namespace**: whatever `sub` the issuer mints is what lands in `workspace_access.user_id`, goals' owner, audit `user_id`, etc. `_principal_from_identity` (`api/auth.py:283-292`) adds the implicit `user` role and passes roles only from the signed claim.

### 1.5 `HiveAccount` — every field

`packages/hive-conductor/backend/models/schemas.py:323-344`:

| Field | Line | Notes |
|-------|------|-------|
| `id: str` | `:326` | hive's own row id (its store is "keyed by random user ids" — `username_registry.py:3`) |
| `user_id: str = ""` | `:327` | a second, usually-empty identity slot on the same row — no code in this worktree populates or reads it (grep; **UNVERIFIED** beyond this worktree) |
| `username: str` | `:328` | uniqueness enforced externally by the claim index, not by the row |
| `password_hash: str` | `:329` | verified via `maistro.security.passwords.verify_password` (`:336-339`) |
| `role: Literal["admin","user"]` | `:330` | two-value hive role; admin bypasses everything (`:341-344`) |
| `is_active: bool = True` | `:331` | no disabled-reason, no timestamps around the flip |
| `permissions: list[str]` | `:332` | the flat permission vocabulary (§2); admin ⇒ `has_permission` always true (`:341-344`) |
| `did: str \| None` | `:333` | decentralized-identifier slot |
| `created_at: datetime` | `:334` | no `updated_at`, no `deactivated_at` |

`SessionInfo` (`:347-352`) is the whoami projection: `user_id`, `username`, `role`.

Note the collision hazard already inside the row: `HiveAccount.id` and `HiveAccount.user_id` are two different strings for the same person, and `username_registry` maps usernames to `user_id` (`username_registry.py:43-51`) while session lookup uses `sess["user_id"]` → `stores.users.get(sess["user_id"])` (`routes/auth.py:1422`).

### 1.6 `username_registry` — why it exists, and the quarantined duplicates

- The hive users store is keyed by random ids and "cannot itself enforce username uniqueness. This module owns the separate username index" (`username_registry.py:1-7`).
- Claims live in a separate JSON store (`CLAIM_STORE`, `:19`) with schema versioning (`:20`, validated `:54-60`); persistent creation is one transaction inserting claim + user row together (`:191-201`), and a backend that cannot allocate atomically is refused outright (`:194-197`).
- `normalize_username` (`:34-36`, strip + casefold) is a **duplicate implementation** of `users/model.py:53-60` (`normalize_username`, strip + casefold). Same algorithm, two owners.
- **The quarantined historical duplicate**: legacy rows that share a normalized username cannot be indexed as active — `migrate_legacy_claims` writes a claim with `status: "quarantined"`, `candidate_user_ids: [...]`, `reason: "duplicate historical username"` (`:143-163`, quarantine record at `:156-162`). `resolve()` answers only active claims (`:126-127`), so a quarantined name is unlogginable until an operator intervenes. Stale claims pointing at deleted users also refuse rather than self-heal (`_reject_existing_claims`, `:165-183`: "username claim needs operator repair", `:183`).

### 1.7 OAuth linked identities

- `OAuthIdentity` carries the verified `subject` and the `local_user_id` it converts to (`oauth_login.py:187-195`); the persisted link record is strictly `{provider, subject, local_user_id}` — a client "can neither assert a subject it did not prove nor pre-link one" (`:65` comment) — keyed `(provider, subject)` (`:241-243`).
- Conversion goes through `PendingConversionStore`: 256-bit single-use tickets, TTL-bounded, **process-local** — "a restart asks the person to sign in again rather than persisting verified identities on disk" (`:114-123`).
- Route surface: `/oauth/{provider}/start` (`routes/auth.py:902`), `/oauth/{provider}/link/start` (`:936`), `/oauth/{provider}/callback` (`:1023`), `/oauth/{provider}/convert` (`:1157`).
- Full `OAuthIdentity` field list: **UNVERIFIED** (only `subject`/`local_user_id` constructor kwargs captured at `:187-195`).

### 1.8 `"dev"` — the auth-disabled identity, hardcoded

`"dev"` is what every caller becomes when no auth backend is configured: `resolve_token_principal` returns `Principal(user_id="dev", roles={"admin","user"})` (`api/auth.py:376-380`), and `verify_api_key` repeats it (`:445-449`). Every `RequireAuth` consumer receives `Principal | None` (`:481`) — `None` meaning auth-disabled — and many routes re-derive the fallback themselves:

| Site | Behavior |
|------|----------|
| `maistro-server/src/maistro_server/api/workspace_access.py:39-41` | `user_id()` helper returns `"dev"` when auth is `None` |
| `…/api/tasks.py:34` | same pattern inline |
| `…/api/canvas.py:167` | same pattern inline |
| `…/api/delegation.py:25` | `owner = "dev" if auth is None else auth.user_id` |
| `…/api/ws.py:95` | returns `"dev"` |
| `maistro-core/src/maistro/workspaces/wiring.py:52` | `DEFAULT_WORKSPACE_OWNER: Final = "dev"` — default Workspaces are created **owned by `"dev"`** |
| `hive-conductor/backend/services/tool_primitives.py:56,58` | actor falls back to `"dev"` from principal/dict |
| `hive-conductor/backend/routes/agents.py:61`, `routes/workspaces.py:88`, `routes/workspace_projects.py:35` | `optional_actor_id(request, default="dev")` |
| `hive-conductor/backend/services/chat_completion.py:1620-1623` | the one hardened site: widget creation **refuses** instead of pooling unidentified callers ("The old `user_id or \"dev\"` pooled every unidentified caller into one layout") |
| `hive-conductor/backend/routes/profile.py:35` | documents the removal: "There is no fallback identity. This used to return the literal `\"dev\"`" |

Count: **18 non-test sites** (grep `"dev"` excluding tests/`__pycache__`, this worktree; two of the 18 are the observability `mode="dev"` false positives at `observability/tiers.py:55,66,100` — those are PII-tier literals, not identity; excluding them the identity sites are 15, still listed above in full).

Effect: in an auth-off deployment, one implicit account owns the default Workspaces (`wiring.py:52`), passes every ownership check, and shares attribution with every other anonymous caller — all with no row in any table, and no way to disable it short of configuring auth.

---

### 1.9 Where the typed Principal is constructed (the cutover surface)

Grep over non-test code for `Principal(user_id=` and `from_legacy_dict(` finds **7 construction sites**; six are individually identified here, the seventh was not inspected (**UNVERIFIED**):

| Site | What it builds |
|---|---|
| `api/auth.py:292` | `_principal_from_identity` — provider identity → typed Principal; roles = signed claim ∪ `"user"`; `username` carried from the issuer |
| `api/auth.py:380` | dev sentinel (`"dev"`, admin+user) in `resolve_token_principal` |
| `api/auth.py:415` | key-index Principal from `principal:secret` config — **`username` is not set here**, so `actor_id()` (`principal.py:75-77`) falls back to the config label and `audit_label()` renders it verbatim (`:79-81`) |
| `api/auth.py:449` | dev sentinel again inside `verify_api_key` |
| `hive-conductor/backend/middleware/auth.py:222` | `Principal.from_legacy_dict(user)` — the per-request bridge from hive session **dicts** to the typed class (bridge docstring: "Bridge hive session dicts during cutover migration", `identity/principal.py:104-121`) |
| `hive-conductor/backend/routes/hitl.py:539` | `Principal.from_legacy_dict(user).audit_label()` — audit labels on the HITL surface |
| inverse bridge | `to_legacy_dict` (`identity/principal.py:123-146`) — "Temporary adapter for code not yet migrated off dict principals" |

Read together: hive's AuthMiddleware converts every session dict to the typed Principal on every request (§2.2), which is why fields like `elevated_task_grants` exist on `identity.Principal` (`principal.py:62-63`) even though no maistro-server route mints them — the typed class was shaped to receive whatever the hive session dict already carried.

## 2. Authorization and permissions

### 2.1 What hive-conductor's `services/authorization.py` actually is

`packages/hive-conductor/backend/services/authorization.py` is the **HTTP capability policy table**, not a store. Note up front: it already imports `from maistro.identity import Principal` (`:12`) and its module docstring says "Canonical HTTP capability policy shared by middleware and the UI contract… every request still passes through `required_permission` in AuthMiddleware" (`:1-5`) — this file is a cutover artifact, mid-merge by construction.

| Piece | Lines | What it does |
|-------|-------|--------------|
| `PROTECTED_OPS` | `:17-111` | Method+path-prefix → permission string. The full permission vocabulary: `harness.execute` (`:19,:33,:58`), `rsi.execute` (`:20,:53,:59`), `rum.read` (`:26`), `config.delete` (`:29`), `agents.delete` (`:30`), `skills.delete` (`:31,:108`), `mcp.delete` (`:32`), `containers.control` (`:34,:47`), `credentials.write` (`:35,:76,:99`), `dags.write` (`:36,:48-50,:56,:100`), `schedules.write` (`:37,:51,:101`), `workspaces.write` (`:38,:52,:102,:109`), `projects.write` (`:40,:83`), `config.write` (`:43-44,:72,:79,:94-96,:105-107`), `mcp.write` (`:44,:96,:106`), `agents.write` (`:45,:97`), `eval.score` (`:66`), `approvals.resolve` (`:71`), `billing.write` (`:91`) — ~19 distinct strings |
| `SURFACE_POLICY` | `:115-120` | Named UI surfaces (settings/credentials/integrations/rsi) → the same permission strings |
| Carve-out helpers | `:123-195` | Per-member presentation surfaces (Home, Project composition, Attention dismiss, interaction remind) exempt from the app-level gate because routes re-check membership themselves |
| `required_permission` | `:198-229` | The lookup: `POST /v1/workspaces` open (`:201-202`), `/feedback` open (`:208-209`), "no URL-suffix carve-outs (#403): the former endswith(\"/invoke\") exemption granted any future route with that suffix a silent elevation bypass decided purely by URL naming" (`:203-207`) |
| `principal_has_permission` | `:232-253` | Effective grant check against a `Principal` or a legacy dict; admin ⇒ true (`:241-242`); task-scoped grants honored only with `task_id` (`:246-251`) |
| `capability_snapshot` | `:256-318` | No-store, explainable snapshot for the UI: per-permission `assigned` / `elevated` / `effective` / `can_elevate` with a human reason (`:271-288`), surface list (`:289-302`), and the session-level grant bookkeeping (`elevated_task_grants`, `elevated_task_expiries`, `:310-315`) |

The permission vocabulary lives on two carriers: `HiveAccount.permissions` (`schemas.py:332`) and the session dict's `elevated_*` maps (`routes/auth.py:616-629`).

### 2.1b The permission vocabulary, enumerated

All strings that appear in `PROTECTED_OPS`/`SURFACE_POLICY` (`authorization.py:17-120`), with representative guards:

| Permission | Guards (method, path) |
|---|---|
| `config.write` | POST/PUT/PATCH settings, providers, capabilities (`:43-44`, `:79`, `:94-96`, `:105-107`) |
| `config.delete` | DELETE settings (`:29`) |
| `credentials.write` | POST/PUT/DELETE credentials, incl. credential test = same trust decision (`:35`, `:76`, `:99`) |
| `mcp.write` / `mcp.delete` | MCP server surfaces (`:32`, `:44`, `:96`, `:106`) |
| `agents.write` / `agents.delete` | agent CRUD (`:30`, `:45`, `:97`) |
| `skills.write` / `skills.delete` | skill CRUD (`:31`, `:98`, `:108`) |
| `dags.write` | DAGs, optimizer, HITL, schedules-adjacent, chat workflow execution (`:36`, `:48-50`, `:56`, `:100`) |
| `schedules.write` | schedules (`:37`, `:51`, `:101`) |
| `containers.control` | container lifecycle (`:34`, `:47`) |
| `workspaces.write` | workspace mutations (`:38`, `:52`, `:102`, `:109`) |
| `projects.write` | project CRUD + onboarding wizard (`:40`, `:83`) |
| `harness.execute` | harness GET/POST/DELETE (`:19`, `:33`, `:58`) |
| `rsi.execute` | RSI/evolution (`:20`, `:53`, `:59`) |
| `eval.score` | POST eval-judge — "an evaluated-effect mutation, not a read (#2470): the trigger launches a billed model call" (`:60-66`) |
| `approvals.resolve` | capability approval resolution ("authority-bearing decision with its own approver scope") (`:67-71`) |
| `billing.write` | referral settlement/reversal — "the engine-side commercial ledger adapter" (`:84-91`) |
| `audit.write` | POST audit (`:57`) |
| `rum.read` | cross-principal RUM aggregate read-back (#1420) (`:23-26`) |
| `dags.write` (chat) | `/v1/chat/workflows` — "can invoke mutating nodes through the shared approval capability" (`:54-56`) |

Nineteen distinct strings. None of them appears in the workspace model (`workspaces/authorization.py:16-18`), the `User` role set (`users/model.py:87`), or `HiveAccount.role` (`schemas.py:330`) — they exist only in this table plus whatever carriers hold them.

### 2.2 Two middlewares: one real, one placeholder

| Middleware | Defined | Installed | What it actually does |
|---|---|---|---|
| `AuthMiddleware` | `hive-conductor/backend/middleware/auth.py:182` | `main.py:354` | The real HTTP gate: `_required_permission` delegates to `authorization.required_permission(request.method, request.url.path)` (`:311-315`) and enforcement runs per request (`:364`). It also performs the per-request cutover bridge `Principal.from_legacy_dict(user)` (`:222`, see §1.9). Public-path exemptions live in its route table (cross-referenced from `middleware/security_headers.py:110`) |
| `PrivilegeMiddleware` | `hive-conductor/backend/middleware/privilege.py:15-24` | `main.py:353` | **Placeholder.** Own docstring: "Placeholder middleware boundary for future path-level privilege checks. The class remains installed as an adapter seam even while the current policy table is empty". `dispatch` is literally `return await call_next(request)` (`:23-24`); `_ADMIN_PATHS` is an empty frozenset (`:11`) and `_ADMIN_PREFIXES = ("/v1/settings",)` (`:12`) is consulted by nothing in the file |

Any account of this backend that says "PrivilegeMiddleware enforces admin paths" is contradicted by the code. Permission enforcement is `required_permission` inside AuthMiddleware (§2.1) plus in-route workspace membership checks. The placeholder exists so future path-level checks can be added "without changing FastAPI application wiring" (`privilege.py:17-21`) — it is a seam, not a control.

### 2.3 Elevation: task-bound grants, TTL, `verify_task_elevation`

All in `packages/hive-conductor/backend/routes/auth.py`:

- `POST /elevate` (`:1413+`): requires a live hive session (`:1417-1421`); re-verifies the **password** with equal-cost verify so a deleted user row does not answer faster (`:1435-1440`); throttled separately and more tightly than login, keyed on the session not the username, to stop a stolen session from grinding the privilege check (#366, `:1424-1433`).
- Requested permissions are intersected with the account's assigned list: `granted = [p for p in requested if user.has_permission(p)]` (`:1443-1449`) — elevation can never exceed assignment.
- **Task binding (#1239)**: before granting, `_lookup_canonical_task(body.task_id)` is consulted; a non-admin elevating a task they do not own is refused (`foreign_task`, `:1453-1463`), and elevating a terminal task is refused (`:1464-1475`). The grant is issued with a TTL and expiry stamp (`:1477-1479+`) and stored inside the session cookie store under `_SESSION_LOCK` (`:1479+`; grant maps minted empty in `_issue_session`, `:616-629`).
- **TTL**: `_elevation_ttl_seconds` (`:191-207`) — default 15 minutes (`_ELEVATION_TTL_SECONDS`), and `HIVE_ELEVATION_TTL_SECONDS` "can only SHORTEN it: the value is clamped to the 15-minute default from above and to one second from below" (`:194-198`). Grants die with the task or the clock.
- **Consumption**: `verify_task_elevation(user, task_id, permission)` (`:471-504`) enforces, in order: task-id shape (`:483-485`), admin bypass (`:486-487`), permission assigned (`:488-489`), an active unexpired grant bound to that exact task (`:490-495`), canonical-task liveness and ownership (`:496-501`), and refuse-if-known-missing (`:502-503`). Reasons are machine-comparable strings (`invalid_task_id`, `task_not_elevated`, `terminal_task`, `foreign_task`, `task_missing`, `granted`).
- **Revocation**: per-session per-task (`revoke_task_elevation`, `:654-683`) and task-wide (`revoke_task_elevation_for_task`, `:684-697+`).
- `get_current_user` projects active grants into the dict principal (`elevated_permissions`, `elevated_tasks`, `elevated_task_grants`, `elevated_task_bound`, `elevated_task_expiries`, `:512-575`), and `user_has_permission(session_id, perm)` (`:576+`) is the session-shaped twin.
- `Principal.has_permission` (`identity/principal.py:83-102`) mirrors this exactly for the typed principal, with the #1239 SECURITY-REVIEW comment that task-scoped checks consult only the task-bound grants, "flattened session-wide permissions are never consulted" (`:86-89`).

Storage caveat: elevation grants live in the hive session store (process state behind `_SESSION_LOCK`); there is no durable grant table in this worktree (grep found none; **UNVERIFIED** whether an external session backend exists in deployments).

### 2.4 What maistro-server has instead

- `RequireAuth = Annotated[Principal | None, Depends(verify_api_key)]` (`api/auth.py:481`) — authentication only. `None` means auth disabled, and routes decide what that means (usually `"dev"`, §1.8).
- `WorkspaceAction` — exactly two actions: `VIEW`, `ADMINISTER` (`maistro/workspaces/authorization.py:16-18`).
- `decide_workspace_action` (`:44-64`): "The one Workspace rule" — missing membership raises `WorkspaceAuthorizationDenied` with `membership=None`, which reads as missing-Workspace so existence is never disclosed (`:57-61`); `VIEW` passes for any member; only `can_administer` (owner) passes `ADMINISTER` (`:62-64`).
- `WorkspaceAuthorizer.require(principal_id, workspace_id, action)` (`:67-87`): blanks-check the principal id (`:77-78`), fetch membership (`:85-86`), decide.
- HTTP helpers in `api/workspace_access.py`: `require_workspace_membership` → VIEW (`:90-96`), `require_workspace_owner` → ADMINISTER (`:99-105`), `workspace_denial` maps member-without-action to 403 and everything else to 404 (`:44-62`), and `authorized()` wraps store calls because "the canonical store re-resolves the acting principal's authority inside the store call (#1150)" (`:44-53`, `:65-75`).
- Membership roles: `WorkspaceRole` with `OWNER` (`workspaces/model.py:30`); `can_administer` is OWNER (`:96`); creator is provisioned OWNER (`:101-121`).
- Platform role lives on `User.role` (`member`/`admin`, `users/model.py:87`) and on `Principal.is_admin` (`identity/principal.py:71-73`) — but no maistro-server route in this worktree consumes `is_admin` for a permission table; the workspace checks are the only server-side gate found.

### 2.5 The gap, stated plainly

The two models are **not reconciled**, and neither is "wrong" — they govern different surfaces today:

| Dimension | hive-conductor | maistro-server |
|---|---|---|
| Vocabulary | ~19 flat permission strings (`PROTECTED_OPS`, §2.1) | 2 workspace actions + platform `admin` role |
| Carriers | `HiveAccount.permissions` (`schemas.py:332`) + session elevation grants (`routes/auth.py:616-629`) | `WorkspaceMembership.role` (`workspaces/model.py:70-71`) + `Principal.roles/permissions` |
| Elevation | Yes — password re-check, task-bound, TTL, revocable (§2.3) | None. `elevated_task_grants` exists as **fields** on `identity.Principal` (`principal.py:62-63`) and `from_legacy_dict` can fill them (`:119-120`), but no server route mints or checks them in this worktree (**UNVERIFIED** beyond server API tree) |
| Enforcement point | Per-request table lookup in AuthMiddleware + in-route membership checks | In-store re-check at the write boundary (#1150) + route helpers |
| Admin semantics | `HiveAccount.role == "admin"` bypasses `has_permission` (`schemas.py:341-344`); `role == "admin"` bypasses elevation checks (`routes/auth.py:486-487`) | `Principal.is_admin` bypasses `has_permission` (`principal.py:90-91`); workspace authority ignores roles entirely — only membership |
| Who is "admin" | Whatever the hive row says | Whoever the issuer's signed claim or the admin API-key list says (`api/auth.py:414`) |

Three concrete contradictions a merger must face:

1. `admin` on `HiveAccount` and `admin` on `Principal.roles` are different populations with different sources (hive DB row vs issuer claim vs `ADMIN_API_KEYS`), yet both are spelled `admin` and both bypass everything.
2. The permission strings (`dags.write`, `credentials.write`, …) have no workspace-model translation. A member of a Workspace cannot hold `dags.write`; a holder of `dags.write` need not be in any Workspace. `authorization.py` already runs on `Principal` (`:12`), so the *plumbing* is merged; the *policy* is not.
3. `has_permission` is implemented three times with different bypass rules: `HiveAccount.has_permission` (`schemas.py:341-344`), `identity.Principal.has_permission` (`principal.py:83-102`), and `authorization.principal_has_permission` (`:232-253`) — the last one exists specifically to "mirror the middleware's effective grant check" for dict principals (`:238`).

---

### 2.6 The remaining maistro-server gates: CSRF and ambient-credential suppression

- **CSRF on cookie auth** — `_check_cookie_csrf` (`api/auth.py:67-109`): a request authenticated by the session cookie must carry the CSRF header on state-changing methods, "cross-site CSRF defense, ADR-113026-c5ef" (`:103-105`); refusal is 403.
- **One credential, one judgement (#2315)** — a presented Bearer suppresses the ambient cookie backend (`_authenticate_via_providers`, `:310-317`, `:323-326`), so a rejected credential cannot degrade into "authenticated as whoever the cookie names" (`:310-317`).
- **Selection contract** — `resolve_principal` (`:339-366`): the API-key index classifies credentials it knows first; everything else is judged by the OIDC issuer, and an issuer rejection is the final answer (`:356-359`, `:365-366`). `AuthError` becomes 401 with `WWW-Authenticate` (`:465-470`).

These gates are orthogonal to the §2.4/§2.5 permission models: they decide *who* made the request, not *what* they may touch.

### 2.7 Hive identity lifecycle: registration and auth sessions

**Registration** (`routes/auth.py` `POST /register`, `:1227-1262+`):

- Public signup creates `role=user` only; passwords hashed with Argon2id (SECURITY-REVIEW comment, `:1229`).
- Throttled before the availability check and before hashing (#366, `:1231-1236`) — "it also creates rows, so an unbounded stream is a storage attack as well as a memory one" (`:1234-1235`).
- A **durable registration policy** decides, and fails closed: "no record, unreadable record, or an instance still mid-bootstrap all read as closed" (#313, `:1237-1244`). The comment records what replaced: the old gate `len(stores.users) > 0` "meant finishing setup turned public signup ON forever" (`:1239-1241`).
- Denial reasons are uniform toward the caller (anti-enumeration, #366, `:1241-1243`); the machine-readable reason goes to the audit log (`:1246-1251`).
- Invitation tokens: validated at the body level (`RegisterBody.validate_invitation_token`, `:241`), redeemed **before** password hashing via atomic `JsonStore.put_if_absent` (`:1255-1256`). Username/password validators at `:253`/`:262` (structure verified; bodies skimmed).

**Auth sessions** (cookie-backed, server-side dicts):

- `_issue_session` mints the session with `user_id`, `username`, `role` and empty elevation maps (`:616-629`, §2.3).
- `_resolve_session(session_id, *, refresh_activity, now)` — "Resolve and optionally touch one session as one locked operation" (`:338-345`); expiry computation helpers at `:303-336`.
- Logout `:1355`, whoami `:1387`, capability snapshot route `:1398` (feeds `capability_snapshot`, §2.1).

Contrast: maistro-server has no server-side session lifecycle beyond the BFF cookie (`session_auth.py`) and stateless bearer verification (`verify_api_key`, §1.3). Post-merge, hive's session store — including its elevation grants (§2.3) — has no counterpart on the server side.

## 3. What references a user today

### 3.1 Identifier volume (grep counts, non-test, this worktree)

| Identifier pattern | Non-test hits | Where they cluster |
|---|---|---|
| `principal_id=` | **321** | workspace authorizer/store seams, runs access, durable-run boundaries |
| `actor=` | **303** | backlog agent surface, run admission, audit bridges |
| `user_id=` | **290** | hive routes/services, workspace store calls, episodic/decision stores |
| `owner_user_id` | **48** | user-model facts (server API + core store/types) |
| `acting_user_id` | **40** | user-model service calls (`api/user_model.py:196,213`) |
| `creator_user_id` | **19** | workspace creation (`workspaces/model.py:101`, `store.py:48,156,183`) |
| `requested_by` | **17** | backlog items, interactions |

### 3.2 Store-by-store: is the user reference validated against anything?

| Store | User reference (field, evidence) | Validated? | What breaks if `users.id` became an enforced FK today |
|---|---|---|---|
| **Workspaces / memberships** | `WorkspaceMembership.user_id` (`workspaces/model.py:70-71`); creation maps `creator_user_id → OWNER` (`model.py:101-121`); lookups `get_membership(workspace_id, user_id=…)` (`store.py:80-85`) | Membership-existence checks only (authorizer, §2.4; in-store re-check #1150). The id string itself is never checked against a user registry | `"dev"`-owned default Workspaces (`wiring.py:52`) reference a nonexistent row; workspace lookups for API-key principals (`"ops"`) and JWT `sub`s reference nonexistent rows |
| **Goals** | Goal owner field with owner-change rule ("the record carries both the old and the new owner", "must change the owner" — `goals/store.py:135,291`); protocol "Durable home of canonical Goals" (`:54`). Exact owner-field line in `goals/model.py`: **UNVERIFIED** (module header verified only) | Store enforces owner-change mechanics; not user existence | Same as workspaces: goals authored by `"dev"`, key principals, or subs reference nothing |
| **Backlog claims** | `BacklogClaim.claimed_by: str` (`backlog/model.py:332`, validator `:337`); comparisons against a caller-supplied `actor` string (`backlog/agent_surface.py:176,205,226,260`) | Equality against the caller's self-declared actor string. No registry | Nothing structural — but claims made by `"dev"`/agents remain permanently orphaned; agent actors (`claimed_by` holding agent ids) cannot be FK'd to a human-users table |
| **Sessions (conversation)** | **No user reference at all.** Columns: `session_id` PK, `seq` PK, `role`, `content`, `timestamp` (`alembic/versions/005_engine_runtime_tables.py:59-72`); protocol has no owner parameter (`protocols/memory.py:451-496`) | — | Nothing to backfill from; ownership must be added as a new column + migration (see §4) |
| **`decision_preference_heads`** | `user_id TEXT PRIMARY KEY` (migration `080_decision_preference_learning.py:38`) | None — table predates any users table; ids are whatever `ctx.user_id` was (subs, `"dev"`, key principals) | FK would reject every pre-existing head row whose id is a sub/`"dev"`/config string unless rows are created or ids migrated |
| **`decision_feedback_events`** | `user_id TEXT NOT NULL` (`080:48`), index `(user_id, recorded_at)` (`:64`) | None | Same |
| **User-model facts** | `UserModelFact.owner_user_id` — docstring already says "(the canonical user id)" (`memory/user_model/types.py:116,121`), validated **only as non-blank** (`:151-152`); server API scopes reads by `authenticated_user_id(auth)` (`api/user_model.py:189,196,213`) | Format check only; the "canonical" claim is aspirational | Closest to FK-ready of all stores, but historical rows written under `"dev"`/subs would violate |
| **Episodic memory** | `user_id: str \| None` scope axis on store calls (`memory/episodic/store.py:92-99,142-151`); reads without any axis skip scope filtering entirely (`:159`) | None — optional string | N/A — `None`-scoped memories have no owner to FK |
| **Runs / attempts** | `actor_principal_id`, `initiating_principal_id`, `acting_principal_id` (`runs/access.py:34-36`); agent-on-behalf-of check compares sentinel-Principal `owner` to `authenticated_principal.id` (`:60`); legacy bridge accepts `legacy_actor_principal_id` (`:77-83`) | Structural checks only (agent-owner equality); ids are sentinel-Principal ids — a **different namespace** (§1.2) | Runs admitted under sentinel `id`s (agent ids, human ids from either Principal flavor) would need a cross-namespace mapping first |
| **`audit_log`** | `user_id TEXT NOT NULL DEFAULT ''` (`005:85`); sqlite twin same (`persistence/sqlite_audit.py:31`); filter params optional (`:71-77`) | None; **empty string is a legal value** | FK would break the default immediately — `''` is not a user id; append path writes `''` on agent-only events |
| **Interactions** | `user_id` parameters throughout (`hive-conductor/backend/services/interactions.py:146,351`); reads gated by `is_member(user_id, workspace_id)` (`:372-375`) | Validated against **workspace membership**, never against a user store | Membership ids are the same opaque strings as everywhere else; FK exposes the same mismatch |

### 3.3 The one-line summary of §3

Every store validates the *relationship* it owns (membership, claim ownership, grant binding) and none validates the *identity string* itself. The strings arrive from five minting authorities (§1.1) and the stores cannot tell them apart. `UserModelFact.owner_user_id` is the only field whose documentation already claims the canonical namespace (`types.py:116`) — it is currently honored by convention, not enforcement.

---

### 3.4 Where the identifiers cluster

Top files by non-test hit count (grep, this worktree):

| Pattern | Heaviest files (hits) |
|---|---|
| `principal_id=` | `maistro_server/api/projects.py` (27), `maistro/workspaces/backlog_history/recording.py` (14), `maistro/tasks/queue.py` (14), `maistro/runs/pg_store.py` (13), `maistro_turing/goal_persistence.py` (12) |
| `user_id=` | `maistro/tasks/queue.py` (22), `maistro/security/sentinel/policy.py` (12), `hive-conductor/backend/adapters/task_backend.py` (12), `hive-conductor/backend/services/workspace_authority.py` (9), `hive-conductor/backend/services/engine.py` (8) |

`maistro/tasks/queue.py` appears at the top of **both** lists — the task queue is where the `principal_id` and `user_id` namespaces physically meet, which makes it the highest-leverage place to observe whether the two spellings refer to the same people. Nothing in this worktree asserts that they do.

### 3.5 Store-seam deep dives (signatures, not summaries)

**Workspaces store** (`maistro/workspaces/store.py`):

| Signature | Lines | Identity handling |
|---|---|---|
| `create_workspace(..., creator_user_id)` | `:48` | creator becomes OWNER via `creation_memberships` (`model.py:101-121`; creator non-owner refused `:120-121`) |
| `list_for_user(user_id)` | `:74`, `:286` | filter on bare string |
| `get_membership(workspace_id, user_id)` | `:80-85` | the seam `WorkspaceAuthorizer` calls (`authorization.py:86`) |
| membership write | `:93`, `:116` | `user_id` + role |
| `remove_member(workspace_id, *, user_id, principal_id: str \| None = None)` | `:122-124` | the one seam that names **actor** (`user_id`) separately from an optional delegated **principal** (`principal_id`) |
| in-memory twin | `:186-192` | keyed `(workspace_id, user_id)` |

**User-model facts** (`maistro/memory/user_model/`): fact key = `owner_user_id` + `0x1f` + normalized statement (`types.py:104-110`); `UserModelFact.owner_user_id` documented as "(the canonical user id)" (`:116-121`) and validated **only as non-blank** (`:151-152`); store methods `append_revision` (`store.py:35-37`), `current` (`:51`), `history` (`:55`), `list_for_user` (`:58-64`, tombstone-aware), `tombstone` (`:67+`).

**Audit** (`persistence/sqlite_audit.py`, migration `005:74-100`): `user_id TEXT NOT NULL DEFAULT ''` (`sqlite_audit.py:31`; PG `005:85`), column list `:58` / PG `:77-96`, optional filter params `user_id`/`agent_id`/`org_id` (`:71-77`, writes `:161-169`); indexes `(user_id, timestamp)` and `(agent_id, timestamp)` (`005:99-100`). Empty string is a first-class value for agent-only events.

**Runs admission** (`maistro/runs/access.py`): `actor_principal_id` / `initiating_principal_id` / `acting_principal_id` (`:34-36`); the on-behalf-of rule compares sentinel-Principal fields (`acting.kind != "agent" or acting.owner != ...`, `:60`); legacy bridge `require_admitted_actor(legacy_actor_principal_id)` (`:77-83`). The namespace here is the **sentinel** Principal's (`id`, `kind`, `owner` — §1.2), one of the two different human-id spellings in circulation.

### 3.6 The seams where the namespaces physically meet

Four places where two identity spellings occur on one seam — the highest-signal evidence for §7's namespace questions:

1. **Sentinel policy renames `id` → `user_id`.** `_AuthContext(user_id=principal.id, roles=...)` (`maistro/security/sentinel/policy.py:92`), and `user_id=auth.user_id` in tool-gating paths (`:477`, `:591`, `:622`, `:628`). Inside the sentinel world the human key is *called* `user_id` but is *sourced from* `Principal.id` — whose minting authority is whoever built that Principal (§1.9). A field name, not a contract.
2. **One task-queue record, two identity fields.** `maistro/tasks/queue.py` threads `user_id` and `service_principal_id` together on the same request/record: `:120-121` (admission: `user_id=user_id or request.user_id or ""` next to `service_principal_id`), `:492-493` (record projection), `:742-757` (acceptance policy). The empty-string fallback on `user_id` (`:120`) means the human axis is optional while the service axis is not.
3. **Runs persistence names it `actor_principal_id` end to end.** `runs/pg_store.py` carries it through every admission path (`:330`, `:349`, `:364`, `:390`), bridges legacy values (`legacy_actor_principal_id=actor_principal_id`, `:419`), and normalizes via the `identities` dict from `runs/access.py` (`:428`, §3.5).
4. **Two API families, two parameter names for the same caller.** maistro-server Projects passes `principal_id=requester` on every store call (`api/projects.py:103`, `:171`, `:191`, `:209-211`, `:228`), while the Workspace APIs call the same value `user_id` (`workspace_access.py:39-41`). Same human, same request, two parameter names — chosen per API family, not per identity system.

Hive already routes workspace authority through the canonical WorkspaceStore (`hive-conductor/backend/services/workspace_authority.py:125-183`, durable-store detection `:154-183`), so the *stores* are converging even where the *names* are not.

## 4. Sessions vs users

### 4.1 The protocol has no concept of an owner

`SessionStore` (`packages/maistro-core/src/maistro/protocols/memory.py:451-496+`):

| Method | Lines | Signature (owner-relevant part) |
|---|---|---|
| `get_history` | `:454-461` | `(session_id, max_messages=None, ttl_seconds=None)` |
| `transcript` | `:463-474` | `(session_id, ttl_seconds=None)` — "retention is the TTL alone"; this is what ADR-048 search/aggregation reads |
| `append_messages` | `:476-490` | `(session_id, messages, turn_id=None)` — idempotent per turn identity (ADR-083026-5fab) |
| `produced_runs` | `:492-496+` | `(session_id)` — session→Run mapping (ADR-083026-56ee) |

No method takes a user, owner, or principal. The Protocol cannot express "may user A read session B".

### 4.2 The durable schema has no owner either

`alembic/versions/005_engine_runtime_tables.py:59-72`:

```python
op.create_table(
    "sessions",
    sa.Column("session_id", sa.Text, primary_key=True),
    sa.Column("seq", sa.Integer, primary_key=True),
    sa.Column("role", sa.Text, nullable=False),
    sa.Column("content", sa.Text, nullable=False),
    sa.Column(
        "timestamp", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
    ),
)
op.create_index("ix_sessions_timestamp", "sessions", ["timestamp"])
```

Five columns; none names a person. `session_turns` (migration `023_session_turns.py`) adds turn identity and Run provenance, still keyed by session id (**UNVERIFIED** at column level; existence verified via filename and `sqlite_sessions.py:76-81` mirror).

### 4.3 The implementations filter on `session_id` and nothing else

| Implementation | Read path | ACL check |
|---|---|---|
| `PgSessionStore` (`persistence/pg_sessions.py:50`) | `SELECT role, content FROM sessions WHERE session_id = $1 AND timestamp > to_timestamp($2) ORDER BY seq DESC LIMIT $3` (`:76-83`) | **None.** No user predicate exists to write |
| `SqliteSessionStore` (`persistence/sqlite_sessions.py:55`) | same shape (`get_history` at `:92+`) | **None** |
| `InMemorySessionStore` (`sessions/store.py:16`) | dict keyed by `session_id` only (`:21`, `:41-44`) | **None** |

### 4.4 Who mints `session_id`?

- **The client can.** The chat-completions request model carries `session_id: str | None = None` (`maistro-server/src/maistro_server/api/chat_completions.py:118`); it is "the conversation identity on the Run" and travels with the admission (`:232-233`, `:245`, `:291`). No format or ownership constraint on a client-supplied value is visible in the admission path (**UNVERIFIED** whether a downstream validator constrains it).
- hive-conductor's chat routes use a **user-scoped registry** above the raw store: `conversation_sessions.py` keeps records with `user_id` and `workspace_id`, refuses foreign reads (`record.user_id != user_id` → treated as missing, `:131`), checks workspace membership before creating (`_require_member`, `:117-120`), and lists only the caller's sessions (`:230`). Legacy dock sessions are adopted only when `user_id` and `workspace_id` both match (`:144-169`).
- Server-minted ids exist for a **different** concept: the BFF browser session cookie `session_id = uuid.uuid4().hex` (`api/session_auth.py:121`). That is the auth session, not a conversation.

So the answer to "can user A read user B's session by id?" is **split**:

1. **Through hive-conductor's chat routes**: no, provided every path goes through `conversation_sessions` — the registry refuses records whose `user_id` differs (`:131`) and membership-gates creation. This is a route/service-layer invariant, not a store invariant.
2. **Through the `SessionStore` directly**: yes. Anyone holding a `session_id` string can call `get_history`/`transcript` on any backend and read the full conversation. The store has no owner to check against. Any current or future caller that receives a session id over an API (clients mint their own ids per §4.4) and does not replicate the registry check reads across users. On the maistro-server side, no session-ownership check exists in the chat admission path in this worktree (grep of `chat_completions.py` finds no `get_history`/`SessionStore` reference — the server threads the id onto Run provenance; **UNVERIFIED** whether other server surfaces read session history without the hive registry).

**Security exposure, stated honestly:** the durable layer cannot enforce conversation privacy even for callers that want to. The `sessions` table would need an owner column (and backfill for existing rows) before any store-level ACL is expressible; today the only thing standing between arbitrary ids and cross-user reads is the convention that hive chat traffic goes through `conversation_sessions`. Session ids are also client-chosen, so there is no entropy guarantee at the store boundary.

---

### 4.5 The complete call surface of the session store

Every non-test call site of `get_history` / `transcript` / `append_messages` (grep, this worktree — there are exactly five):

| Call site | Method | Gate |
|---|---|---|
| `conversation_sessions.py:243` | `transcript(record.session_id)` | Reached through the registry's record-scoped lookup, which refuses records whose `user_id` differs from the caller (`:131`) |
| `conversation_sessions.py:270` | `get_history(session_id)` | Registry function; whether this exact path re-checks ownership is **UNVERIFIED** (body beyond signatures not read) |
| `conversation_sessions.py:300` | `append_messages(session_id, messages, turn_id)` | Same caveat |
| `maistro/agents/base.py:531` | `get_history(session_id)` | **No owner parameter exists to pass** — the core agent loop reads whatever session id it was handed |
| `maistro/agents/base.py:610` | `append_messages(session_id, save_msgs, turn_id)` | Same |

The fourth row is the sharpest formulation of §4's exposure: the agent base class consumes conversation history with no identity argument at all, because the Protocol (§4.1) offers none. Any agent invocation that receives a foreign session id will read and extend foreign history; nothing in the type system or the store can stop it.

### 4.6 Who mints session ids — three different answers

| Surface | Mint | Gate at mint time |
|---|---|---|
| hive chat sessions (workspace/dock) | Server-minted `session_id=str(uuid4())` inside `create_session`, **after** `_require_member(user_id, workspace_id)` (`conversation_sessions.py:193-208`) | Workspace membership; record ownership thereafter (`:131`) |
| maistro-server chat completions | **Client-suppliable** `session_id` (`chat_completions.py:118`), default `None`, carried onto Run provenance (`:245`, `:291`) | None on the id itself |
| Browser BFF auth session | Server-minted `uuid4().hex` (`session_auth.py:121`) | Session-auth module (same file) |

Hive deployments therefore have reasonably-scoped chat sessions; the maistro-server chat surface accepts arbitrary client strings as conversation identity. The store layer (§4.2–4.3) cannot even distinguish these regimes — it never learned what an owner is.

### 4.7 Turn receipts — user-scoped state above the store, again

Hive chat tracks turn delivery in a separate in-process LRU keyed **`(user_id, turn_id)`** — `_record_turn_receipt` (`hive-conductor/backend/routes/chat.py:82-112`, cap `_MAX_TURN_RECEIPTS` with `popitem` at `:111`), looked up by `_lookup_turn_receipt(user_id, turn_id)` (`:115+`). The receipt carries `session_id`, `workspace_id`, `project_id`, `run_id`, `request_id`, content (`:98-108`). The same pattern as `conversation_sessions`: user-scoping is re-implemented one layer above an owner-less store, per feature, by hand.

## 5. The three things called "preference"

The distinction is settled and recorded in the new module's own docstring — `users/model.py:20-33` and the field comment at `:89-93`:

1. **`User.settings` — explicit, person-chosen settings.** "theme, default Workspace, notification defaults — as one document read with the user on every request" (`model.py:20-22`), stored as a dict on the row (`:93`), replaced whole via `update_settings` (`users/store.py:99-101`), refused for non-active users (`store.py:194-196`).
2. **Learned decision preferences — `maistro.decisions` Linear-TS heads.** "a versioned posterior plus an append-only feedback log, refit on a cadence", living in `decision_preference_heads` "keyed on this record's `id`" (`model.py:23-29`). The docstring states the stakes: "Conflating the two would put a trained model's concurrency and refit rules on a settings document, or hide a person's explicit choices inside a posterior" (`model.py:27-29`).
3. **Per-option "bias" is not stored at all.** It is sampled from the posterior at decision time — `DecisionRouter` ranks candidates from the loaded head state (`decisions/routing.py:147` `_among_candidates`, `:174` `_rank`); nothing per-option persists. The store persists only the head state and feedback events (`preference_store.py:88-105`; schema `080:38,48`).

### 5.1 How `load_head(user_id)` actually behaves

| File | Evidence | Behavior |
|---|---|---|
| `decisions/preference_store.py:88-90` | `InMemory…load_head`: `stored = self._states.get(user_id)` → returns state or fresh default | **Lazy/soft**: an unknown user gets a fresh default head; nothing must exist first |
| `decisions/preference_store.py:179-190` | SQLite twin: `SELECT state_json FROM decision_preference_heads WHERE user_id = ?` (`:182-183`) | Same soft default on no row |
| `decisions/preference_store.py:92-102` | `save_head(..., expected_version=…)` | Optimistic concurrency on the head version |
| `decisions/preference_store.py:108-120` | `consolidate_session(user_id, session_id, …)` drafts under `(user_id, session_id)` and saves with `expected_version=current.version` (`:119-120`) | Session-scoped draft merge |
| `decisions/routing.py:127-138` | `DecisionRouter._load_head`: store first, local fallback | Routing never requires existence |
| `decisions/routing.py:250-263, 293-310` | `on_context_change` / `on_send` both `await self._load_head(ctx.user_id)` before ranking | The id arrives from `DecisionContext.user_id` — the same opaque string as everywhere else |
| `decisions/refit.py` | `ridge_refit` `:80`, `evaluate_head` `:124`, `judge_promotion` `:157` | Refit/promotion operate on head states, not users; no existence checks (**UNVERIFIED** at body level beyond signatures) |
| `decisions/linear_ts.py` | No `load_head`/`save_head` symbols (grep) | The head math lives here (class consumed by `preference_store.py:34`); persistence is fully in `preference_store.py` |

Schema: `080_decision_preference_learning.py` — `decision_preference_heads.user_id TEXT PRIMARY KEY` (`:38`), `decision_feedback_events.user_id TEXT NOT NULL` (`:48`), index `(user_id, recorded_at DESC)` (`:64`). No FK (the referenced table did not exist when this migration landed).

**Consequence:** lazy creation means the decision system works for any `user_id` string today, including `"dev"` and raw JWT subs. If `User.id` becomes the enforced key, existing head rows keyed by other namespaces must be backfilled/mapped, or the router's lazy default will silently fork per-minting-authority posteriors.

---

### 5.2 How `user_id` reaches the decision system

- `DecisionContext.user_id: str` (`maistro/decisions/types.py:38`).
- hive-conductor's decision service constructs the context (`hive-conductor/backend/services/decision_routing.py:70`).
- The router loads the head for `ctx.user_id` before ranking (`routing.py:263` in `on_context_change`, `:310` in `on_send`) — the same opaque string every other store uses.

Whatever namespace feeds `DecisionContext.user_id` — hive account id, JWT sub, API-key label, `"dev"` — becomes the key of a trained posterior. That is the concrete sense in which the id namespace is load-bearing: it selects which learned preference model answers, and two spellings of the same person would silently get two different models.

### 5.3 The learning loop: sample, log, refit — with the user id at every step

- **Sampling is the bias mechanism, in code.** `LinearThompsonSamplingHead.sample_multiplier` draws per-feature θ from the posterior — `random.gauss(mean, math.sqrt(variance))` per dimension (`linear_ts.py:53-67`, explicitly `# nosec B311`) — and computes the utility from the *sampled* θ (`:67`). The head itself is "θᵤ residual on calibrated base log-odds with diagonal precision" (`:23-24`); `cold_start` is θ = 0, precision = 1 (`:34-41`). Nothing per-option is persisted — the table has only `user_id` → state (§5.1).
- **Propensity logging carries `user_id` per decision.** `_log_propensity` writes a `DecisionPropensityRecord(timestamp, user_id=ctx.user_id, workspace_id, family, chosen_id, …)` (`routing.py:337-350`); the propensity math lives in `decisions/propensity.py` (`ExploredKey` interval machinery, `:63+`; normal cdf/pdf `:54-58`).
- **Nightly refit is per-user, CAS-guarded, sentinel-gated.** `run_nightly_refit_for_user` ("Refit user head and promote when sentinel allows", `nightly.py:22-29`) runs `ridge_refit(events, state, …)` (`:47`), records the verdict (`:54`), and promotes by saving with `expected_version=state.version` (`:58`) — with an explicit concurrent-writer note: "Another writer (a feedback route's rank-1 update, another refit) moved the …" (`:59+`). Promotion stamps `promoted_revision=candidate_state.version` (`:57`); a failed judge keeps the incumbent and logs that too (`:43`, `:55-56`).

Consequence for the users table: the entire loop keys on `user_id` strings it never validates — feedback events, heads, propensity records, nightly refits. If the namespace splits (§5.2), each loop stage forks independently and silently.

## 6. What `maistro.users` must become — requirements (not design)

From §1–§5, the new store cannot be "the real root" unless it satisfies, at minimum:

Requirement → primary seam, as a reading map:

| Req | Deciding seam(s) | Deciding evidence |
|-----|------------------|-------------------|
| 1 | `UserStore.create(user_id=…)` | `users/store.py:59`; minters: `auth_jwt.py:73`, `api/auth.py:415`, §1.8 |
| 2 | dev-sentinel sites | §1.8 table; `workspaces/wiring.py:52` |
| 3 | sessions schema + Protocol | `005:59-72`; `protocols/memory.py:451-496` |
| 4 | heads table + lazy load | `080:38,48`; `preference_store.py:88-90,179-190` |
| 5 | audit columns | `005:85`; `sqlite_audit.py:31` |
| 6 | two uniqueness regimes | `username_registry.py:19` vs `users/pg_store.py:66-68` |
| 7 | permission vocabulary | `authorization.py:17-120` (§2.1b) vs `workspaces/authorization.py:16-18` |
| 8 | runs admission ids | `runs/access.py:34-83`; `sentinel/policy.py:92` |
| 9 | per-store policy | §3.2 table |
| 10 | credential contract | `users/store.py:16-24,173-186` |
| 11 | conformance bar | `users/store.py:1-7` |
| 12 | `HiveAccount.user_id` | `schemas.py:327` |

1. **Own the id namespace or map it.** Every `user_id`-shaped string in circulation — JWT `sub`s (`auth_jwt.py:73`), API-key principal labels (`api/auth.py:415`), `"dev"` (§1.8), `HiveAccount.id` and the empty `HiveAccount.user_id` (`schemas.py:326-327`), OAuth `local_user_id` (`oauth_login.py:188`) — must either be representable as `User.id` or explicitly linked to one. `UserStore.create` already accepts a caller-pinned `user_id` (`users/store.py:59`), which is the seam for external ids.
2. **Give `"dev"` a story.** 15+ hardcoded sites (§1.8) fabricate an admin principal that has no row. Either the sentinel identity becomes a real (bootstrap-owned) User row, or its production is confined to one chokepoint and its privileges to a real account.
3. **Sessions need an owner.** A `sessions` owner column plus store-level predicate (or an explicit, documented decision that conversation privacy is route-layer-only) — §4. The Protocol would grow an owner parameter; the migration must say what existing rows are owned by.
4. **Decision heads need a namespace decision, not necessarily a backfill.** `load_head` is already lazy (`preference_store.py:88-90,179-190`), so lazy creation keyed on `User.id` works going forward; pre-existing rows keyed by subs/`"dev"` need migration or an explicit orphan policy (§5.1).
5. **audit_log must keep representing "no human".** `user_id TEXT NOT NULL DEFAULT ''` (`005:85`) is load-bearing for agent-only events; an enforced FK needs a nullable/absent representation and a policy for historical `''` rows (§3.2).
6. **Consolidate the two username uniqueness regimes.** `username_registry` claim store (`username_registry.py:19`) and `canonical_users.username_key UNIQUE` (`pg_store.py:66-68`) implement the same invariant twice, with two copies of `normalize_username` (`username_registry.py:34-36` vs `users/model.py:53-60`), plus the quarantined duplicates (`:156-162`) that must be resolved before any constraint adoption.
7. **Absorb or explicitly reject the hive permission vocabulary.** ~19 permission strings, per-account assignment, and task-bound TTL elevation (§2) have no home in `User.role member|admin` (`users/model.py:87`) or `WorkspaceAction` (`workspaces/authorization.py:16-18`). The store need not hold permissions (they may stay on accounts/sessions), but the *decision* of where they live is a prerequisite for wiring.
8. **Runs admission ids must resolve.** `actor/initiating/acting_principal_id` (`runs/access.py:34-36`) mix sentinel-Principal ids (agent ids, `kind=agent` with `owner`) with human ids; a root users table needs an answer for machine actors (§1.2, §3.2).
9. **Validate-and-refuse policy at every seam.** Today every store is string-in/string-out (§3.2). Each consumer must state whether an unknown user id is a hard error (FK), a soft default (lazy head), or an attributed anonymous (audit) — per store, not globally.
10. **Preserve the equal-cost and disabled-lifecycle guarantees the module already carries.** Equal-cost authenticate (`users/store.py:16-24,173-186`), `UserDisabled` for correct-password-on-disabled (`:180-181`), delete-discouraged-in-favor-of-`set_status(DELETED)` (`:113-122`), hash never serialized (`model.py:134-142`). These are the parts of the contract other identity carriers (HiveAccount, API keys) do not have, and the reason to converge on this one.
11. **One conformance bar.** The module's own standard: three backends, one conformance suite (`users/store.py:1-7`, citing `tests/users/test_user_store_conformance.py`). Anything that becomes a user-adjacent store (sessions with owners, identity links) should meet the same bar.
12. **`HiveAccount.user_id` (`schemas.py:327`) must be dispositioned.** It is a second identity slot on the hive row, default-empty, unwired in this worktree. It is either the intended bridge to `User.id` (then it needs backfill + validation) or dead weight (then it should not survive the merge).

---

## 7. Open questions for the owner

1. **Which string IS the user id?** OIDC `sub` verbatim (issuer-trust, no synthetic layer), or a minted `User.id` plus a provider/subject link table? This decides whether `auth_jwt.py:73` changes and whether API-key principals can ever be FK targets.
2. **Are API-key principals users?** `principal:secret` labels (`api/auth.py:111`) act as `user_id` everywhere today. Machine/service identities in `users`, or a separate service-identity table the FK also accepts?
3. **What happens to `"dev"`?** A seeded real account per deployment (who owns the credential?), or eliminated by making auth-on mandatory and fixing the 15+ sites (§1.8)? What about workspaces already owned by `"dev"` (`wiring.py:52`) in existing deployments?
4. **Sessions:** owner column + backfill (owned by whom — the hive registry's `user_id` where one exists, and "unknown" otherwise), or an explicit decision that conversation transcripts are route-scoped ephemera with no store-level privacy? Related: do client-supplied `session_id`s (`chat_completions.py:118`) get format-constrained (server-minted or server-validated) as part of this?
5. **Do the quarantined duplicate usernames get resolved, merged, or left unlogginable?** (`username_registry.py:156-162`) — the unique constraint on `username_key` cannot adopt those names until someone picks winners.
6. **Where do hive permission strings and elevation grants live after the merge?** Options are real: on `User` (new table/JSON), on workspace membership (mapping to `VIEW`/`ADMINISTER`), or retained session-side as today. Whoever decides must also reconcile the three `has_permission` implementations (§2.5).
7. **Is task-bound TTL elevation a keeper?** It is the most mature piece of hive authz (§2.3) and has typed fields waiting on `identity.Principal` (`principal.py:62-63`) — but no server-side minter. Keep and port the minter, or retire with the hive session store?
8. **What does the FK do to `audit_log`?** Nullable `user_id`, a nullable-integer sentinel, or keep `''` and exclude audit from enforcement? Historical `''` rows are already in the wild.
9. **`HiveAccount.user_id` — bridge or corpse?** (§6.12) If bridge: who backfills it and what proves a hive row and a `User` row are the same person?
10. **Attribution vs deletion:** the store has both `delete` (`users/store.py:118-122`, "Destructive and rarely right") and `set_status(DELETED)`. Which one does any UI or API actually expose — and is hard `delete` reachable in production at all?

---

## Appendix A — method and reproducibility

- Worktree `/home/dev/Git/wt/maistro-server-merge` at HEAD `dd06180b58`; all `path:line` references are valid for that snapshot and may drift.
- Identifier counts: `grep -rn -F "<pattern>" packages/ --include="*.py"`, excluding `test` paths and `__pycache__`. Counts are keyword-argument-shaped occurrences (e.g. `user_id=`), not all mentions; they measure surface area, not semantics.
- The `"dev"` census excluded `developer`/`device`/`dev_` substrings and the observability PII-tier literals (`observability/tiers.py:55,66,100`, where `"dev"` is a mode name, not an identity).
- File reads were targeted sections (line-ranged), not always whole files; every claim beyond a read is marked **UNVERIFIED** in text.
- Read-only session: the only file written is this document.

## Appendix B — verification ledger

Verified directly in this session (read, not inferred): all `maistro.users` files; `authz_types.py`; `identity/principal.py` + server re-export; `api/auth.py` key sections; `auth_jwt.py` sub-mapping; `schemas.py` HiveAccount/SessionInfo; `username_registry.py` (1-210); `oauth_login.py` (60-270 region); hive `authorization.py` (full); `middleware/privilege.py` (full); `routes/auth.py` structure + `verify_task_elevation` + `elevate` (to `:1480`) + TTL helper; `workspace_access.py` (full); `workspaces/authorization.py` (full); `workspaces/model.py` + `store.py` signatures; `goals/store.py` excerpts; `backlog/model.py` + `agent_surface.py` excerpts; `sessions` protocol + all three implementations + migration 005 sessions/audit_log tables; `pg_sessions.py`/`sqlite_sessions.py`/`sessions/store.py`; `conversation_sessions.py` signatures + ownership checks; `chat_completions.py` request model + admission lines; `session_auth.py:121`; `preference_store.py` signatures + SQL; `routing.py` signatures; `refit.py` signatures; migration 080; user-model types/store signatures; episodic store excerpts; runs/access.py excerpts; interactions.py excerpts; `"dev"` grep; identifier-count greps; `wire_user_store`/`UserStore` absence in server/hive/workshop trees.

Marked **UNVERIFIED** in text (could not verify in this session, no guessing): full `OAuthIdentity` field list (`oauth_login.py`, only constructor kwargs seen); `Goal.owner` exact field line in `goals/model.py`; `session_turns` column list (migration `023` body); any downstream constraint on client-supplied `session_id`; server-side session-history reads outside `chat_completions.py`; durable storage backing hive sessions; `linear_ts.py` internals beyond absence of load/save symbols; `refit.py` bodies; population/reading of `HiveAccount.user_id`; `RegisterBody` validator bodies (structure verified at `routes/auth.py:241,253,262`).

Later reads (same session, after the first ledger pass): `middleware/auth.py:182,222,311-315,364`; `routes/auth.py:1227-1262` (registration policy) and `:338-345`; `api/projects.py` principal_id sites; `maistro/tasks/queue.py` dual-namespace sites; `runs/pg_store.py` actor sites; `sentinel/policy.py` id→user_id sites; `workspace_authority.py` structure; session-store call surface (`conversation_sessions.py:243,270,300`; `agents/base.py:531,610`).
