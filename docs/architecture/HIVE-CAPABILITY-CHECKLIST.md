# Hive capability checklist

**Status:** learning record. Hive Conductor stays in the tree until every row
below has been reimplemented on the replacement surface and that replacement
has evidence. This document deletes nothing.

**Evidence commit:** `00a6b19fd747b6d4197941e5ca359c0dc015d616` (`develop`).
Route paths below are the decorators in `packages/hive-conductor/backend/routes/`
and the mounts in `packages/hive-conductor/backend/main.py`. UI routes are the
registrations in `packages/hive-conductor/frontend/src/App.tsx`.

**Replacement surfaces.** Product behavior belongs in `maistro-core` when a CLI
or an API can use it, in `maistro-server` when a UI needs the API, and in
Workshop (`packages/maistro-workshop`) for the UI. Workshop starts with no Hive
data migration. Hive code is the checklist, not the implementation to copy.

Neighboring inventories remain the authorities for their own questions:
[FEATURE-PARITY-MATRIX.md](FEATURE-PARITY-MATRIX.md) for UI/API/CLI entry
points, [PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md](PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md)
for Project-first module disposition, and
[WORKSPACE-RETIREMENT-DELETE-MAP.md](WORKSPACE-RETIREMENT-DELETE-MAP.md) for
route retirement. This checklist is the deletion precondition those documents
do not own: a capability is learned only when the replacement does the work.

## How a row is learned

A row is learned when all of the following are true:

1. The replacement surface performs the behavior named in the row.
2. The behavior is proven on that surface, not by Hive still answering the old route.
3. The lesson in the row is preserved: the replacement keeps the constraint Hive already learned, or records a later owner decision that replaces it.

Until then the Hive tree stays. Hive is no longer a JavaScript or end-to-end
merge gate, and that change does not authorize deletion.

## Lessons that apply to every row

These constraints were learned by building and fixing Hive. The replacement
must keep them even when the Hive route is gone.

| Lesson | What Hive proved | Evidence |
| --- | --- | --- |
| One durable data directory | Accounts, sessions, settings, vault, and credential keys live together under `CONDUCTOR_DATA_DIR`. A missing volume, a legacy layout, or a piecemeal copy leaves a process that boots and cannot read itself. | `packages/hive-conductor/README.md` Persistent state |
| Admin and daily user stay separate | The admin identity manages credentials, providers, and settings. Chat and Workspace UI are the daily user's. Admin chat is refused. | `AGENTS.md` learned workspace facts; `packages/hive-conductor/backend/routes/auth.py` |
| Setup is one-time and fails closed | Setup creates the first accounts and cannot replace them after setup or a partial init. Public registration stays closed until an admin opens it. Invitation tokens are shown once and stored as digests. | `packages/hive-conductor/README.md` Registration Policy |
| Canonical workspaces need the embedded runtime | A host process whose `DATABASE_URL` cannot reach Postgres can still serve `/health` and auth from SQLite, while `GET /v1/workspaces` fails because canonical workspaces need the embedded `maistro-core` container. | `AGENTS.md` |
| Gateway discovery uses the LiteLLM proxy vars | Model discovery and chat read `LITELLM_API_BASE` (fallback `LITELLM_PROXY_URL`) and `LITELLM_API_KEY` (fallback `LITELLM_PROXY_KEY`). | `AGENTS.md` |
| Local HTTP needs an explicit insecure transport | Host runs need `SESSION_COOKIE_SECURE=false` and `ALLOW_INSECURE_TRANSPORT=true`. | `AGENTS.md` |
| Hive tasks are missions | `GET /v1/tasks` is Hive's mission list. Core `/tasks` is the engine queue. The two need an explicit mapping. | `packages/hive-conductor/README.md` Boundaries; `routes/missions.py` |
| Delegation is signed | When Hive calls `maistro-server`, `MAISTRO_ROUTER_API_KEY` authenticates the service and `MAISTRO_DELEGATION_KEY` signs the originating user. A caller-editable `user_id` is not a substitute. | `packages/hive-conductor/README.md` Production task identity |
| Optional slices degrade out loud | Design, canvas, evolution, and RSI routers log and stay absent when their package is missing. They do not disappear silently. | `packages/hive-conductor/backend/main.py` `_include_optional_router` |
| Profile polling never settles | The SPA polls `GET /v1/profile` about every 2 seconds, so a browser check that waits for `networkidle` does not finish. | `AGENTS.md` |
| Auth middleware gates `/v1/` | The SPA fallback and `/docs` stay outside that gate. `/v1/` does not. | `packages/hive-conductor/backend/main.py`; `FEATURE-PARITY-MATRIX.md` |
| Membership misses look like absence | Workspace-scoped reads return 404 outside membership. | `packages/hive-conductor/backend/main.py` workshop stream mount comment |

