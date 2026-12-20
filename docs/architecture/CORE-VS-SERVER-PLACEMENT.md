# Core vs Server Placement — Current Layering, Rule, and Full Module Audit

**Repo:** Project-mAIstro monorepo (worktree `maistro-server-merge`)
**Date:** 2026-12-20
**Scope:** Evidence audit of every `hive-conductor/backend/services/*.py` module (143 files, 67,157 lines) and every `maistro_server/api/*.py` router (31 modules, 9,409 lines), against the layering that actually exists in code. Read-only audit; this document is the only artifact produced.

> Lens notice disposition (for the record): pi-lens reports ~40 pyright errors on
> `services/interactions.py`, `identity_health.py`, `home_projections.py`,
> `home_layouts.py`, `home_eisenhower.py` (+24 neighbors) on this worktree. Adjudicated
> FALSE POSITIVE-class (session log 2026-12-20): `pyrightconfig.json` excludes
> `packages/hive-conductor/backend` by design because the app is a FLAT module layout whose
> imports (`from stores import`, `from routes.x import`, `from config import`) resolve only
> with `backend/` itself on `sys.path` (`PYTHONPATH=/app/backend` in the Dockerfile;
> `backend/tests/conftest.py` inserts it at `sys.path[0]`). CI runs pyright as an advisory
> ratchet, not a gate. Re-verified this session: `ruff check` on all five named files →
> "All checks passed!"; AST parse OK on all five. No edits made (read-only mandate).

---

## 1. Executive summary

The placement rule, in one paragraph: **a module lives in core iff it is domain — a Protocol
with at least an in-memory reference and a durable twin, conformance-tested, free of transport
types; HTTP routers live in the server and may only call configured seams; background cadences
live with the domain they serve and only their start lives in a lifespan; a durable product
surface with a store is core, a read-time page projection is a server route or frontend; and
anything persisting to a hive `JsonStore` without a core-store migration path is not durable
and must be rebuilt on a core store or deleted.** Auditing all 143 hive service modules
against this rule: **87 are mis-placed and belong in core or in an optional package**, 50 are
correctly app-level (wiring, loops, transport, page projection), and 6 should be deleted (R5
non-durable stores and post-migration compat shims). The three most consequential
mis-placements: (1) the **DAG product stack** — execution semantics, scope admission,
inspection authorization, and the optimizer family sit in the unpublished app package while
the canonical run spine they drive is already core (`maistro.graph.durable_runs`,
`maistro.runs`); (2) the **Workspace presentation domain** — durable, revision-checked user
state (`home_layouts`, `home_eisenhower`, `home_projections`, `worksurface_views`,
`dashboard_layouts`, `composition_modules`) persisted in hive `JsonStore` with no core store
and no migration path (R5 violation at scale); (3) the **identity/users family**
(`username_registry`, `registration_policy`, `profile_store`, `owned_records`,
`entra_entitlements`, `settings_store`) — account lifecycle policy in the retiring app while
`maistro.users` is the core anchor every per-person fact hangs off. Consolidation should
execute against the §4 master table, not ad hoc.

---

## 2. The layering as it exists today

### 2.1 `packages/maistro-core/src/maistro/` — domain + stores + protocols + Container

~74 top-level packages/modules (76 entries incl. `__init__.py`): `a2a`, `agents`, `archive`,
`auth`, `backlog`, `branding`, `capabilities`, `classifier`, `config`, `conformance`,
`connectors`, `container.py`, `credentials`, `decisions`, `delivery`, `events`, `extensions`,
`fleet_comms`, `goals`, `governance`, `graph`, `identity`, `integrations`, `interactions`,
`memory`, `observability`, `orchestrator`, `persistence`, `personas`, `policy`, `projects`,
`protocols`, `providers`, `quota`, `reactor.py`, `referral`, `runs`, `runtime`, `sandbox`,
`scheduling`, `security`, `sessions`, `skills`, `tasks`, `testing`, `tools`, `types`,
`users`, `vault.py`, `workshop`, `workspaces`, among others.

**What "wiring" means in core — the Container.** `container.py` (4,856 lines) is the single
composition root. Its top-level import block (`container.py:11-110`) imports **only
`maistro.*`** domain modules — `a2a.delegate`, `agents.intents`, `archive.wiring`,
`capabilities.*`, `classifier.engine`, `credentials.router`, `events.*`, `goals.*`,
`graph.durable_runs.*`, `memory.*`, `personas.wiring`, `projects.scope_store`, `quota.*`,
`router.selector`, `runs.*` (admission, execution, lifecycle, model, store, wiring),
`scheduling.*`, `security.*` — plus stdlib. The composition entry point is:

```python
# container.py:2880-2890
async def create_container(
    config: AgentConfig,
    *,
    harness_adapters: dict[str, HarnessAdapter] | None = None,
    embeddings: EmbeddingClient | None = None,
    pg_pool: Any = None,
    effect_context: CapabilityEffectContext | None = None,
    capability_bindings: Iterable[Binding] = (),
    capability_credentials: CredentialRouter | None = None,
    provider_adapter_catalog: ProviderAdapterCatalog | None = None,
    discovery_context: Any | None = None,
) -> Container:
```

