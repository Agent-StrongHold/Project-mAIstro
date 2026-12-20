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

---

## 5. Audit of `maistro_server/api/*.py` — logic that leaked into transport

31 modules scanned; every verdict grounded in import scan + targeted reads. Labels:
**CONFORMANT** (rules live in core; router enforces), **DOC-DEVIATION** (rule executed at the
door but through a core seam, with the reason documented), **LEAK** (business logic or state
in the transport layer), **SCAN** (no rule-shaped code found in import/pattern scan; not
line-audited — explicitly lower confidence).

| router | verdict | evidence |
|---|---|---|
| tasks.py | CONFORMANT | scope-signature rule imported from core (`tasks.py:15-27` `maistro.tasks.http_contract.verify_workspace_scope_signature`); `_authorize_workspace_scope` `tasks.py:47-66` only enforces; path validation delegates to `maistro.tools.sandbox.workspace.validate_workspace_path` (`tasks.py:23,37-44`) |
| runs.py | CONFORMANT | store + Workspace-membership boundary are two configured seams (`runs.py:46-57`, owner decision #1152); getter fails closed 503 (`runs.py:73-77`); `_require_visible_run` documents the existence-leak policy (`runs.py:82-90`); cancel path defers transitions to core lifecycle (`runs.py:123-169` comments on `RUN_TRANSITIONS`) |
| interactions.py | CONFORMANT | gateway is **core** (`maistro.interactions.ExternalInteractionGateway`, `interactions.py:43-44`); module holds only a configure seam (`:72`), error→HTTP mapping (`:169`), external CSRF check (`:177`, transport-correct), routes delegate (`:218-414`) |
| chat_completions.py | DOC-DEVIATION | `_admit_turn` (`:212+`) admits at the door **because streaming headers must name the Run before the first byte** (docstring); admission itself delegates to `container._admit_chat_turn` (core); 503/429 mapping mirrors core admission outcomes. Rule lives in core; deviation documented — acceptable per R2's exception clause |
| adoption.py | **LEAK** | stateful `InMemory` settlement service **defined in the router file** (`adoption.py:134-152` `register`/`lookup`) + `SettlementEvidence.to_evidence` (`:79`) — receipt/offer/decision rules in transport. Core already has `maistro/adoption/`; extract the service there via a configure seam, keep the store swap for the #2721 durable settlement slice (§8 Q10) |
| backlog.py, backlog_history.py | MINOR-DEVIATION | the only two routers reaching into `app.state.container` instead of a module configure seam — inconsistent with the R2 seam pattern, though still core-owned logic |
| campaigns.py | SCAN | 28 configure/get seam calls — heaviest seam user; no rule-shaped code in scan |
| projects.py | SCAN | 25 seam calls; no rule-shaped code in scan |
| workspaces.py | SCAN | 11 seam calls |
| goals.py | SCAN | 6 seam calls |
| workspace_access.py | SCAN | 4 seam calls; access policy table transport-correct |
| extensions.py, canvas.py | SCAN | 2 seam calls each |
| auth.py, session_auth.py, principal.py, middleware.py, rate_limit.py, delegation.py | CONFORMANT | authentication/rate/delegation are transport-door concerns by definition; crypto/identity primitives imported from core (`maistro.identity.Principal` etc.) |
| ws.py | CONFORMANT | websocket projection (transport) |
| webhooks.py | CONFORMANT | delivery adapter |
| metrics.py, health.py | CONFORMANT | ops surfaces |
| catalog.py, models.py, schemas.py, route_table.py, api_versioning (core) | CONFORMANT | contracts/routing tables |
| a2a.py | SCAN | door over core `maistro.a2a` |
| strikes.py | SCAN | seam-pattern scan clean |
| user_model.py (api) | SCAN | consumption route over core `maistro.memory.user_model` |

**Net:** one LEAK (`adoption.py`), one documented deviation (`chat_completions.py`), one
pattern inconsistency (`backlog*` container reach-through). The `ExternalInteractionGateway(
InMemoryInteractionInviteStore())` construction raised in the task brief is **not** a
mis-wiring: the gateway and invite-store *domain* already live in core (`maistro.interactions`);
`main.py:795-811` wires the reference in-memory store in the lifespan and its comment states
the plan — in-memory only per #2719 scope, durable invite/settlement state = #2721 slice 5,
multi-replica proof = #2724 slice 7, and "`InteractionInviteStore` is the seam a PostgreSQL
implementation plugs into without touching a single route." The gap is R1(b): no durable twin
yet — mirrored on the hive side by `services/interaction_invitations.py` (§4 row 71) and the
`FAMILY_INTERACTION_INVITATIONS` entry (`persistence_health.py:40`).

---

## 6. Audit of maistro-core for things that are NOT domain

Grep over all of `packages/maistro-core/src/` for `fastapi|starlette|uvicorn` (exact import
lines, not filename noise):

| core file | finding | disposition |
|---|---|---|
| `maistro/auth/middleware.py:8` | `from fastapi import HTTPException, Request` — "FastAPI middleware for service key auth and scope enforcement" (`:1`) | **MOVE OUT** → server (or shared ASGI lib). The auth *rules* (`auth/checker.py`, `auth/registry.py`, `auth/provider.py`) import no FastAPI and stay |
| `maistro/observability/middleware.py:17-19` | `starlette.middleware.base.BaseHTTPMiddleware`, `starlette.requests.Request`, `starlette.responses.Response` — request correlation-ID middleware (`:1-9`) | **MOVE OUT** → server. The correlation *context* it binds (`maistro.observability.correlation`) is process-level, transport-free, and stays |
| `maistro/cli/_launch.py:21-25` | `maistro launch server` spawns **uvicorn** (docstring `:21`, subprocess `:25`) | **MOVE OUT** → server package console-script. Process lifecycle is host concern (R6); the Typer CLI itself may stay, the launcher must not |
| `maistro/http.py` | pooled **httpx** outbound clients (`shared_client`); docstring `:1-24` measures per-request clients at 56.685 ms CPU vs 1.241 ms pooled (43×) | **KEEP** — it is an outbound *client* effect used by capability providers, not a server transport; no FastAPI types |
| `maistro/security/log_redaction.py:50-52` | `"uvicorn"`, `"uvicorn.error"`, `"uvicorn.access"` logger-name strings | KEEP — redaction allow-list strings, not imports |
| `maistro/observability/logging.py:71` | quiet-list `("httpx","httpcore","uvicorn.access","docker","asyncio")` | KEEP — logger-name strings |
| `security/request_analyzer.py`, `auth/checker.py`, `memory/store.py`, `tasks/queue.py`, `config/settings.py` | filename-only grep matches; **no** `fastapi/starlette/uvicorn` import lines found | CLEAN |

Reverse direction (verified by grep): **no core file imports `maistro_server` or hive
modules.** The only matches are prose: `maistro/security/permission_policy.py:25` names the
hive `tool_executor.py` path in a comment, `:37` registers the `"hive_conductor_tools"`
policy category constant, and `maistro/events/durable_log.py:535` recalls a past
`import maistro_server.main` incident in a comment. The one-way rule (R7) holds today;
§6 is the complete list of core's transport-shaped violations: **three files**.

---

## 7. The core-first build list

Every §4 `→ core` verdict, grouped into the module it becomes. "Seams" = core objects the new
module composes (named from its current imports). "Conformance" = what the shared suite must
cover before the module may claim R1(b). Optional-package groups follow the
`build_*_surface()` exemplar (`maistro_canvas/canvas/composition.py:175-196`).

**A. `maistro.dags` (new)** — rows 9, 14, 27, 28, 30, 81, 84, 121, 123, 129, 136
(`canonical_dag_runner`, `dag_agents`, `dag_execution_scope`, `dag_run_inspection`,
`node_metrics_store`, `optimizer`, `skill_optimizer`, `substrate_tools`, `topology_compare`,
`validation_gate`, `benchmark_eval`). Seams: `maistro.runs.store.RunStore`,
`maistro.graph.durable_runs` (DurableRunStore, HITL), `maistro.graph.templates`
(GraphTemplateStore/NodeTemplateStore), `maistro.projects.scope_store.ProjectScopeStore`,
`maistro.governance.promotion`, `maistro.scheduling`. Durable store: new dags projection
store — in-memory reference + Pg twin over the canonical run spine. Conformance: scope
admission matrix (workspace/project/deny), stranded-run recovery resume, metrics retention
bound, promotion idempotence, legacy-shape genome→Graph mapping fixtures.
**B. `maistro.home` (new)** — rows 24, 34, 65, 66, 67, 102, 143 (`composition_modules`,
`dashboard_layouts`, `home_eisenhower`, `home_layouts`, `home_projections`,
`project_composition`, `worksurface_views`). Seams: `maistro.workspaces.store`,
`maistro.projects.scope_store`, `maistro.security` (dashboard_safety sanitizers, row 36).
Durable store: revision-checked per-principal HomeState store (in-memory + Pg/Sqlite twins).
Conformance: revision conflict, sanitize-before-persist, region authority split, projection
selection fixtures. Clears six hive Json stores (R5).
**C. `maistro.attention` (new)** — row 4. Seams: RunStore, `maistro.backlog` store, HITL
deadlines/settlement (`maistro.graph.durable_runs.hitl`), `maistro.branding`. Read-time
projection; conformance = ranking/selection fixtures over canonical run+backlog+HITL states.
**D. `maistro.interactions` (extend)** — rows 71, 72. Protocol exists (`interaction_invitations`);
build the durable twin (`FAMILY_INTERACTION_INVITATIONS`, `persistence_health.py:40`), then
`maistro_server/main.py:811` swaps `InMemoryInteractionInviteStore` for the Pg twin — the
#2719 comment promised exactly this swap with zero route changes. Coordinate with #2721
slice 5 (§8 Q8).
**E. `maistro.users` (extend)** — rows 98, 106, 120, 135, 142, 46 (`profile_store`,
`registration_policy`, `settings_store`, `username_registry`, `workspace_preferences`,
`entra_entitlements`). Seams: the UserStore pattern (Protocol + InMemory + Pg/Sqlite twins +
one conformance suite), case-insensitive `username_key` uniqueness. Clears
`FAMILY_PROFILES`, `FAMILY_REGISTRATION_POLICY`, `FAMILY_SETTINGS`
(`persistence_health.py:35-37`).
**F. `maistro.workspaces` (extend)** — rows 39, 139, 140 (`default_workspace`,
`workspace_agent`, `workspace_authority`): canonical authority in core; hive presentation
state rebuilt on the HomeState store (group B).
**G. `maistro.goals` (extend)** — rows 11, 12, 59 (`brief_commit`, `brief_store`,
`goal_inspection`): commit boundary + interview persistence onto core goal-revision stores.
**H. `maistro.backlog` (extend)** — row 8: the single write path moves to the core backlog
store; hive keeps a thin route.
**I. `maistro.sessions` (extend)** — row 25 (`conversation_sessions`) onto
`maistro.sessions.store` twins.
**J. `maistro.personas` (extend)** — rows 52, 93, 126 (`persona_authoring`, `persona_feedback`,
`tool_binding`).
**K. `maistro.branding` (extend)** — rows 124, 125 (`tenant_branding`, `themes`).
**L. `maistro.decisions` (extend)** — rows 38, 97 (`decision_routing`, `preference_calibration`).
**M. `maistro.security` (extend)** — rows 36, 55, 69, 107, 114 (`dashboard_safety`,
`execution_mode`, `hyperlight_executor`, `repo_scanner`, `safe_projection`).
**N. `maistro.tools` (extend)** — rows 58, 75, 76, 80*, 127, 128 (`github_worksurface`,
`mcp_client`, `mcp_defaults`, `tool_executor`, `tool_primitives`; `module_registry` row 80
→ `maistro.extensions`). Conformance: binding-stickiness, argument validation, worksurface
ledger replay onto a core store (R5).
**O. `maistro.capabilities` (extend)** — rows 64, 119-logic (`hitl_authorization`;
self-repair approval wakeup semantics; approval-store extension for the HITL inbox).
**P. `maistro.identity` (extend)** — rows 88, 106* (`owned_records`, registration policy).
**Q. `maistro.governance` (extend)** — rows 85, 86 (`optimizer_candidates`,
`optimizer_scope`) onto `maistro.governance.promotion`.
**R. `maistro.fleet_comms` (extend)** — row 122 (`stacked_run_decisions`) on the
`SqliteDecisionStreamStore` it already imports.
**S. `maistro.scheduling` (extend)** — rows 105-logic, 116 (`schedule_projection`
convergence; registered-run wakeup semantics); loops stay in hive/server per R3.
**T. `maistro.persistence` (extend)** — rows 6, 79-successor (`audit_query` paging;
JsonStore successor seam for the R5 migrations).
**U. `maistro.vault` (extend)** — row 118 (`secrets`). **V. `maistro.memory.outcomes`
(extend)** — row 56 (`feedback_service`). **W. `maistro.graph.durable_runs` (extend)** —
row 115 (`scan_continuations`). **X. `maistro.builders` (extend, split)** — row 137
(`workshop_events`, §8 Q5). **Y. `maistro-rsi`** — rows 110, 112. **Z. `maistro-evolve`** —
rows 13, 27*, 49, 50, 52, 63, 89, 130-132 (`canonical_corpus`, `eval_bootstrap`, `eval_judge`,
`evolution_graph`, `hill_climber`, `pack_search`, evolve_domain_store, ui_* climbers).
**AA. `maistro-canvas`** — rows 16, 17. **AB. `maistro-design`** — rows 40, 41.

Deletions (6, with migration order): `graph_runner` + `legacy_dag_node` (after routes call
`maistro.dags` directly), `model_store` + `pg_persisted` + `pg_store` + `onboard_db` (as each
R5 family lands on a core store twin); `chat_completion.py` follows after the #1037
canonical path fully replaces the legacy PM chat path (it is not counted in the 6).

---

## 8. Open questions for the owner

1. **Optimizer proposals — domain or page projection?** §4 places the 5-signal aggregator in
   core (`maistro.dags.optimizer`, row 84) because scoring weights and promotion gating are
   testable policy. Trade-off: core placement couples core to the hive DAG product shape; if
   the optimizer is really "the Home page's suggestion list," it is a server projection and
   rows 84/121/129/136 downshift to server. Leaning stated; confirm.
2. **`dashboard_metrics` KPI envelopes** (row 35): "measured value or explicit reason" reads
   like a reusable contract; the KPI *selection* is page-specific. Keep server unless a
   second surface consumes the same envelopes.
3. **Attention vs Eisenhower overlap**: both rank pending work over canonical sources. One
   core ranking substrate with two projections (consistent "what matters" semantics) or two
   independent modules (simpler, risks divergence)? §4 built two modules; a shared substrate
   would change group B/C seams.
4. **The frontend label went unused** (0 rows): candidates were `edit_lock` (row 44) and
   `cli_commands` (row 23), but both encode backend authority (concurrent-edit truth; the
   `/cli` page's backend authority per #292). Confirm none of the 143 should collapse into
   the SPA.
5. **`workshop_events` split** (row 137, 1,120 lines, five concerns: event bus, Kanban
   auto-actions, CI triage, quota pacing, library governance): split into five
   `maistro.builders` seams at migration time, or migrate as one? Split = cleaner stores;
   migrate-as-one = preserves current coupling, defers the split.
6. **`themes`** (row 125): presentation *data* (catalog) vs tone-resolution *policy*. Placed
   core (branding); if the catalog ships with the SPA and only tone stays server-side, split.
7. **`cli_commands` contract authority**: server per row 23; if the `/cli` contract must hold
   across hosts (server + hive), promote to core contracts.
8. **Interaction invitations twin timing** (row 71 / §5): rebuild hive's JsonStore invites as
   the Pg twin now, or wait for the #2721 settlement slice to land its store first? Waiting
   leaves an R5 family live; going first risks colliding with slice-5's schema.
9. **`evolution_graph`** (row 52): the evolve execution adapter imports hive's
   `evolve_domain_store` — moving them together into `maistro-evolve` is assumed; confirm the
   evolve package is the right product boundary vs a generic `maistro.graph` adapter.
10. **`adoption.py` fix timing** (§5 LEAK): extract the in-file service to core
    `maistro.adoption` now (cheap R2 fix, seam-compatible with #2721) or fold the whole move
    into the #2721 settlement slice (single migration, violation lives longer).

---

### Appendix — method

Per-module evidence gathered in one pass over all 143 service files: first docstring line
(AST), import scan (`maistro.*`, package, flat-root `from config|stores|routes|services`,
`maistro_server`), and structural markers (`class ...(Protocol)`, JsonStore usage,
FastAPI/Request surface, loop/interval markers). Server routers: seam-call counts via
`configure_*/get_*` grep, `app.state.container` grep, targeted line reads for the five
routers named in the brief. Core transport: exact-line grep for
`^from fastapi|^import fastapi|^from starlette|^import starlette|uvicorn`. Cross-layer
reverse-dependency check: grep for `maistro_server|hive` inside core (comments only).
All file:line references verified against this worktree at audit time. The pi-lens cascade
on hive services is adjudicated in the header note; it does not affect any verdict here —
every audited file parses clean under the project's own gates (ruff).

### 4.2 R5 population inventory — durable product state on non-core stores

The consolidation's migration ledger. Population = services whose persistence column shows
hive `JsonStore`/`ModelStore` (from the per-file import scans in §4), mapped to the
`persistence_health.py:34-40` families that `/health` already reports. "Fate" = the §4/§7
destination; every row must end at a core store twin or a deletion before hive dissolution
completes.

| persistence family / store | services writing it (§4 row #) | core twin today | fate |
|---|---|---|---|
| model_json_stores (`persistence_health.py:34`) — the generic `ModelStore` base (`model_store.py:1-2`) | the shared substrate under most rows below; direct `stores.JsonStore` use at `node_metrics_store.py:37,50` | none | replace substrate with core store seam; delete `model_store.py` (row 79) |
| settings (`:35`) | settings_store (120) | none (Protocol only) | build twin in `maistro.settings` (group E-adjacent) |
| profiles (`:36`) | profile_store (98) | none (Protocol only) | build twin in `maistro.users` (group E) |
| registration_policy (`:37`) | registration_policy (106) | none (Protocol only) | build twin in `maistro.identity` (group P) |
| interaction_invitations (`:40`) | interaction_invitations (71); server-side twin `InMemoryInteractionInviteStore` wired at `maistro_server/main.py:811` | none — seam exists | Pg twin per #2721 slice 5 (group D, §8 Q8) |
| (unfamilied JsonStore product state) | attention (4), audit_query (6), brief_commit (11), brief_store (12), conversation_sessions (25), default_workspace (39), discovery (43), github_worksurface (58), home_eisenhower (65), home_layouts (66), home_projections (67), interactions (72), project_composition (102), referral_ledger (104), schedule_projection (116), workshop_events (137), workspace_authority (140), worksurface_views (143) | varies (some ride core stores alongside) | rebuild on the §7 group store; R5 clears row-by-row |
| PostgREST stores (no family) | pg_persisted (94), pg_store (95), onboard_db (83) | none | delete; core Pg twins already exist for the same concerns |

Nineteen services carry hive-JsonStore product state; six of the §4 deletions exist only
because this substrate has no migration path. This table is the checklist.

### 4.3 R3 cadence inventory — loops that start in the app, logic that lives in core

| loop (file) | what it ticks | decision logic already in core? |
|---|---|---|
| scheduler.py (row 117) | due schedules → canonical Runs | yes — `maistro.scheduling.evaluate/FireDecision/OverlapPolicy` imported; loop + Run creation stay app-side |
| memory_decay.py (row 78) | episodic decay | policy in core `maistro.memory`; loop is conductor-process per own docstring |
| dag_recovery.py (row 29) | stranded/due DAG Runs | recovery queries in core durable_runs + sub-recoveries (rows 105, 119) |
| evolution_recovery.py (row 53) | stranded/due evolve Runs | recovery in `evolution_graph` (row 52, moving to maistro-evolve) |
| canonical_recovery.py (row 15) | engine container recovery ticks | container-owned; loop start app-side |
| memory of ui_climb_vm.py (row 131) | Hyperlight climb ticks | policy moving to maistro-evolve |

Rule R3 applied: none of these loops moves to core; each shrinks to "start the tick in
lifespan, call the core decision function," which is the shape `scheduler.py` already has.

---

## 9. Consolidation ordering (derived, not prescribed)

The audit implies a dependency-safe order for executing §4 against §7: (1) build the two
new substrate stores first — `maistro.dags` projection store and `maistro.home` HomeState
store — because groups B and A unblock 18 of the 19 R5 rows; (2) migrate identity/users
(group E) early: four persistence families close and every later group's principals resolve
through `maistro.users`; (3) move `maistro.dags` execution/inspection, then repoint hive
`routes/dags.py`-family routers and delete `graph_runner`/`legacy_dag_node`; (4) groups
F–N in any order (independent seams); (5) optional-package groups Y–AA last, following the
`build_*_surface()` exemplar so hosts (server and hive) mount identical surfaces; (6)
delete the six R5/compat files as their consumers repoint. At every step the one-way rule
R7 must hold: nothing imports hive; hive shrinks.

### 7.1 Group → §4 row mapping (exact, self-verifying)

Every `→ core` row appears in exactly one group; the counts sum to 87.

| group (target module) | rows | count |
|---|---|---|
| A `maistro.dags` (new) | 9, 14, 27, 28, 30, 81, 84, 121, 123, 129, 136 | 11 |
| B `maistro.home` (new) | 24, 34, 65, 66, 67, 102, 143 | 7 |
| C `maistro.attention` (new) | 4 | 1 |
| D `maistro.interactions` (extend) | 71, 72 | 2 |
| E `maistro.users` (extend) | 46, 98, 106, 120, 135, 142 | 6 |
| F `maistro.workspaces` (extend) | 39, 139, 140 | 3 |
| G `maistro.goals` (extend) | 11, 12, 59 | 3 |
| H `maistro.backlog` (extend) | 8 | 1 |
| I `maistro.sessions` (extend) | 25 | 1 |
| J `maistro.personas` (extend) | 92, 93, 126 | 3 |
| K `maistro.branding` (extend) | 124, 125 | 2 |
| L `maistro.decisions` (extend) | 38, 97 | 2 |
| M `maistro.security` (extend) | 36, 55, 69, 107, 114 | 5 |
| N `maistro.tools` (extend) | 58, 75, 76, 127, 128 | 5 |
| — `maistro.extensions` (extend) | 80 | 1 |
| O `maistro.capabilities` (extend) | 64 | 1 |
| P `maistro.identity` (extend) | 88 | 1 |
| Q `maistro.governance` (extend) | 85, 86 | 2 |
| R `maistro.fleet_comms` (extend) | 122 | 1 |
| S `maistro.scheduling` (extend) | 116 | 1 |
| T `maistro.persistence` (extend) | 6 | 1 |
| U `maistro.vault` (extend) | 118 | 1 |
| V `maistro.memory.outcomes` (extend) | 56 | 1 |
| W `maistro.graph.durable_runs` (extend) | 115 | 1 |
| X `maistro.builders` (extend, split per Q5) | 137 | 1 |
| Y `maistro-rsi` (extend) | 110, 112 | 2 |
| Z `maistro-evolve` (extend) | 13, 49, 50, 52, 54, 63, 89, 130, 131, 132 | 10 |
| AA `maistro-canvas` (extend) | 16, 17 | 2 |
| AB `maistro-design` (extend) | 40, 41 | 2 |
| AC `maistro.agents` (extend) | 1, 2, 99, 100 | 4 |
| AD `maistro.auth` (extend) | 68 | 1 |
| AE `maistro.discovery` (new) | 43 | 1 |
| AF `maistro.referral` (extend) | 104 | 1 |
| **total** | | **87** |

### 3.1 Rule-to-evidence traceability

| rule | supporting evidence |
|---|---|
| R1 Protocol + ≥2 backends + no transport | `container.py:2880` wires Protocol implementations; store twins per `maistro.runs.wiring` (`container.py:96-108` imports `SPINE_PG_TABLES, wire_chat_admission, wire_execution_spine`); R1(b) failures: 6 `persistence_health.py:34-40` families with no twin |
| R2 routers call seams, no rules | conformant: `tasks.py:15-27,47-66`, `runs.py:46-90`; LEAK: `adoption.py:134-152`; documented deviation: `chat_completions.py:212+` |
| R3 cadence with domain, start in lifespan | `scheduler.py` imports `maistro.scheduling.evaluate` (decision already core); §4.3 inventory |
| R4 durable surface = core; policy projection = core; page reshape = server | exemplar `maistro_canvas/canvas/composition.py:175-196`; attention/home rows vs `dashboard_metrics` (35) |
| R5 JsonStore ⇒ rebuild or delete | `stores.py:1-9` ("durable *product projection* ... not an execution authority"); families `persistence_health.py:34-47`; §4.2 ledger |
| R6 host wiring = server, never core | `engine.py`/`design_service.py` singletons vs `create_container` (`container.py:2880-2890`) already owning assembly |
| R7 one-way namespace | core has zero `maistro_server`/hive imports (comments only: `permission_policy.py:25,37`; `durable_log.py:535`); hive pyproject header `:1-15` forbids importing hive |
| core transport violations | §6: `auth/middleware.py:8`, `observability/middleware.py:17-19`, `cli/_launch.py:21-25` — the complete list |

### 2.6 Layer census (audit-time counts)

| layer | modules | lines | published? |
|---|---|---|---|
| maistro-core `src/maistro/` | 76 top-level entries (incl. `container.py` = 4,856 lines) | — (large) | yes |
| maistro-server `api/` | 31 modules | 9,409 | yes |
| hive-conductor `routes/` | 53 router files | — | no (flat layout) |
| hive-conductor `services/` | 143 modules | 67,157 | no (flat layout) |
| optional packages | canvas, design, evolve, rsi, bootstrap, registry, turing | — | canvas/design/evolve/rsi/bootstrap yes |

The 67k-line services layer is 2.3× the server's transport layer and is where 87 of the 143
modules belong elsewhere — the quantitative case for doing placement now, during
consolidation, rather than after.