## Capability rows

Each row names the behavior to relearn, where Hive exposes it today, and where
the replacement has to live. `Learned` stays open until the replacement has
evidence.

### Admission and identity

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-01 | Register, log in, log out, and report the current user. OAuth start, link, callback, and convert stay on the same identity door. | `POST /v1/auth/register`, `/login`, `/logout`, `GET /whoami`, `/oauth/{provider}/*`. UI: `Login.tsx`, `Setup.tsx`. | `maistro-server` identity API; Workshop login. | open |
| H-02 | Elevate privilege just in time, and change a user's permissions. | `POST /v1/auth/elevate`, `PATCH /v1/auth/users/{user_id}/permissions`. | `maistro.privilege` through `maistro-server`. | open |
| H-03 | Read and change registration policy, and issue single-use invitations. | `GET/PUT /v1/auth/registration/policy`, invitation list and create. | `maistro-server`. | open |
| H-04 | Complete first-run setup, answer setup questions, and resolve install presets. | `GET /v1/setup/status`, `/questions`, `/presets`, `POST /complete`. UI: `/setup`. | `maistro-bootstrap` plus `maistro-server`. Workshop setup screens are a later UI slice. | open |
| H-05 | Show and dismiss the setup checklist. | `GET /v1/setup-checklist`, dismiss and undismiss. | `maistro-server` and Workshop. | open |
| H-06 | Preview and redeem an external interaction invitation. The token is a header or body credential, not a URL segment. | `GET /v1/auth/interaction-access/preview`, `POST /redeem`. | `maistro-server`. | open |

### Workspaces, projects, and composition

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-07 | Create, list, update, and delete workspaces; manage members, branding, tool bindings, persona templates, and themes. | `/v1/workspaces` including persona templates, members, branding, and tool bindings. | `maistro-core` workspace stores; `maistro-server`; Workshop. | open |
| H-08 | Read and update the workspace agent record. | `GET/PUT /v1/workspaces/{id}/agent`. | The durable Agent in `maistro-core`, exposed by `maistro-server`. | open |
| H-09 | Open a canonical Project by workspace and project id, and refuse an unknown, foreign, or revoked pair. | UI `/w/:workspaceId/p/:projectId` (`ProjectHost.tsx`). API `/v1/workspaces` project routes: root, children, lineage, create, patch, delete. | Workshop Project host over `maistro-server`. | open |
| H-10 | Compose Home and Project regions: add, configure, move, resize, remove, pin, and read widget data. Adaptive compose, clear, place, and undo stay reversible. | `routes/composition.py`, `routes/home.py`, `routes/project_widgets.py`. | Workshop composition over `maistro-server`. | open |
| H-11 | Keep starter tabs `Know`, `Do`, `Write`, `Make`, and `Build` as user-deletable, editable templates on top of custom tabs. | `frontend/src/lib/starterTemplates.ts`. | Workshop shell. | open |
| H-12 | Bind a Project to GitHub, read the worksurface, request an adaptive update, and invalidate on webhook. | `routes/github_worksurface.py`. | `maistro-server`; Workshop opt-in connector. | open |
| H-13 | Stream workspace workshop events, read library status, and store auto-action rules. | `routes/workshop_stream.py`. | `maistro-server` streaming API; Workshop. | open |

### Conversation, attention, and decisions

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-14 | Hold chat sessions, stream and complete a turn, and read a turn by id. | `/v1/chat/sessions`, `/stream`, `/complete`, `/turns/{turn_id}`. UI: `/chat`. | `maistro-server` chat over the Agent loop; Workshop conversation. | open |
| H-15 | Run a named chat workflow. | `POST /v1/chat/workflows/run`. | `maistro-core` graph execution through `maistro-server`. | open |
| H-16 | Turn speech into an intent the chat path can use. | `POST /v1/voice/intent`. | `maistro-server`; Workshop voice. | open |
| H-17 | Project attention, dismiss it, and decide a run stack. | `/v1/workspaces/{id}/attention` and stack decide. UI: `/attention`. | Workshop Home and Project widgets over the same projections. | open |
| H-18 | List interactions and send a reminder. Settlement stays on the HITL door. | `GET /v1/workspaces/{id}/interactions`, remind. | `maistro-server`. | open |
| H-19 | Stage a decision, record feedback, and read or reset decision preferences. | `routes/decision_routing.py`. | `maistro.decisions` through `maistro-server`. | open |
| H-20 | Run discovery, list items, and record item feedback. | `routes/discovery.py`. | `maistro-server`; Workshop. | open |
| H-21 | Interview for program context, keep a brief, and pulse guidance. The alias `/v1/program/cpntext` is an observable typo route and is not a second context store. | `routes/program.py`. UI chat brief flow. | `maistro-server`; Workshop conversation. | open |