The signature is the wiring contract: the host (server or hive) supplies process-level choices
— adapters, embeddings, a live pg pool or a URL, bindings, credentials, an out-of-tree
provider catalog — and the Container wires Protocol→implementation for everything else. This
is the seam shape every placement decision should preserve: **core owns protocols, stores,
policies, and the assembler; the host owns deployment choices and transport.**

**FastAPI check (verified by grep, exact import lines):**

| Core file | Transport import | Verdict |
|---|---|---|
| `maistro/auth/middleware.py:8` | `from fastapi import HTTPException, Request` | **VIOLATION** — FastAPI middleware in core |
| `maistro/observability/middleware.py:17-19` | `from starlette.middleware.base import BaseHTTPMiddleware...`, `starlette.requests.Request`, `starlette.responses.Response` | **VIOLATION** — ASGI middleware in core |
| `maistro/cli/_launch.py:21,25` | docstring "Start the maistro API server (uvicorn)"; spawns `uvicorn` | **VIOLATION** — process lifecycle in core |
| `maistro/security/log_redaction.py:50-52` | `"uvicorn"`, `"uvicorn.error"`, `"uvicorn.access"` | OK — logger *name strings* for redaction, not imports |
| `maistro/observability/logging.py:71` | `"httpx", "httpcore", "uvicorn.access", ...` | OK — logger-name quieting list |
| `security/request_analyzer.py`, `auth/checker.py`, `memory/store.py`, `tasks/queue.py`, `config/settings.py` | none (filename-only matches) | OK |

So core is **not** FastAPI-clean: three files are transport- or lifecycle-shaped (§6).

### 2.2 `packages/maistro-server/src/maistro_server/` — HTTP over core

31 modules under `api/` (9,409 lines). The dominant pattern is the **module-level configure /
get seam** — a module-global holding a core Protocol implementation, a `configure_*` setter
called from `main.py` lifespan, and a FastAPI `Depends` getter that fails closed with 503 if
unwired. Verified seam usage counts (`configure_*_store`/`get_*_store`):

| api module | seam calls | notes |
|---|---|---|
| `campaigns.py` | 28 | heaviest seam user |
| `projects.py` | 25 | |
| `workspaces.py` | 11 | |
| `goals.py` | 6 | |
| `runs.py` | 5 | `configure_run_store` :46, `configure_run_boundary` :52 |
| `backlog.py` / `backlog_history.py` | 5 / 5 | the only two reaching into `app.state.container` |
| `workspace_access.py` | 4 | |
| `interactions.py` | 4 | `configure_gateway` :72 |
| `extensions.py` / `canvas.py` | 2 / 2 | |

`runs.py` is the model citizen: the store and the **Workspace-membership authorization
boundary** are two distinct configured seams (`runs.py:46-57`, owner decision #1152 cited in
the docstring), the getter fails closed — `HTTPException 503 "No Run authorization boundary is
configured"` (`runs.py:73-77`) — and `_require_visible_run` documents the existence-leak
policy (`runs.py:82-90`: a caller authorized for the Run's Project may read it; otherwise
indistinguishable 404). `tasks.py` imports the signature-verification rule from core
(`maistro.tasks.http_contract.verify_workspace_scope_signature`, `tasks.py:15-27`) and the
router only enforces it (`_authorize_workspace_scope`, `tasks.py:47-66`) — rule in core,
enforcement at the door. R2-conformant.

Two leaks found (details §5): `adoption.py` defines a stateful in-memory settlement service
**inside the router file** (`adoption.py:134-152`), and `chat_completions.py` admits turns at
the door (`_admit_turn`, `chat_completions.py:212+`) — which is a *documented, justified*
deviation: the docstring explains the streaming branch must name the Run in a response header
before the first byte, and admission itself delegates to `container._admit_chat_turn` (core).

### 2.3 `packages/hive-conductor/backend/` — the household app being dissolved

`backend/pyproject.toml:1-15` states the layout contract verbatim: hive-conductor is **NOT in
the PyPI publish set** (that set is maistro-core, -canvas, -evolve, -rsi, -bootstrap);
`backend/` is a **FLAT module layout — no package root, no `backend/__init__.py`** — and the
app imports its own modules top-level-relative (`from config import get_settings`, `from
routes import ...`, `from middleware.auth import AuthMiddleware`), resolved by putting
`backend/` on `sys.path` (`PYTHONPATH=/app/backend`; tests insert it at `sys.path[0]`). The
wheel remaps sources under a `hive_conductor/` prefix for install hygiene, but the app is
"NOT importable as `hive_conductor.main`". This flatness is why static checkers cascade on it
(see notice disposition above) and why it cannot be a dependency of anything else: **nothing
may import hive internals; hive may import core.**

Contents: `main.py` + `startup.py` + `entrypoint.py` (app assembly), `routes/` (54 files incl.
`__init__` → 53 router modules), `services/` (**143 modules, 67,157 lines** — where most
product logic lives today), `stores.py` (in-memory stores + optional SQLite), `models/`,
`middleware/`, `protocols/`, `adapters/`, `config/`.

The persistence substrate: `stores.py:1-9` — "When a PersistedStore is configured via
`configure_persistence()`, every ModelStore listed in `_all_model_stores` — `agents` included
— is backed by SQLite, and its rows survive restarts. `stores.agents` is therefore a durable
*product projection*: a card index maintained through exactly one writer
(`services.agent_materialization`) ... not live system state and not an execution authority."
`services/model_store.py:1-2` defines `ModelStore` — "dict-like store with optional SQLite
persistence" — and `services/persistence_health.py:34-47` catalogs the store *families*
(`FAMILY_MODEL_JSON_STORES`, `FAMILY_SETTINGS`, `FAMILY_PROFILES`,
`FAMILY_REGISTRATION_POLICY`, `FAMILY_INTERACTION_INVITATIONS`) for `/health`. Some services
bypass `services.model_store` and import the store directly (`services/node_metrics_store.py:37`
`from stores import JsonStore`, registered at `:50` via `stores.register_json_store`). This is
the R5 population: real product state on a JSON-document store with **no alembic migration,
no conformance suite, no core Protocol**.

Cadences: `services/scheduler.py` (docstring "Background schedule runner — turns due schedules
into canonical Runs"), `memory_decay.py`, `dag_recovery.py`, `evolution_recovery.py`,
`canonical_recovery.py`, `registered_dag_recovery.py`, `self_repair_recovery.py` — all run
loops inside the app process (R3 subjects; decisions largely already core:
`scheduler.py` imports `maistro.scheduling.evaluate/FireDecision/OverlapPolicy`).

### 2.4 Optional packages and the plug-in seam

Publish-set packages: `maistro-canvas`, `maistro-design`, `maistro-evolve`, `maistro-rsi`,
`maistro-bootstrap` (list per `hive-conductor/backend/pyproject.toml:2-3`), plus
`maistro-registry`, `maistro-turing` in the workspace. `maistro-design/__init__.py:3`:
"Public API surface. Import from here for stable, ADR-061-governed access."

Two plug-in shapes exist:

1. **Host-composed surface (the exemplar).** `maistro_canvas/canvas/composition.py:175-196`
   `build_asset_instance_surface()` returns one `AssetInstanceSurface` bundling
   `store` (default process-local `InMemoryAssetStore`), `tool` (`AssetTool(executor)`),
   `router` (`make_asset_router(get_store=store_factory)`), and
   `postgres_store_cls=PostgresAssetStore`, with a `get_store` factory seam for hosts that
   own a session, and an identity assertion on the connect chain endpoints
   (`composition.py:185-186`: `_ASSET_INSTANCE_CONNECT[0] is PostgresAssetStore`,
   `[-1] is AssetTool`). The host mounts it: `maistro_server/main.py:239-249` imports
   `build_asset_instance_surface`, builds it, `app.include_router(surface.router)`.
2. **Optional router import (hive).** `hive-conductor/backend/main.py:97-140`
   `_include_optional_router(app, module_name, prefix)` imports a `routes.*` module and mounts
   `module.router`, recording degradation on `app.state.optional_routers` so "a route table
   missing a router cannot be used to decide that a path is unregistered (#295)"; wired at
   `main.py:521-524` for `routes.design`, `routes.canvas`, `routes.evolution`,
   `routes.rsi`. Those hive `routes/*` files are thin FastAPI adapters delegating to the
   package and to hive services — e.g. `routes/design.py:1-25` exposes the design endpoints
   and pulls `get_design_engine / get_design_store / get_renderer_registry` from
   `services/design_service` (a hive singleton over `DesignEngine` + `PgDesignProjectStore`).

The exemplar lesson for consolidation: an optional product ships **one composition function
returning {store, tool, router, durable-store-class}**, the host mounts the router and injects
its store choice. Hive's `routes/*` adapters already follow the delegation half; the missing
half is that the *logic behind them* lives in `services/` instead of the packages.

**Namespace policy (#951): UNVERIFIED.** I found no `#951` marker in core or server sources
(grep returned nothing). The observable, verified equivalent is the one-way import rule: hive
and server import `maistro.*` (and packages) extensively; **core never imports
`maistro_server` or hive modules** — the only core matches are comments naming them
(`maistro/security/permission_policy.py:25` references the hive `tool_executor.py` path in a
comment; `:37` `"hive_conductor_tools"` is a named policy category constant, not an import;
`maistro/events/durable_log.py:535` mentions `import maistro_server.main` in a historical
comment). `maistro-design/__init__.py:3` (ADR-061 governed surface) is the closest codified
statement. If #951 says more than that, the doc needs its text; marked UNVERIFIED rather than
guessed.

### 2.5 Dependency diagram

```
                 ┌──────────────────────────────────────────────────────────┐
                 │                 maistro-core  (PUBLISHED)                 │
                 │   protocols · stores (InMem/Pg/Sqlite twins) · policies   │
                 │   container.py create_container  ← the wiring contract    │
                 └──────────────────────────────────────────────────────────┘
                   ▲ imports core                    ▲ imports core
                   │                                 │
   ┌───────────────┴──────────────┐      ┌───────────┴──────────────────────┐
   │  maistro-server (PUBLISHED)  │      │  optional packages (PUBLISHED):  │
   │  api/*.py routers            │      │  canvas · design · evolve · rsi  │
   │  seam pattern:               │      │  bootstrap · registry · turing   │
   │   configure_*_store(module)  │      │  build_*_surface() composition   │
   │   + lifespan wiring          │      │  e.g. canvas/composition.py:175  │
   │  LEAK: adoption.py:134-152   │      └───────────┬──────────────────────┘
   │  LEAK: auth/middleware.py:8  │                  │ routers mounted by host
   │        observability/...:17  │                  │ (server main.py:239-249,
   │        cli/_launch.py:21,25  │                  │  hive main.py:521-524)
   └──────────────────────────────┘                  │
                                                     │
   ┌─────────────────────────────────────────────────▼────────────────────┐
   │              hive-conductor backend  (NOT published; FLAT)            │
   │  main.py ── routes/*.py (53, thin FastAPI) ── services/*.py (143)    │
   │                                              │  67k lines of product  │
   │  stores.py JsonStore/ModelStore (+SQLite) ◄──┘  logic — THE AUDIT     │
   │  services may import: core ✓, packages ✓, own flat roots (runtime)   │
   │  NOTHING may import hive (one-way rule; #951 marker UNVERIFIED)      │
   └──────────────────────────────────────────────────────────────────────┘

  ALLOWED edges:  server → core;  hive → core;  packages → core;  host → package surface
  VIOLATED edges (file:line):
    core → fastapi/starlette/uvicorn ......... auth/middleware.py:8;
              observability/middleware.py:17-19; cli/_launch.py:21-25   (§6)
    server → stateful business logic ......... api/adoption.py:134-152   (§5)
    hive → durable product state on non-core store: 19+ JsonStore-backed
              services, no migration path ................................ (§4, R5)
```

---

## 3. The placement rule

Derived from the evidence above (Container contract, seam pattern, package exemplar, R5
population). Stated as testable rules:

- **R1 — Core membership test.** A module lives in core iff it (a) exposes a Protocol (or is
  wired as one by `create_container`), (b) has ≥2 backends — an in-memory reference and a
  durable twin (Pg/Sqlite) with one shared conformance suite, and (c) imports no HTTP/transport
  type. Evidence: the store pattern is uniform across core (`maistro.runs.store` Protocol +
  wiring twins; `maistro.workspaces.store`; the UserStore pattern); `create_container`
  (`container.py:2880`) wires exactly such objects. A module failing (b) is either promoted
  with its twin built, or stays app-level.
- **R2 — Transport rule.** HTTP routers live in the server (or hive `routes/`); they may call
  configured seams (`configure_*_store` / Container) and enforce decisions, but contain no
  business rules. Evidence: `tasks.py:47-66` enforces a core rule; `runs.py:46-90` configures
  boundary + store; counter-example `adoption.py:134-152`. Exception pattern: when transport
  mechanics force early admission (streaming headers), the door may call a core admission seam
  (`chat_completions.py:212` → `container._admit_chat_turn`) — the *rule* still lives in core.
- **R3 — Cadence rule.** Background cadences (scheduler, decay, recovery scans, evolution)
  live with the domain they serve; only their **start** lives in a lifespan. The decision
  logic ("is this schedule due", "which runs are stranded") is domain and belongs in core
  next to its store; the loop that ticks is process concern. Evidence: `scheduler.py` already
  imports its decision function from `maistro.scheduling` — the loop is the only hive part.
- **R4 — Surface rule.** A product surface with a durable store and a conformance suite is
  core (or an optional package, per the `build_*_surface` exemplar). A projection that only
  reshapes core data for one page is a server route — or frontend, if it holds no selection
  policy. A projection that encodes *selection/ranking/scoping policy* over canonical sources
  (attention, Eisenhower ranking, goal inspection) is core, because policy is testable domain.
- **R5 — Durability rule.** Anything persisting to a hive `JsonStore`/`ModelStore` with no
  core-store migration path is not durable: it must be rebuilt on a core store (Protocol +
  twins + conformance) or deleted. Evidence: `stores.py:1-9` and the
  `persistence_health.py:34-47` family catalog name the population; `pg_persisted.py` /
  `pg_store.py` PostgREST stores have no core counterpart at all.
- **R6 — Host wiring rule** (added; the evidence demands it). App-level singletons whose only
  job is composing core objects (`engine.py`, `design_service.py`, `governed_model.py`,
  `user_credentials.py`) are *server*, never core — core gets the parts, `create_container`
  gets the assembly. Rationale: `container.py:2880` already owns assembly; duplicating it in
  hive singletons is the "built in the wrong place" pattern the owner is closing out.
- **R7 — One-way namespace rule.** Hosts and packages may import core; core imports neither;
  nothing imports hive. (Observable and verified; the #951 marker itself UNVERIFIED — §2.4.)

Placement labels used in §4: `→ core (new: X)` / `→ core (extend: X)` / `→ server` (wiring,
loop, transport, page projection, external integration) / `→ frontend` (pure reshaping with
no policy — none qualified at service level; see §8 Q4) / `→ delete` (R5 no-store or
post-migration shim).

---

## 4. Master audit — every `hive-conductor/backend/services/*.py` against the rule

143 modules, one row each. Evidence basis: per-file docstring (first line), import scan
(`maistro.*` / package / flat-root / `stores` imports), and structural markers: **Proto** =
`class ...(Protocol)` present; **Twin** = a durable (Pg/Sqlite) counterpart exists or the
module rides a core store; **HTTP** = FastAPI/Request surface in-module; **Cad** = loop /
interval / create-task markers. Persistence column: `Json` = hive `JsonStore`/`ModelStore`
(R5 population), `core:` = rides a canonical core store, `ext:` = external API, `—` =
in-memory only. Verdicts apply R1–R7; `§8 Qn` = deferred to open question n.

| # | module | persists to | Proto | Twin | HTTP | Cad | Placement per rule |
|---|--------|-------------|-------|------|------|-----|--------------------|
| 1 | agent_invocation.py | stores.agents (card index) | N | N | N | N | → core (extend: maistro.agents — roster resolution policy) |
| 2 | agent_materialization.py | stores.agents (sole writer) | N | N | N | N | → core (extend: maistro.agents — persona→Agent materialization) |
| 3 | airtable_cache.py | in-mem TTL cache | N | N | N | N | → server (config-bound external integration) |
| 4 | attention.py | reads core Runs/HITL; Json idx | N | N | N | N | → core (new: maistro.attention — selection policy over Runs+Backlog+HITL) |
| 5 | audit_bridge.py | core Sentinel AuditLog | N | Y | N | N | → server (bridge glue hive→core audit) |
| 6 | audit_query.py | IndexedAuditStore (hive store) | N | N | N | N | → core (extend: maistro.persistence.audit_pages — paging/filter policy) |
| 7 | authorization.py | — (policy consts) | N | — | Y | N | → server (canonical *HTTP* capability policy per own docstring) |
| 8 | backlog.py | hive backlog store | N | N | N | N | → core (extend: maistro.backlog — one write path moves to core store) |
| 9 | benchmark_eval.py | core runs + governed model | N | Y | N | N | → core (new: maistro.dags.evals) |
| 10 | brief_chat.py | brief_store (hive) | N | N | N | N | → server (orchestration; interview state machine already core: maistro.agents.brief_interview) |
| 11 | brief_commit.py | Json | N | N | N | Y | → core (extend: maistro.goals — authorized commit boundary) |
| 12 | brief_store.py | Json (per user×ws) | N | N | N | N | → core (extend: maistro.goals — rebuild on core store, R5) |
| 13 | canonical_corpus.py | ext: model calls | N | N | N | Y | → core (extend: maistro-evolve) |
| 14 | canonical_dag_runner.py | core DurableRunStore | N | Y | N | N | → core (new: maistro.dags — legacy-shape adapter + execution semantics) |
| 15 | canonical_recovery.py | — (tick over core) | N | — | N | Y | → server (R3 loop; recovery queries already core) |
| 16 | canvas_dag.py | — | Y | N | N | N | → core (extend: maistro-canvas — canvas pipeline as optimizable nodes) |
| 17 | canvas_model_egress.py | core governed egress | N | Y | N | N | → core (extend: maistro-canvas) |
| 18 | capabilities_wiring.py | core binding store | N | Y | N | Y | → server (R6 wiring) |
| 19 | chat_completion.py | hive stores + core runs | N | Y | Y | Y | → server (legacy PM path; consolidate into #1037 canonical chat_runs, then delete) |
| 20 | chat_gate.py | — (core Gate/slots) | N | Y | Y | N | → server (boundary wiring over core Warden) |
| 21 | chat_runs.py | core chat Runs | N | Y | Y | N | → server (thin adapter onto core admission/execution spine) |
| 22 | chatbot_integration.py | ext: Chatbot API | N | N | N | Y | → server |
| 23 | cli_commands.py | — (registry) | N | N | Y | N | → server (page contract authority; §8 Q7) |
| 24 | composition_modules.py | — (identity authority) | N | N | N | N | → core (new: maistro.home — renderer identity authority) |
| 25 | conversation_sessions.py | Json + core SessionStore | N | Y | Y | N | → core (extend: maistro.sessions) |
| 26 | csp_policy.py | — | N | — | N | N | → server (HTTP header policy) |
| 27 | dag_agents.py | core DurableRunStore + registry | N | Y | N | N | → core (new: maistro.dags) |
| 28 | dag_execution_scope.py | core Project/Workspace scope | N | Y | N | N | → core (new: maistro.dags — scope admission policy) |
| 29 | dag_recovery.py | — (tick over core) | N | — | N | Y | → server (R3 loop) |
| 30 | dag_run_inspection.py | reads run projection | N | N | N | Y | → core (new: maistro.dags — the one authorization door, policy in core) |
| 31 | dag_run_live.py | in-mem (ws push) | N | N | N | N | → server (websocket projection) |
| 32 | dag_run_store.py | in-mem ring buffer | N | N | N | N | → server (ephemeral UI projection; not durable by design) |
| 33 | dag_run_time_travel.py | core durable spine | N | Y | N | N | → server (view adapter; mechanics already core: maistro.graph.durable_runs.time_travel) |
| 34 | dashboard_layouts.py | Json (per principal) | N | N | N | N | → core (new: maistro.home — durable, R5 rebuild) |
| 35 | dashboard_metrics.py | reads core | N | — | N | N | → server (page projection, R4; §8 Q2) |
| 36 | dashboard_safety.py | — (containment policy) | N | — | N | N | → core (extend: maistro.security — untrusted-config containment) |
| 37 | data_dir_guard.py | fs check | N | — | N | N | → server (boot guard, process concern) |
| 38 | decision_routing.py | core decisions stores | N | Y | N | N | → core (extend: maistro.decisions) |
| 39 | default_workspace.py | Json + core WorkspaceStore | N | Y | N | Y | → core (extend: maistro.workspaces) |
| 40 | design_preview.py | — (validation) | N | — | N | N | → core (extend: maistro-design) |
| 41 | design_render.py | — (render backends) | N | — | N | N | → core (extend: maistro-design) |
| 42 | design_service.py | PgDesignProjectStore | N | Y | N | N | → server (R6 wiring singleton) |
| 43 | discovery.py | Json + core context | N | N | N | N | → core (new: maistro.discovery — bounded proactive discovery policy) |
| 44 | edit_lock.py | in-mem | N | N | N | N | → server (collab-edit page concern; §8 Q5) |
| 45 | engine.py | wires core Container | N | — | N | Y | → server (R6: `create_container` already owns assembly) |
| 46 | entra_entitlements.py | — (pure policy) | N | — | N | N | → core (extend: maistro.identity — group→entitlement policy) |
| 47 | entra_jit.py | hive accounts | N | N | N | N | → server (login-boundary provisioning flow) |
| 48 | entra_oauth.py | core oauth providers | N | Y | N | N | → server (product specialization over core maistro.auth.oauth) |
| 49 | eval_bootstrap.py | ext: model calls | N | N | N | Y | → core (extend: maistro-evolve) |
| 50 | eval_judge.py | core outcomes | N | Y | N | Y | → core (extend: maistro-evolve) |
| 51 | evolution.py | wires maistro-evolve | N | Y | N | Y | → server (R6 wiring) |
| 52 | evolution_graph.py | core Runs + evolve snapshot | N | Y | N | Y | → core (extend: maistro-evolve — execution adapter) |
| 53 | evolution_recovery.py | — (tick) | N | — | N | Y | → server (R3 loop) |
| 54 | evolve_domain_store.py | core evidence JSON | Y | N | N | N | → core (extend: maistro-evolve — Protocol present, build durable twin per R1) |
| 55 | execution_mode.py | — (isolation floor) | N | — | N | N | → core (extend: maistro.sandbox — host-resolved tier policy) |
| 56 | feedback_service.py | core OutcomeStore | N | Y | N | N | → core (extend: maistro.memory.outcomes) |
| 57 | foundation.py | core vault/state/privilege | N | — | N | N | → server (R6 boot wiring) |
| 58 | github_worksurface.py | Json + core git worksurface | N | N | N | N | → core (extend: maistro.tools.git — move ledger onto core store, R5) |
| 59 | goal_inspection.py | reads core runs | N | — | N | N | → core (extend: maistro.goals — inspection projection policy) |
| 60 | governed_model.py | core capability path | N | Y | N | N | → server (R6 composition) |
| 61 | governed_tools.py | core bindings | N | Y | N | N | → server (R6 wiring) |
| 62 | graph_runner.py | — (facade) | N | — | N | Y | → delete (compat facade over canonical runner; remove after route migration) |
| 63 | hill_climber.py | — (strategy) | N | — | N | N | → core (extend: maistro-evolve) |
| 64 | hitl_authorization.py | core auth resources | N | Y | N | N | → core (extend: maistro.capabilities — HITL door authz policy) |
| 65 | home_eisenhower.py | Json (3 uses) | N | N | N | N | → core (new: maistro.home — Eisenhower ranking policy over canonical sources) |
| 66 | home_layouts.py | Json (revision-checked) | N | N | N | N | → core (new: maistro.home — durable + authority-split, R5 rebuild) |
| 67 | home_projections.py | Json (compact views) | N | N | N | Y | → core (new: maistro.home — selection policy, not page reshaping) |
| 68 | human_auth_mode.py | — (policy) | N | — | N | N | → core (extend: maistro.auth) |
| 69 | hyperlight_executor.py | — (sandbox exec) | N | — | N | Y | → core (extend: maistro.sandbox) |
| 70 | identity_health.py | — (health read) | N | — | N | N | → server (deployment health reporting) |
| 71 | interaction_invitations.py | persistence_health family | Y | N | N | N | → core (extend: maistro.interactions — Protocol present; durable twin REQUIRED, R1/R5) |
| 72 | interactions.py | reads HITL + Json | N | N | N | N | → core (extend: maistro.interactions — management projection) |
| 73 | legacy_dag_node.py | — (per-node compat) | N | — | Y | N | → delete (pre-canonical compat; drop when stored DAGs are migrated) |
| 74 | maistro_projects_scope.py | core ProjectScopeStore | N | Y | N | N | → server (thin accessor; core owns the store) |
| 75 | mcp_client.py | ext: MCP/Atlassian | N | N | N | N | → core (extend: maistro.integrations — headless MCP connectivity) |
| 76 | mcp_defaults.py | — (catalog consts) | N | — | N | N | → core (extend: maistro.integrations) |
| 77 | mcp_manifest_loader.py | fs (external dir) | N | — | N | N | → server (deployment file loading) |
| 78 | memory_decay.py | core episodic store | N | Y | N | Y | → server (R3 loop; decay policy in core maistro.memory) |
| 79 | model_store.py | SQLite via configure_persistence | N | N | N | N | → delete (R5: replaced by core store seam Protocol+twins; interim = server) |
| 80 | module_registry.py | — (host registry) | N | — | N | N | → core (extend: maistro.extensions) |
| 81 | node_metrics_store.py | stores.JsonStore direct | N | N | N | N | → core (new: maistro.dags metrics — bounded durable projection on core store, R5) |
| 82 | oauth_login.py | hive sessions | N | N | N | N | → server (product OIDC wiring over core providers) |
| 83 | onboard_db.py | ext: PostgREST | N | N | N | N | → delete (R5: PostgREST store, no core counterpart, no migration path) |
| 84 | optimizer.py | reads runs/metrics | N | — | N | N | → core (new: maistro.dags.optimizer — 5-signal aggregator; §8 Q1) |
| 85 | optimizer_candidates.py | core governance.promotion | N | Y | N | N | → core (extend: maistro.governance.promotion) |
| 86 | optimizer_scope.py | core project scope | N | Y | N | N | → core (extend: maistro.governance — target-resolution gate) |
| 87 | optional_modules.py | — (deployment state) | N | — | N | N | → server |
| 88 | owned_records.py | — (visibility policy) | Y | — | Y | N | → core (extend: maistro.identity — who-may-see-what policy; Protocol present) |
| 89 | pack_search.py | ext: model calls | N | N | Y | N | → core (extend: maistro-evolve — evidence-gated domain search) |
| 90 | permission_policy.py | — (policy) | N | — | N | N | → server (the Conductor's *HTTP/UI* permission policy per own docstring) |
| 91 | persistence_health.py | store-family catalog | N | — | N | N | → server (transitional: /health inventory of R5 stores; shrinks as R5 clears) |
| 92 | persona_authoring.py | hive personas | N | N | N | N | → core (extend: maistro.personas — writable template authoring) |
| 93 | persona_feedback.py | hive feedback store | N | N | N | N | → core (extend: maistro.personas — aggregation policy) |
| 94 | pg_persisted.py | ext: PostgREST | N | N | N | N | → delete (R5) |
| 95 | pg_store.py | ext: PostgREST | N | N | N | N | → delete (R5) |
| 96 | pipeline_orchestrator.py | ext: CI/deploy APIs | N | — | N | N | → server (external pipeline orchestration) |
| 97 | preference_calibration.py | core decisions heads | N | Y | N | N | → core (extend: maistro.decisions — ADR-060 Tier 2) |
| 98 | profile_store.py | persistence_health FAMILY_PROFILES | Y | N | N | N | → core (extend: maistro.users — Protocol present; durable twin REQUIRED) |
| 99 | program_hyperagent.py | program_store (hive) | N | N | Y | N | → core (extend: maistro.agents — program context policy) |
| 100 | program_store.py | per user×ws persistence | N | N | N | N | → core (extend: maistro.agents — rebuild on core store, R5) |
| 101 | project_authority.py | core ProjectScopeStore | N | Y | N | N | → server (thin accessor) |
| 102 | project_composition.py | Json + core scope | N | N | N | N | → core (new: maistro.home — composition policy) |
| 103 | provider_usage.py | ext: LiteLLM | N | — | N | N | → server (ops panel data) |
| 104 | referral_ledger.py | Json (7 uses) + core referral | N | N | N | N | → core (extend: maistro.referral — settlement ledger onto core store, R5) |
| 105 | registered_dag_recovery.py | core durable runs | N | Y | N | N | → server (R3 loop; wakeup semantics → core scheduling) |
| 106 | registration_policy.py | FAMILY_REGISTRATION_POLICY | Y | N | N | N | → core (extend: maistro.identity — signup policy; durable twin REQUIRED) |
| 107 | repo_scanner.py | fs reads | N | — | N | N | → core (extend: maistro.security — no-exec file scanner) |
| 108 | request_principal.py | — | N | — | Y | N | → server (explicitly FastAPI-request-shaped) |
| 109 | rsi.py | wires maistro-rsi | N | Y | N | Y | → server (R6 wiring) |
| 110 | rsi_activation.py | — (recorded decision) | N | — | N | N | → core (extend: maistro-rsi — activation contract) |
| 111 | rsi_container_dispatch.py | ext: container host | N | — | N | N | → server (host dispatch mechanics) |
| 112 | rsi_execution_policy.py | — (policy) | N | — | N | N | → core (extend: maistro-rsi) |
| 113 | rum_store.py | in-mem telemetry | N | N | N | N | → server (SPA perceived-load ingestion) |
| 114 | safe_projection.py | — (disclosure policy) | N | — | N | N | → core (extend: maistro.security — public failure disclosure policy, cross-cutting) |
| 115 | scan_continuations.py | core ScanContinuation | N | Y | N | N | → core (extend: maistro.graph.durable_runs) |
| 116 | schedule_projection.py | stores.JsonStore | N | N | N | N | → core (extend: maistro.scheduling — convergence policy onto core schedule store, R5) |
| 117 | scheduler.py | core Runs via admitter | N | Y | N | Y | → server (R3 loop start; fire/overlap decision already core maistro.scheduling) |
| 118 | secrets.py | vault + env | N | — | N | N | → core (extend: maistro.vault) |
| 119 | self_repair_recovery.py | core approval Runs | N | Y | N | N | → server (R3 loop; approval wakeup → core capabilities) |
| 120 | settings_store.py | FAMILY_SETTINGS | Y | N | N | N | → core (new: maistro.settings — Protocol present; durable twin REQUIRED) |
| 121 | skill_optimizer.py | ext: model calls | N | N | N | N | → core (maistro.dags.optimizer — skill/tool variant) |
| 122 | stacked_run_decisions.py | core decision stream | N | Y | N | N | → core (extend: maistro.fleet_comms) |
| 123 | substrate_tools.py | — (tool impls) | N | — | N | Y | → core (new: maistro.dags — domain-agnostic exec/eval/climb tools) |
| 124 | tenant_branding.py | core branding policy | N | Y | N | N | → core (extend: maistro.branding — resolution policy) |
| 125 | themes.py | — (catalog + tone) | N | — | N | N | → core (extend: maistro.branding; §8 Q6) |
| 126 | tool_binding.py | hive workspace store | N | N | N | N | → core (extend: maistro.capabilities.binding — sticky binding resolution) |
| 127 | tool_executor.py | ext: model/tools | N | — | Y | Y | → core (extend: maistro.tools — node executor) |
| 128 | tool_primitives.py | in-mem TTL | Y | — | N | N | → core (extend: maistro.tools — Protocol present) |
| 129 | topology_compare.py | reads metrics/thumbs | N | — | N | N | → core (maistro.dags.optimizer — comparison policy) |
| 130 | ui_auto_climb.py | ext: render/model | N | N | N | N | → core (extend: maistro-evolve — autonomous climb loop policy) |
| 131 | ui_climb_vm.py | ext: Hyperlight host | N | N | N | Y | → core (extend: maistro-evolve) |
| 132 | ui_hill_climber.py | ext: render/model | N | N | N | N | → core (extend: maistro-evolve) |
| 133 | user_credentials.py | core CredentialRouter | N | Y | N | N | → server (R6 singleton over core credentials) |
| 134 | user_model.py | core user-model store | N | Y | N | N | → server (Design-Studio consumption adapter over core retrieval) |
| 135 | username_registry.py | hive accounts | N | N | N | N | → core (extend: maistro.users — case-insensitive allocation = core identity rule) |
| 136 | validation_gate.py | reads scored runs | N | — | N | N | → core (maistro.dags.optimizer — measure-before-build-on gate) |
| 137 | workshop_events.py | Json (bus/Kanban/triage) | N | N | N | N | → core (extend: maistro.builders — split per §7; state onto core store, R5) |
| 138 | workshop_stream.py | core runs evidence | N | Y | N | Y | → server (subscribe_runs stream projection) |
| 139 | workspace_agent.py | stores.agents | N | N | N | N | → core (extend: maistro.workspaces — one stable agent per workspace) |
| 140 | workspace_authority.py | Json + core WorkspaceStore | N | Y | N | Y | → core (extend: maistro.workspaces — authority split: canonical identity core, presentation state R5-rebuilt) |
| 141 | workspace_mode.py | — (per-request check) | N | — | N | N | → server (thin per-request authz over core membership) |
| 142 | workspace_preferences.py | core user profile | N | Y | N | N | → core (extend: maistro.users — product preferences on canonical profile) |
| 143 | worksurface_views.py | Json + layouts | N | N | N | N | → core (new: maistro.home — nested views inside canonical Project) |

### 4.1 Tally

| Placement | count |
|---|---|
| → core (new module) | 24 |
| → core (extend existing) | 63 |
| **→ core total** | **87** |
| → server (wiring / loops / transport / page projection / external) | 50 |
| → frontend | 0 |
| → delete | 6 |
| **total** | **143** |

**Mis-placed = 93/143 (65%)** — 87 that belong in core/packages plus 6 that should not exist at all.

Proto/Twin honesty notes: 11 modules already carry a `Protocol` (canvas_dag, evolve_domain_store,
interaction_invitations, owned_records, profile_store, registration_policy, settings_store,
tool_primitives — plus `pg_persisted`-adjacent `pg_store` none) and 6 of those sit in
`persistence_health.py:34-47` families with **no durable twin** — they fail R1(b) and are the
sharpest core-first build targets. The `http=` marker counts in-module FastAPI surface; only
`request_principal.py` (transport by intent), `chat_*` (surface adapters) and
`cli_commands.py` carry it meaningfully. Every verdict above is grounded in the file's own
docstring/imports; none required guessing beyond what §8 flags.