### Backlog, goals, graphs, and runs

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-22 | List, create, reorder, block, unblock, and decompose backlog items. | `/v1/backlog`. UI: `/backlog`. `/missions` and `/work-items` redirect here. | `maistro-core` work-source stores; Workshop. | open |
| H-23 | Suggest, clarify, confirm, and discard a work-item draft. | `/v1/work-items`. | Same backlog authority. The old page is already a redirect. | open |
| H-24 | Keep the mission queue readable: list, create, step, status, guidance, and clear. | `/v1/tasks` in `routes/missions.py`. | Map explicitly onto canonical Runs. Do not reuse the core `/tasks` name for this list. | open |
| H-25 | List workspace goals and open one goal. Goal reads do not become a second Run authority. | `GET /v1/workspaces/{id}/goals`. UI: `/goals`. | `maistro-server` over canonical Goals and Runs. | open |
| H-26 | Author a graph: create, update, delete, add and remove nodes and edges, and activate. | `/v1/dags`. UI: `/dags`. | `maistro.graph` through `maistro-server`; Workshop editor. | open |
| H-27 | Start a graph run, including the champion run. | `POST /v1/dags/{id}/run`, `POST /v1/dags/run-champion`. WebSocket `/v1/ws/dags/{dag_id}/run`. | Canonical Run admission. | open |
| H-28 | Inspect a run: list, detail, events, evidence, retention, and time travel, including fork from a sequence. | `/v1/dag-runs`. UI: `/dag-runs`. | `maistro-server` run inspection; Workshop inspector. | open |
| H-29 | Cancel a run, apply hunks, and record run or node feedback. | `POST /v1/dag-runs/{id}/cancel`, hunks, feedback. | Canonical cancellation and feedback. Hive's UI is read-only for cancel; the replacement still has to expose the control. | open |
| H-30 | Read per-node latency and token aggregates, and retention for those metrics. | `/v1/dag-metrics`. | `maistro-server`. | open |
| H-31 | Create, update, delete, and run a schedule, and read schedule history. | `/v1/schedules`. UI: `/schedules`. | `maistro.scheduling` through `maistro-server`. | open |

### Approvals and human gates

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-32 | List capability approvals and answer one. | `GET /v1/capabilities/approvals`, `POST /approvals/{request_id}`. UI: `/approvals`. | `maistro.capabilities` approval store; `maistro approvals` CLI already exists. | open |
| H-33 | List pending HITL, show a node surface, answer, cancel, expire, reassign, and manage invitations. | `/v1/hitl`. | Same approval authority. A reminder does not settle the gate. | open |

### Capabilities, models, and secrets

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-34 | List capability slots, discover them, update a slot, and run self-repair proposals. | `/v1/capabilities`. UI: `/capabilities`. `/agents`, `/skills`, `/mcp`, and `/topology` redirect here. | `maistro.capabilities`; Workshop capability inspector. | open |
| H-35 | Create, update, delete, scan, forge, and toggle skills. | `/v1/skills`. | `maistro.skills`. Hive's forge route is part of the checklist even where the current forge is thin. | open |
| H-36 | Create, update, delete, scan, and forge agents. | `/v1/agents`. | `maistro.agents` and the durable Agent identity. | open |
| H-37 | Register, approve, scan, test, discover, and remove MCP servers, and list tools. | `/v1/mcp`. | `maistro-server` MCP door with Warden/policy. | open |
| H-38 | List providers, store a provider key, and activate a provider. Model lists come from the configured gateway. | `/v1/providers`, `GET /v1/settings/models`. | `maistro-server` model setup API. | open |
| H-39 | Store, test, and delete per-user integration credentials. Secret values do not round-trip in list responses. | `/v1/credentials`. UI: `/credentials`. | `maistro.credentials`; admin utility in Workshop. | open |
| H-40 | Read provider, model, and outcome quotas. | `/v1/quotas`, `GET /v1/settings/quotas`. UI: `/quotas`. | `maistro.quota` through `maistro-server`. | open |

### Memory, profile, settings, and audit

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-41 | List memory namespaces and entries; create, update, delete, reinforce, decay, and contradict an entry; read stats. | `/v1/memory`. UI: `/memory`. `/knowledge` redirects to profile. | `maistro.memory` with scope checks. | open |
| H-42 | Read and update the profile. | `/v1/profile`. UI: `/profile`. | `maistro-server`; Workshop account utility. | open |
| H-43 | Read and update settings, volatile settings, features, and reload. A settings write that is not confirmed returns 503. | `/v1/settings`. UI: `/settings`. | `maistro-server`. The 503 behavior is part of the lesson. | open |
| H-44 | Read, export, and retain the audit log, and append an entry. | `/v1/audit`, `GET /v1/settings/audit`. UI: `/audit`. | Durable audit through `maistro-server`. | open |
| H-45 | Keep dashboard layout, widget examples, demos, and deck templates readable where a surface still calls them. | `routes/dashboard_layout.py`. `/dashboard` redirects to `/home`. | Only the calls the replacement UI still needs. | open |

### Canvas, design, and creative editors

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-46 | Open Design Studio and Deck Builder as package-contributed editor hosts. When the package router is absent, the shell says the package is required. | Package routes in `App.tsx`; `/cli/canvas` redirects to `/design-studio`. | `maistro-canvas` and `maistro-design`; Workshop editor host. | open |
| H-47 | Create design projects, list skills, packs, and systems, render, and check consistency. | `/v1/design/*` from `routes/design.py`, mounted under `/v1`. | `maistro-design` through `maistro-server`. | open |
| H-48 | Read the canvas DAG, evaluate, and report hill-climb status. | `/v1/canvas/dag`, `/v1/canvas/eval`, `/v1/canvas/hill-climb/status`. | `maistro-canvas`. | open |
| H-49 | Run the project onboarding wizard: create, scan, deploy, and read events. The external-build webhook stays on this door. | `routes/projects.py` (`/v1/projects` onboarding). | `maistro-server`. This is distinct from Workspace Project scope. | open |

### Operations and supporting doors

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-50 | List containers, read logs, start, stop, restart, delete, build, and suggest a Dockerfile. | `/v1/containers`. UI: `/containers`. | Sandbox/container service through `maistro-server`. | open |
| H-51 | Open a CLI session and execute a registered command. | `/v1/cli/sessions`, `/commands`, `/exec`. UI: `/cli`. | The product CLI remains `maistro`. The browser console is learned only if the replacement keeps a command set with a backend contract. | open |
| H-52 | Hold a harness session, send, stream, and delete it. | `/v1/harness`. | `maistro-server` if Workshop still needs an external harness door. | open |
| H-53 | Serve health and readiness, and the API docs assets. | `/health`, `/health/ready`, `/docs`. | `maistro-server`. | open |
| H-54 | Read install-session defaults and merge partial answers. The standalone image returns 503 until bootstrap is bundled. | `/v1/install/session`. | `maistro-install` and `maistro-server`. | open |
| H-55 | Compare DAG topology and read group fields. | `/v1/topology`. The old topology page redirects to capabilities. | `maistro-server` if the comparison stays a product capability. | open |
| H-56 | Read and write the message board, including unread count and mark-all-read. Attention projects unread messages. | `/v1/messages`. `/messages` redirects to `/attention`. | Attention projections; a separate message page is already merged away. | open |
| H-57 | Propose DAG optimizations and accept or reject a proposal. | `/v1/optimizer`. `/optimizer` redirects to `/attention`. | Same attention/proposal authority. | open |
| H-58 | Read and trigger eval-judge verdicts for a run. | `/v1/eval-judge`. | `maistro-server` evaluation door. | open |
| H-59 | Read Jira and Airtable widget data, and capture a screenshot widget. These stay opt-in connectors. | `/v1/widgets`. | Workshop Library addons, disabled until installed. | open |
| H-60 | Settle and reverse referral credit, and read balance and settlements. | `/v1/referrals`. | A commercial ledger outside the graph runtime, if the replacement keeps referrals. | open |
| H-61 | Accept bounded real-user telemetry and report a summary. The route stays present when ingest is off, and answers 202. | `/v1/rum`. | `maistro-server` if telemetry stays. | open |
| H-62 | Stream task updates. | WebSocket `/v1/ws/tasks/{task_id}`. | `maistro-server` streaming. | open |
| H-63 | Report liveness of the Hive process separately from the engine. | `GET /health` on the Hive app. | The replacement process health endpoint. | open |

### Staged surfaces

These ship in Hive and stay staged. Learning them means preserving the stage,
not promoting them into the v1.0 shell.

| ID | Behavior to relearn | Hive evidence | Replacement | Learned |
| --- | --- | --- | --- | --- |
| H-64 | Evolution status, population, champion, lineage, tournament, seed, cycle, and pack-promotion approve or reject. The UI route is hidden for v1.0. | `/v1/evolution`. `Evolution.tsx` stays in tree with no shipped route. | `maistro-evolve` on the canonical spine, still staged until the v1.2 restore decision. | open |
| H-65 | RSI status, models, test profiles, runs, stop, reviews, and RLPHD. The page requires `rsi.execute`. | `/v1/rsi`. UI: `/rsi` behind `PermissionBoundary`. | `maistro-rsi`, still permission-gated. | open |

## Deletion precondition

Hive may be deleted only after every row above is marked learned with
replacement evidence, and after the retirement ledger and delete map agree
that the old routes are gone. Until that record exists, the tree stays.
