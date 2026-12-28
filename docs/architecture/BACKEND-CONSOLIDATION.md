# BACKEND-CONSOLIDATION — current-state architecture and one-backend plan

**Worktree:** `/home/dev/Git/wt/maistro-server-merge` (branch tip `dd06180b58`)
**Scope of evidence:** `e4b7f01d55..dd06180b58` already landed on this branch: dead routes deleted, `/v1/auth` session router stubbed (`a9ece56509`), `/v1/workspaces/{id}/goals` written natively over the authorized goal seam (`501af0d84c`), `maistro.users` added (`71632d2769`, `dd06180b58`), pi-lens scope excludes the retiring hive backend (`fe91d27263`).
**Method:** every route claim below comes from reading the `include_router` calls in both `main.py` files and the `APIRouter`/decorator declarations in each router module, cross-checked where possible against a **live introspection of the maistro-server app** (207 effective routes, via `maistro_server.api.route_table.iter_effective_routes`, run in this worktree's `.venv`). The hive-conductor app **cannot be imported in the root venv** (`ModuleNotFoundError: No module named 'maistro_design'` from `services/brief_commit.py:77`), so its table below is decorator-level, not machine-introspected. Frontend caller evidence is a static grep of `packages/hive-conductor/frontend/src/{lib,pages,components,hooks}` **excluding** the generated `src/api/types.gen.ts`.
**Read-only audit note:** 40 live Pyright errors exist in five retiring hive service files (`services/interactions.py`, `identity_health.py`, `home_projections.py`, `home_layouts.py`, `home_eisenhower.py`). They were confirmed by live LSP probe in the session that wrote this doc and deferred (`fe91d27263` already excludes this backend from pi-lens); they are owned by the lane that deletes/rewrites these files, not by this document. Nothing in this doc depends on them.

---

## 1. Executive summary

- **Two HTTP backends are live today.** maistro-server (survivor, canonical spine, 207 mounted routes at HEAD) and hive-conductor (product UI backend, ~300 routes across 50+ routers, being retired).
- **Duplication is real but lopsided:** workspaces, projects, backlog, campaigns, goals, interactions and auth exist on *both* backends — in every case the maistro-server family is the newer, core-store-backed one, and the hive family is the one to retire.
- **~52 hive route families have no maistro-server equivalent.** 24 of them wrap a core domain that already exists (`MOVE`); 7 need a core domain built first (`BUILD-CORE-FIRST`: DAG signals — eval-judge, optimizer aggregation, node metrics, thumbs feedback — plus MCP, Attention projection, durable settings record, program/brief intake); 12 are owner calls (`DECIDE`); 1 is an ops tool (`ADMIN-SURFACE`: containers).
- **"Built in the wrong place" is confirmed and specific:** attention, home/composition runtime, workshop auto-actions, the optimizer signal stack, the eval-judge verdict store, and the settings persistence contract are hive services with only *partial* or *model-only* homes in `maistro-core` (`maistro/workshop/` has models+runtime+stores; `maistro/capabilities/approval_store.py` + `durable_hitl_approval.py` already carry HITL durability).
- **Three biggest risks.** (1) *Identity:* the SPA's whole session layer (login/register/OAuth/registration policy/elevate/permissions) is hive-only; maistro-server has a 4-route stub (`api/session_auth.py:100-174`) and `maistro.users` landed only at this branch tip — until parity lands, the frontend cannot repoint. (2) *Contract generation:* `types.gen.ts` is generated **from the hive app's OpenAPI** (`scripts/dump-hive-openapi.py`), so every frontend type silently describes the backend being deleted. (3) *Blast radius:* `hive-conductor/frontend` is hard-referenced by 28 files across CI workflows, check scripts, Dockerfiles and tests (§6) — the frontend move is a repo-wide surgery, not a package move.
- Legacy dupes on the survivor itself need deletion before cutover: unversioned root mounts (`main.py:1166-1174`) and the double-prefixed `/v1/v1/chat/completions` + `/v1/v1/models` artifacts (§2.1, verified live).

---

## 2. Route inventory — the complete map

### 2.0 Method and caveats

- maistro-server routers are mounted in `packages/maistro-server/src/maistro_server/main.py:1112-1174`; `API_V1_PREFIX = "/v1"` at `main.py:1117`. Four workspace-scoped routers (`projects`, `backlog`, `backlog_history`, `campaigns`) are **nested** into the workspaces router at `api/workspaces.py:37-44` — they never appear in `main.py`, which is why a `main.py`-only reading misses them.
- Live introspection result (authoritative): **207 effective routes** on maistro-server at HEAD, including the legacy root duplicates.
- hive-conductor routers are mounted in `packages/hive-conductor/backend/main.py:399-513` plus four optional routers via `_include_optional_router` (`main.py:64-102`, mounted `main.py:514-517`: `routes.design` at `/v1`, `routes.canvas` at its own `/v1/canvas`, `routes.evolution` at `/v1/evolution`, `routes.rsi` at `/v1/rsi`).
- "core domain module exists?" checks `packages/maistro-core/src/maistro/<domain>/` at this tip. "FE caller?" = path observed in frontend `lib/pages/components/hooks` (not the generated client).
- Dispositions: `KEEP` (maistro-server canonical), `MOVE` (core domain exists — write the route over it), `BUILD-CORE-FIRST` (no core domain: build it, then the route), `DELETE` (no caller / superseded), `ADMIN-SURFACE` (keep as ops tool), `DECIDE` (owner call).

### 2.1 maistro-server route families (canonical survivor)

| # | Path family | Router (file:line) | Core domain module | FE caller today | Disposition + notes |
|---|---|---|---|---|---|
| S1 | `/health`, `/health/{live,ready,startup,version}` | `api/health.py:23,194-256` | — | — (ops) | **KEEP** — canonical health; absorbs hive `/health` at cutover |
| S2 | `/metrics` | `api/metrics.py:13,47` | — | — (ops) | **KEEP** |
| S3 | `/docs`, `/redoc`, `/openapi.json` | FastAPI defaults (`main.py:969`) | — | no | **KEEP** — becomes the OpenAPI source for the SPA client (§5) |
| S4 | `/a2a/tasks/create`, `/a2a/tasks/by-idempotency-key/{k}` | `api/a2a.py:20,69,116` | `maistro.runs` (admission) | no | **KEEP** |
| S5 | `/tasks` CRUD + result (root + `/v1/tasks`) | `api/tasks.py:29,68-217` | `maistro.tasks` | no (server-native callers) | **KEEP** — root dupe → `DELETE` (see S23) |
| S6 | `/runs/{run_id}` get/cancel/node-runs (root + `/v1/runs`) | `api/runs.py:40,98-205` | `maistro.runs` + `RunStoreBoundary` (`main.py` lifespan wires it) | no | **KEEP** — the run-inspection surface that absorbs hive `/v1/dag-runs` |
| S7 | `/v1/admin/strikes/{user}/{enable,remove,unlock}` | `api/strikes.py:19,120-150` | `maistro` identity/quota | no | **KEEP** (admin) |
| S8 | `/v1/adoption/*` (settlements, receipts, offer, decision) | `api/adoption.py:54,194-255` | `maistro.adoption` | no (external participants) | **KEEP** — receipt-token capability door (#2725) |
| S9 | `/v1/auth/{login,logout,whoami,elevate}` | `api/session_auth.py:22,100-174`, mounted `main.py:1152` | `maistro.users` (**new**, `users/store.py`, `pg_store.py`) | SPA calls `/v1/auth/login` etc. (today answered by *hive*) | **MOVE** — complete this stub from hive's full auth family (H3) |
| S10 | `/v1/catalog/{org}/extensions…` | `api/catalog.py:27,41-73` | `maistro.extensions` | no | **KEEP** |
| S11 | `/v1/chat/completions`, `/v1/models` (OpenAI door) | `api/chat_completions.py:73,501`; `api/models.py:15,38` | `maistro.container` (Conduit) + `maistro.capabilities.model_chat` | no | **KEEP** — but see S22/S23: the canonical `/v1`-mounted copies are double-prefixed; the working door is the backward-compat root mount |
| S12 | `/v1/extensions/*` (install lifecycle, policy, health, usage, state) | `api/extensions.py:84,497-1430` | `maistro.extensions` | no | **KEEP** |
| S13 | `/v1/interactions/external/{view,settle}` + member handlers | `api/interactions.py:209,212-381`, mounted `main.py:1149` | `maistro.interactions` (`gateway.py`, `external_surface.py`) | SPA calls hive's workspace interactions today | **KEEP** — absorbs hive `/v1/workspaces/{ws}/interactions` (H22) and `/v1/auth/interaction-access` (H4); 3 of 5 handlers' mounted paths not individually introspected (Appendix A) |
| S14 | `/v1/user-model/*` (facts, history, correct, recall…) | `api/user_model.py:24,186-262`; 503-offline pattern `main.py:66-80` | `maistro.memory.user_model` (PG-only) | no | **KEEP** |
| S15 | `/v1/webhooks/{github,ci}` (root dupes too) | `api/webhooks.py:32,190-302` | — | no | **KEEP** |
| S16 | `/v1/workspaces` CRUD + members + invites (root dupes) | `api/workspaces.py:36,73-211` | `maistro.workspaces` (+ `maistro.users` for members) | SPA calls hive's workspaces family today | **KEEP** — absorbs hive H17 |
| S17 | `/v1/workspaces/{ws}/backlog…` (+history, claim, deps, parent) | `api/backlog.py:49,289-540` + `api/backlog_history.py:31,52`, nested via `api/workspaces.py:38-39` | `maistro.workspaces.backlog` / `maistro.backlog` | SPA calls **hive** `/v1/backlog` today (H15) | **KEEP** — the hive flat `/v1/backlog` family dies (H15) |
| S18 | `/v1/workspaces/{ws}/campaigns…` | `api/campaigns.py:45,122-352`, nested `api/workspaces.py:44` | `maistro.workspaces.campaigns` | none seen | **KEEP** |
| S19 | `/v1/workspaces/{ws}/goals…` (native over goal seam) | `api/goals.py:38,229-376`, mounted `main.py:1137` at `/v1/workspaces` | `maistro.goals` (`store.py`, `pg_store.py`, `authorization.py`) | SPA calls hive's read-only inspection (H26) | **KEEP** — hive inspection family dies (H26); keep whatever read shapes the UI needs |
| S20 | `/v1/workspaces/{ws}/projects…` (root dupes) | `api/projects.py:36,160-481`, nested `api/workspaces.py:37` | `maistro.projects` (+ `ProjectScopeStore`) | SPA calls hive's `workspace_projects` today (H18) | **KEEP** — hive duplicate dies (H18) |
| S21 | `/v1/stream/{task_id}` (WebSocket) | `api/ws.py:21,151`, mounted `main.py:1145` | `maistro.tasks` | SPA uses hive `/v1/ws/tasks/{id}` WS today | **KEEP** — absorbs hive task WS (H36) |
| S22 | `/v1/v1/chat/completions`, `/v1/v1/models` | artifact of `chat_completions.py:73`/`models.py:15` router prefix `/v1` **plus** `main.py:1142-1143` include prefix `/v1` | — | no | **DELETE** — double-prefix artifact; verified in live route table |
| S23 | Legacy unversioned root mounts (`/tasks`, `/runs…`, `/workspaces…`, `/backlog…`, `/campaigns…`, `/projects…`, `/webhooks…`, `/stream/{task_id}`, `/chat/completions`, `/models`, `/user-model…`) | `main.py:1166-1174` ("will be removed in v2") | — | no | **DELETE** — shrink before cutover so the SPA contract has exactly one path per operation |

Server-side tally: **KEEP 20 · MOVE 1 (S9) · DELETE 2** (S22, S23).


### 2.2 hive-conductor route families (retiring backend)

All mounts below are in `packages/hive-conductor/backend/main.py` (line cited per row); router/decorator lines cited as `routes/<file>.py:<line>`. "core?" = `maistro-core` module at this tip.

| # | Path family | Mount / router evidence | Core domain module exists? | hive service dependency | FE caller (lib/pages, excl. types.gen) | Disposition |
|---|---|---|---|---|---|---|
| H1 | `/health`, `/health/ready` | `main.py:399`; `routes/health.py:15,378,483` | server S1 exists | `services/persistence_health`, engine/foundation status | no (ops) | **DELETE** (with backend; S1 canonical) |
| H2 | `/docs`, `/docs/static/*` (vendored CSP-safe docs, #1425) | `main.py:402`; `routes/api_docs.py:56,133-177` | server `/docs` exists (S3) | — | no | **DELETE** — if CSP-safe docs are wanted on the server, port the vendored-asset trick (owner call, see §8.10) |
| H3 | `/v1/auth`: register `:1227`, login `:1305`, logout `:1355`, whoami `:1387`, capabilities `:1398`, elevate `:1413`, `PATCH users/{id}/permissions` `:1525`, registration policy/invitations `:1586-:1664`, OAuth start/link/callback/convert `:902-:1157` | `main.py:403`; `routes/auth.py:60` | **YES (new)** — `maistro.users` (`model/store/pg/sqlite`), landed `71632d2769`+`dd06180b58` | `services/foundation` (state DB: accounts, sessions, registration policy), `username_registry` | login/logout/whoami/elevate (2 call sites each); register, registration/*, oauth/*, permissions called by Setup/admin flows | **MOVE** — complete server stub S9 over `maistro.users`; port session store, OAuth linking, registration policy, permissions admin |
| H4 | `/v1/auth/interaction-access/{preview,redeem}` | `main.py:418`; `routes/interaction_access.py:52,114-137` | `maistro.interactions` | `services/interaction_invitations` | preview, redeem | **MOVE** — fold into S13 external gateway (#2719/#2721) |
| H5 | `/v1/credentials`: providers `:127`, CRUD `:132-:395`, config `:180/:193`, test `:317` | `main.py:404`; `routes/credentials.py:25` | `maistro.credentials` + `maistro/vault.py` | `services/user_credentials`, `services/secrets`, entra_* | config (2), test/delete, providers | **MOVE** |
| H6 | `/v1/install/session` GET/POST | `main.py:405`; `routes/install.py:10,30-36` | none | `services/foundation` (first-run session) | none seen | **DECIDE** — installer bootstrap state: keep as server ops surface or fold into `/v1/setup` |
| H7 | `/v1/providers`: GET `:128`, `PUT {name}/key` `:157`, `POST {name}/activate` `:169` | `main.py:406`; `routes/providers.py:23` | `maistro.providers` | `services/model_store`, `entra_entitlements/jit/oauth` | key (1), activate (1), list | **MOVE** (merge with S10/S11 model/catalog surface; Entra legs are an owner question, §8.6) |
| H8 | `/v1/chat`: turns `:126`, sessions CRUD `:181-:225`, workflows/run `:238`, messages `:255`, complete `:883`, stream `:990` | `main.py:407`; `routes/chat.py:46` | `maistro.sessions` (`store/turns/search`) + `wire_chat_admission` (Container) | `services/chat_runs` (#1037 canonical Runs), `chat_gate` (#315 Warden), `chat_completion` (legacy PM agent), `brief_chat` | sessions (6), stream (5), sessions/{id} (2), complete, turns, workflows/run, messages | **MOVE** — consolidate with S11 into one chat door on the server; keep SSE; retire `chat_completion` legacy agent in favor of Conduit/`ConductorAgent` |
| H9 | `/v1/hitl`: pending `:668`, `{run}/{node}` `:765`, surface `:850`, expire `:914`, reassign `:961`, cancel `:1022`, answer `:1057`, invitations `:1213-:1336` | `main.py:408`; `routes/hitl.py:80` | **partial** — `maistro/capabilities/approval_store.py` (durable approvals), `durable_hitl_approval.py` (#2405 approval-gated effects as waiting-human NodeRuns) | `services/hitl_authorization` (canonical Workspace/Project authz; owns no Run state) | pending, answer (2+), reassign, cancel, invitations | **MOVE** — server route layer over the canonical pause-NodeRun seam; surface/invitations included |
| H10 | `/v1/schedules`: CRUD `:245-:492`, history `:253`, run `:539` | `main.py:419`; `routes/schedules.py:27` | **YES** — `maistro.scheduling` (`engine/cron/pg_store/store/model`) | `services/scheduler`, `schedule_projection` | schedules (2), {id} (3), run | **MOVE** |
| H11 | `/v1/skills`: CRUD `:67-:135`, scan `:149`, forge `:206`, toggle `:225` | `main.py:420`; `routes/skills.py:14` | `maistro.skills` | `services/skill_optimizer` | none seen in top-100 | **MOVE** |
| H12 | `/v1/agents`: CRUD `:72-:166`, scan `:201/:230`, forge `:315` | `main.py:421`; `routes/agents.py:48` | `maistro.agents` | `services/agent_materialization` (#840 boot roster), `workspace_agent` | forge, scan (2), {id}/scan | **MOVE** |
| H13 | `/v1/program`: context `:68`, **`/cpntext` typo dupe `:69`**, interview/answer `:87`, guidance `:124`, pulse `:144`, brief CRUD `:195-:290` | `main.py:422`; `routes/program.py:43` | none (goals-adjacent only) | `services/brief_store`, `brief_commit` (#1823 crash recovery), `brief_chat`, `program_hyperagent`, `persona_authoring` | context, pulse, guidance, brief (4 calls) | **BUILD-CORE-FIRST** — program intake/brief is a real domain (durable commit records) with no core home; fix the `:69` typo route in passing |
| H14 | `/v1/projects` (onboarding wizard: create/list/scan/deploy/events, external-build webhook) | `main.py:426` (router carries own `/v1/projects` prefix, `routes/projects.py:14,75-259`) | different — `maistro.projects` is Workspace/Project *scope* (S20) | `services/repo_scanner`, `maistro_projects_scope` | projects (2), {id}/scan, deploy, events, webhooks/external-build | **DECIDE** — distinct product (intake wizard); do NOT confuse with S20 during migration |
| H15 | `/v1/backlog` (flat, full-path style) `:111-:308` | `main.py:427`; `routes/backlog.py:28` | S17 already canonical (workspace-scoped) | `services/backlog` | backlog (3+2), {item} (4), block/unblock/reorder/decompose/pin/archive/restore/resume | **DELETE** — repoint SPA to S17; server family is mounted and live (introspection) |
| H16 | `/v1/canvas/{dag,eval,hill-climb/status}` (optional mount) | `main.py:515` (own prefix, `routes/canvas.py:21,211-240`) | S22 `/v2/canvas` is a different (design) surface | `services/canvas_dag`, `ui_climb_vm`, `hill_climber` | canvas/dag, eval, hill-climb/status | **DELETE** — DAG-eval surface folds into the DAG/optimizer decision (H40/H45); design canvas stays on S22 |
| H17 | `/v1/workspaces` (hive): persona-templates `:107/139/187/221`, themes `:234`, persona feedback `:239`, CRUD/members `:245-:341`, ws feedback `:374`, tool-bindings `:425`, branding `:487/:496`, agent persona `:535/:555` | `main.py:428`; `routes/workspaces.py:65` | `maistro.workspaces` + `maistro/branding/` + `maistro/personas/` | `tenant_branding`, `themes`, `workspace_agent`, `workspace_preferences`, `default_workspace` | persona-templates (2+), themes, tool-bindings, members (2), agent, branding | **MOVE** — server S16 carries CRUD/members; port persona/theme/branding/agent-persona/tool-bindings over core stores |
| H18 | `/v1/workspaces/{ws}/projects` (hive duplicate): root `:77`, `{pid}` `:87`, children `:101`, lineage `:119`, CRUD `:134-:167` | `main.py:432` (own prefix `routes/workspace_projects.py:29`) | S20 already canonical | `services/project_authority` | projects (3), {pid} (3), root, children, lineage | **DELETE** — repoint SPA to S20; port the one missing read (`/lineage`) to S20 first |
| H19 | `/v1/workspaces/{ws}/attention`: GET `:52`, dismiss POST/DELETE `:65/:95`, stacks `:111`, decide `:130` | `main.py:433`; `routes/attention.py:32` | none — projection logic is hive-only | `services/attention` (read-time projection #1049; persists only defer/dismiss prefs) | attention (1), dismiss (2), stacks/decide (2) | **BUILD-CORE-FIRST** — ship the projection as a server read-model over canonical stores (paused NodeRuns, failed Runs, unread messages, pending proposals) |
| H20 | `/v1/workspaces/{ws}/stream` SSE `:73` + `workshop/auto-actions` `:114/:133` + `workshop/events` `:158` (+ library-status consumed by SPA) | `main.py:437`; `routes/workshop_stream.py:30` | partial — `maistro/events/` (bus/outbox/durable_log), `maistro/workshop` | `services/workshop_stream` (projection, zero-outbound), `workshop_events` (auto-actions + Sentinel gate + builders admission holds) | stream (1), auto-actions (2), events (1) | **MOVE** (stream/events projection) — auto-action *rules engine* is BUILD-CORE-FIRST sub-scope (§3.11) |
| H21 | `/v1/workspaces/{ws}/decision/{staging,feedback}` `:86/:126` + `/v1/profile/decision-preferences{,/reset}` `:150/:156` | `main.py:438` and `main.py:467`; `routes/decision_routing.py:37-:38` | **YES** — `maistro.decisions` (`routing.py`, `preference_store.py`, `linear_ts.py`) | `services/decision_routing`, `preference_calibration` | staging (1), decision-preferences (2+reset) | **MOVE** — server route layer over the TS-posterior seam |
| H22 | `/v1/workspaces/{ws}/interactions`: GET `:54`, remind `:96` | `main.py:444`; `routes/interactions.py:24` | `maistro.interactions` | `services/interaction_invitations` | interactions (1), remind (1) | **MOVE** — fold into S13 (server owns the settlement boundary) |
| H23 | `/v1/workspaces/{ws}/discovery`: config `:78/:87`, run `:99`, items `:121`, feedback `:130`, status `:145` | `main.py:445`; `routes/discovery.py:22` | none | `services/discovery`, `repo_scanner`, `canonical_corpus`, `pack_search` | none seen | **DECIDE** — improvement-candidate pipeline; product call whether it survives retirement |
| H24 | `/v1/workspaces/{ws}/home/*`: layout `:201/:213`, pin `:242`, projections `:266`, adaptive `:276/:286/:303`, priorities `:344-:447` | `main.py:449`; `routes/home.py:45` | **partial** — `maistro/workshop/` (models+runtime+registry+stores, #2861/#2860) | `services/home_layouts` (durable authority), `home_projections`, `home_eisenhower` | layout (1), projections (1), pin (1), adaptive/dismiss (2), priorities (5+) | **MOVE** — finish migrating the durable layout authority into `maistro.workshop`, then route over it (§3.9) |
| H25 | `/v1/workspaces/{ws}/composition/*` `:350-:1405` + `/v1/workspaces/{ws}/projects/{pid}/composition/*` (project_widgets `:138-:269`) | `main.py:460` and `main.py:459`; `routes/composition.py:71`, `routes/project_widgets.py:44` | **partial** — `maistro/workshop` (shared composition runtime #2554 models in core) | `services/composition_modules`, `project_composition`, `worksurface_views` | composition (3+), views (5+), regions, adaptive, preferences, modules (1) | **MOVE** — same target as H24; one authority (`services.home_layouts` today) |
| H26 | `/v1/workspaces/{ws}/goals` (read-only inspection) `:49/:55` | `main.py:483`; `routes/goals.py:30` | S19 already canonical (native over goal seam, `501af0d84c`) | `services/goal_inspection` | goals (2, `?limit=100`) | **DELETE** — repoint SPA to S19; carry over any `GoalInspectionView` read shape the UI needs |
| H27 | `/v1/workspaces/{ws}/projects/{pid}/github/*`: binding `:78/:93/:129`, worksurface `:147`, adaptive-request `:185`, webhook-invalidate `:213` | `main.py:461`; `routes/github_worksurface.py:21` | none | `services/github_worksurface` | binding (2), worksurface (1), adaptive-request (1) | **DECIDE** — GitHub worksurface has no core home; owner call (§8.7) |
| H28 | `/v1/mcp`: servers CRUD `:124-:224`, scan `:235`, test `:258`, tools `:280`, discover `:300` | `main.py:462`; `routes/mcp.py:20` | **none** — `maistro/integrations/` has no MCP | `services/mcp_client`, `mcp_manifest_loader`, `mcp_defaults` | servers (2), tools, discover, test, approve | **BUILD-CORE-FIRST** — MCP registry domain, then routes |
| H29 | `/v1/cli`: sessions `:52/:59`, commands `:79`, exec `:127` | `main.py:463`; `routes/cli.py:39` | none | `services/cli_commands` | sessions (2), exec, commands | **DECIDE** — bridge for the CLI page; owner call vs. removing the page |
| H30 | `/v1/containers`: list/get `:165/:185`, start/stop/restart `:206-:238`, delete `:254`, logs `:269`, build `:299`, suggest `:323` | `main.py:464`; `routes/containers.py:14` | none (docker ops) | `services/tool_executor`, `hyperlight_executor` | containers (3+), build, suggest, logs | **ADMIN-SURFACE** — ops tool; keep (on either backend) as an operator panel, out of the product contract |
| H31 | `/v1/memory`: namespaces `:18`, entries CRUD `:43-:99`, reinforce/decay/contradict `:104-:127`, stats `:147` | `main.py:465`; `routes/memory.py:11` | `maistro.memory` | `services/memory_decay` (process-lifetime cadence, SPEC-080126-9e42) | entries (5+), namespaces, stats | **MOVE** |
| H32 | `/v1/profile`: GET/PUT/PATCH/DELETE `:65-:137` | `main.py:466`; `routes/profile.py:29` | `maistro.users` (new) | `services/profile_store`, `persona_feedback` | profile (5), decision-preferences via H21 | **MOVE** — over `maistro.users` |
| H33 | `/v1/settings`: GET/PUT/PATCH `:73-:122`, record `:80`, volatile `:145-:161`, reload `:174`, audit `:217`, quotas `:241`, models `:256`, features `:392` | `main.py:468`; `routes/settings.py:41` | **partial** — core config is env-only; durable `SettingsRecord` + read-back ack has no core home | `services/settings_store` (read-back-acknowledged writes, #334/#1238/#1179) | settings (2), settings/models (5), audit, features, quotas, record, volatile, reload | **BUILD-CORE-FIRST** — durable settings-record domain in core (with the read-back contract), then server routes; the 503-on-unpersisted handler (`main.py:389-397`) must move with it |
| H34 | `/v1/capabilities`: list `:72`, discover `:83`, patch slot `:102`, self-repair `:243/:251`, approvals `:267/:282` | `main.py:469`; `routes/capabilities.py:36` | `maistro.capabilities` (approval inbox shipped by core) | `services/capabilities_wiring` (provider registration + operator activation) | capabilities (2), approvals (2), discover, self-repair (2) | **MOVE** |
| H35 | `/v1/harness`: sessions `:136`, send `:145`, stream `:160`, delete `:183` | `main.py:470`; `routes/harness.py:31` | `maistro/capabilities/harness_manager.py` | `services/tool_binding`, `governed_tools` | sessions (3+), stream | **MOVE** |
| H36 | `/v1/ws`: WebSocket `/tasks/{task_id}` `:87`, WebSocket `/dags/{dag_id}/run` `:118` | `main.py:471`; `routes/ws.py:17` | S21 for tasks | `services/engine` | `dagTypes.ts` (dags WS) | **DELETE** — task WS → S21; DAG WS dies with H40/H41 disposition |
| H37 | `/v1/setup`: status `:180`, questions `:200`, complete `:545`, presets `:643-:677` | `main.py:472`; `routes/setup.py:27` | none | `services/onboard_db` | status/questions/presets/complete (4) | **DECIDE** — onboarding flow: port as-is or rebuild over `maistro.users` (§8.5) |
| H38 | `/v1/setup-checklist`: GET `:345`, dismiss/undismiss `:379/:397` | `main.py:473`; `routes/setup_checklist.py:31` | none | — | checklist (3) | **DECIDE** (pairs with H37) |
| H39 | `/v1/widgets`: jira `:67`, airtable `:183`, metrics `:292`, airtable fields/bases/tables `:362-:438`, screenshot `:480` | `main.py:474`; `routes/widgets.py:35` | none (external SaaS) | `services/airtable_cache` | none seen in top-100 (widget pages may be dormant) | **DECIDE** — external-integration widgets; owner call on product future |
| H40 | `/v1/dags`: CRUD `:212-:311`, activate `:318`, nodes `:341/:361`, edges `:386/:402`, run `:416` (429 admission), run-champion `:489` | `main.py:475`; `routes/dags.py:49` | **partial** — `maistro/graph/` (`dag_registry.py`, `dag_validator.py`, `editing.py`, `definitions.py`, `durable_runs/`) | `dag_agents`, `canvas_dag`, `graph_runner`, `canonical_dag_runner`, `legacy_dag_node`, `execution_mode`, `dag_execution_scope` (already core-scoped: imports `maistro.projects.scope`/`workspaces.model`) | dags (2+), {id} (3), nodes (3), edges (2), activate (2), run, run-champion | **MOVE** — template CRUD over `maistro.graph` registry; audit runner semantics (`graph_runner` vs canonical spine) before the route lands (§7, Phase 7) |
| H41 | `/v1/dag-runs`: list `:288`, retention `:294`, cancel `:332`, hunks/apply `:457`, evidence `:559`, get `:590`, time-travel `:620-:667`, events `:802` | `main.py:476`; `routes/dag_runs.py:73` | canonical Run spine (`maistro.runs`, `graph/durable_runs`) | `dag_run_store` (in-memory ring buffer), `dag_run_live`, `dag_run_inspection` (reconciliation), `dag_run_time_travel`, `dag_recovery`, `registered_dag_recovery`, `stacked_run_decisions` | dag-runs (2+), cancel (3), evidence, events, hunks/apply, time-travel (3) | **MOVE** — fold inspection into S6 (`/v1/runs`); the ring buffer is presentation-only (§3.2) and retires |
| H42 | `/v1/dag-runs/{id}/feedback` + `nodes/{node}/feedback` | `main.py:486`; `routes/feedback.py:49,224-235` | adjacent — `maistro.decisions` feedback events | `services/feedback_service` (thumbs outcomes) | feedback (2) | **BUILD-CORE-FIRST** — durable thumbs/outcome store feeding the optimizer signal stack |
| H43 | `/v1/dag-metrics`: retention `:50`, list `:71`, observations `:91` | `main.py:490`; `routes/metrics.py:37` | none | `services/node_metrics_store` | dag-metrics (3) | **BUILD-CORE-FIRST** — per-node latency/token/error aggregates |
| H44 | `/v1/eval-judge`: `{run_id}` `:75`, list `:160`, trigger `:259` | `main.py:494`; `routes/eval_judge.py:67` | partial — evaluator Binding on config (`AgentConfig.evaluator_binding`, consumed by server `main.py:_evaluator_binding`); `maistro/eval_workspace/` exists | `services/eval_judge` (rubric-scored internal agent), `eval_bootstrap` | eval-judge (2) | **BUILD-CORE-FIRST** — verdict store + trigger over `maistro.eval_workspace` |
| H45 | `/v1/optimizer`: `{dag}/run` `:64`, `{dag}/proposals` `:152`, proposals `:172`, accept/reject `:216/:221` | `main.py:497`; `routes/optimizer.py:50` | partial — candidate/promotion contract (#861, `optimizer_candidates` consumes core GraphTemplate authority) | `optimizer` (5-signal aggregator), `optimizer_candidates`, `optimizer_scope`, `hill_climber`, `ui_hill_climber`, `edit_lock`, `ui_auto_climb` | proposals (2), accept/reject (1) | **BUILD-CORE-FIRST** — signal aggregator + proposal store in core; routes are thin once it exists |
| H46 | `/v1/audit`: query `:123`, export `:198`, retention `:250`, entry `:268`, append `:298` | `main.py:504`; `routes/audit.py:34` | `maistro/persistence` (`pg_audit`, used by server user-model) | `services/audit_bridge`, `audit_query` | audit (2), export, retention | **MOVE** — durable audit read surface on the server |
| H47 | `/v1/quotas`: providers `:50`, outcomes `:62`, models `:100` | `main.py:505`; `routes/quotas.py:44` | `maistro.quota` | `services/provider_usage` | quotas (3) | **MOVE** |
| H48 | `/v1/referrals`: settle `:125`, reverse `:168`, balance `:204`, settlements `:220` | `main.py:508`; `routes/referrals.py:35` | partial — `maistro/referral/` (qualification only) | `services/referral_ledger` ("authoritative commercial ledger", #2723) | none seen | **DECIDE** — vs. S8 adoption settlements (#2725): one commercial ledger or two? (§8.8) |
| H49 | `/v1/rum`: ingest `:234` (manual body, byte cap), events `:287`, summary `:294`; OpenAPI contract pinned via `rum.ensure_openapi_contract(app)` (`main.py:513`) | `main.py:512`; `routes/rum.py:67` | none | `services/rum_store` (#1420 perceived-load telemetry) | rum/events (2) | **DECIDE** — keep as ops telemetry or retire with the old shell |
| H50 | `/v1/design`: projects `:170-:283`, skills `:315`, packs `:355`, systems `:373`, discovery `:422`, render `:444/:521`, consistency `:481` (optional mount) | `main.py:514` (`_include_optional_router`, prefix `/v1`); `routes/design.py:43` | **YES (package)** — `maistro-design` (imported by `services/brief_commit.py:77`) | `design_service`, `design_preview`, `design_render` | design (6 calls) | **MOVE** — mount the package-backed router on the server; note: hive is currently the only venv where it imports (Appendix A) |
| H51 | `/v1/evolution`: status `:20`, population `:46/:59`, champion `:75`, lineage `:91`, tournament `:105-:135`, seed `:155`, cycle `:167`, pack-promotions `:211/:217` (optional mount) | `main.py:515`; `routes/evolution.py:9` | **YES (package)** — `maistro-evolve`; `maistro/eval_workspace` adjacent | `services/evolution`, `evolution_graph`, `evolution_recovery`, `evolve_domain_store` | evolution (9 calls) | **DECIDE** — keep as package-backed surface on the server, or retire (owner call, §8.4) |
| H52 | `/v1/rsi`: status `:81`, models `:88`, test-profiles `:104`, runs `:128-:261`, reviews `:261/:383`, rlphd `:475`, stop `:248` (optional mount) | `main.py:516`; `routes/rsi.py:20` | **YES (package)** — `maistro-rsi` | `services/rsi`, `rsi_activation`, `rsi_container_dispatch`, `rsi_execution_policy` | rsi (9 calls) | **DECIDE** (pairs with H51, §8.4) |

### 2.3 Disposition tallies (route families)

| Disposition | maistro-server | hive-conductor | Total |
|---|---|---|---|
| KEEP (maistro-server canonical) | 20 | — | **20** |
| MOVE (core domain exists) | 1 (S9 completion) | 24 | **25** |
| BUILD-CORE-FIRST | — | 8 (H13, H19, H28, H33, H42, H43, H44, H45) | **8** |
| DELETE | 2 (S22, S23) | 7 (H1, H2, H15, H16, H18, H26, H36) | **9** |
| DECIDE | — | 12 | **12** |
| ADMIN-SURFACE | — | 1 (H30) | **1** |
| **Total families** | 23 | 52 | **75** |

---

## 3. What hive-conductor services actually do (the "wrong place" inventory)

### 3.0 Core partial-homes map (what `maistro-core` already holds at this tip)

| Core module | Contents (verified by directory listing + module docstrings) | Covers which hive surface |
|---|---|---|
| `maistro/users/` (`model/store/pg_store/sqlite_store`) | Canonical User + UserStore protocol (landed this branch, `71632d2769`/`dd06180b58`) | H3 auth, H32 profile |
| `maistro/goals/` (`store/pg_store/sqlite_store/authorization/wiring/reconciliation`) | Goal domain + authorized seam (`goal_reader`) | S19 (done), H26 |
| `maistro/workspaces/` (+`backlog/`, `campaigns`, `backlog_history`, `referral_attribution`) | Workspace, membership, backlog/campaigns domains | S16-S18, H17 |
| `maistro/sessions/` (`store/turns/search`) | Chat session/turn domain | H8 |
| `maistro/events/` (`bus/durable_log/outbox/envelope/consumer_cursor/handlers/invocations`) | Event bus + durable log + outbox | H20 (bus); auto-action rules NOT covered |
| `maistro/workshop/` (`model/runtime/registry/stores/pg_store/sqlite_store/importer/exporter/library_file`) | "Canonical Workshop composition models (#2861, epic #2860) — workspace templates, host-governed widget registry, composition runtime… data only… nothing here schedules, dispatches or authorizes" (`workshop/model.py:1-6`) | H24, H25 (models+runtime in core; the *durable layout authority* is still hive `services/home_layouts`) |
| `maistro/capabilities/approval_store.py` | "Durable approval request persistence for resumable human-in-the-loop execution" | H9, H34 |
| `maistro/capabilities/durable_hitl_approval.py` | "Admit approval-gated infra effects as durable waiting-human NodeRuns (#2405)" — restart-reconstructible, appears in `/v1/hitl` discovery | H9 |
| `maistro/capabilities/harness_manager.py` | Harness management capability | H35 |
| `maistro/decisions/` (`linear_ts/preference_store/routing/propensity/refit/nightly`) | Learned decision preferences (TS heads) + routing | H21 |
| `maistro/scheduling/` (`engine/cron/pg_store/store/model/admission`) | Durable schedule domain | H10 |
| `maistro/graph/` (`dag_registry/dag_validator/definitions/editing/durable_runs/executor/execution_state/events…`) | GraphTemplate registry + canonical run chain | H40, H41, H45 (promotion contract) |
| `maistro/eval_workspace/` (`service/store/pool/digest/model`) | Eval workspace domain | H44 (verdicts have a partial home here) |
| `maistro/interactions/` (`gateway/external_surface/model/store`) | External interaction gateway + invite seam (#2719) | H4, H22, S13 |
| `maistro/memory/` (+`user_model/`) | Memory store + user-model service | H31, S14 |
| `maistro/referral/` (`qualification.py` only) | Referral qualification | H48 (ledger is hive-only) |
| `maistro/persistence` (`pg_audit`) | Durable audit log | H46 |
| `maistro/credentials/`, `maistro/vault.py`, `maistro/providers/`, `maistro/skills/`, `maistro/agents/`, `maistro/quota/`, `maistro/branding/`, `maistro/personas/` | Domains behind straightforward MOVEs | H5, H7, H11, H12, H17, H32, H47 |
| `maistro/integrations/` (`coinswarm/home_assistant/ntfy/turing`) | Point integrations — **no MCP** | H28 has NO core home |
| `packages/maistro-workshop/` | **README-only skeleton** — no pyproject/src yet (this branch `b805e3fbef`) | intended future product-layer home; not a home today |

### 3.1 `services/attention.py` — Workspace Attention

Read-time projection over canonical owners (#1049, owner decision 2026-09-25 recorded in module docstring `attention.py:1-12`): human-paused NodeRuns from the durable run store, failed Runs behind the scoped inspection door, unread agent messages, pending optimizer proposals. Persists exactly one thing — a defer/dismiss preference per Workspace ("not a second Attention store", `attention.py:8-12`). **Core home: none** — the projection logic and dismiss prefs are hive-only; every source it reads is already canonical. → H19 `BUILD-CORE-FIRST` (a server read-model over the same four sources).

### 3.2 `services/dag_*` + runners — the DAG execution family

- `dag_run_store.py:1-10`: in-memory ring buffer of recent runs + node lifecycle events; "projection storage, not execution authority (#35)" — the free-text `status` is a display receipt reconciled against canonical Run state by `services.dag_run_inspection`.
- `dag_run_live.py`, `dag_run_time_travel.py`, `dag_recovery.py`, `registered_dag_recovery.py`, `stacked_run_decisions.py`: live event fan-out, time-travel/fork views, restart recovery — all over the same projection + canonical spine.
- `dag_execution_scope.py:1-5`: canonical request-scope admission — already core-wired (imports `maistro.projects.scope`, `maistro.workspaces.model`); a client-supplied workspace id is only a selection the `WorkspaceStore`/`ProjectScopeStore` verify.
- `canonical_dag_runner.py`, `graph_runner.py`, `legacy_dag_node.py`, `dag_agents.py`, `canvas_dag.py`, `execution_mode.py`: the actual DAG execution machinery; `optimizer_candidates.py:5-8` shows accepted proposals must flow through the canonical candidate/promotion contract (#861) rather than in-place mutation.
- **Core home: partial** — `maistro/graph/dag_registry.py` + `dag_validator.py` + `editing.py` + `durable_runs/` hold the template registry and the canonical run chain; the *execution semantics* of a multi-node DAG run (agent nodes, hunks, time-travel) are hive-only. → H40/H41 `MOVE` with a runner-semantics audit first (§7 Phase 7).

### 3.3 `services/optimizer*` (+`hill_climber`, `edit_lock`, `ui_auto_climb`, `ui_climb_vm`)

`optimizer.py:1-11`: 5-signal weighted aggregator — error_code 3.0, user_manual_edit 2.5, eval_judge_score 1.5, thumbs 1.0, latency/tokens 0.5 — reading `services.node_metrics_store` and `services.feedback_service`, emitting proposals. `optimizer_candidates.py:1-8`: an accepted proposal is a **candidate version applied only through the audited promotion contract** (#861) — deliberately a consumer of the canonical authority, "not a lifecycle owner" (this replaced an earlier bug where `auto_applied: N` mutated nothing). `edit_lock` gates auto-apply. **Core home: partial** — promotion contract in `maistro.graph`; the signal stores and aggregator have no core home. → H45 `BUILD-CORE-FIRST`.

### 3.4 `services/eval_judge.py` (+`eval_bootstrap`)

`eval_judge.py:1-11`: eval-judge as an **internal maistro agent** (explicitly not a Claude subagent): builds a rubric-scoring prompt, sends it through the governed model egress via the configured evaluator Binding, expects JSON `{score, rationale, topology_proposal}`. Verdicts persist in a hive verdict store with a manual trigger route. **Core home: partial** — the evaluator Binding is core config (`AgentConfig.evaluator_binding`, consumed by server `main.py:_evaluator_binding`); `maistro/eval_workspace/` is a natural home; the verdict store is hive-only. → H44 `BUILD-CORE-FIRST`.

### 3.5 `services/hitl_authorization.py`

`hitl_authorization.py:1-5`: resolves which canonical execution scopes a principal may inspect or settle for the HITL door, "from the same WorkspaceStore and ProjectScopeStore owned by the embedded maistro Container… deliberately owns no Run state." Pure authorization glue. **Core home: yes** — the stores are core; the routes (H9) belong on the server over `maistro/capabilities/approval_store.py` + `durable_hitl_approval.py`. → H9 `MOVE`.

### 3.6 `services/chat_gate.py`

`chat_gate.py:1-10`: the Warden boundary (#315) for Conductor chat/voice — wraps `routes.agents.scan_config` so "what counts as hostile cannot drift between surfaces", with an explicit refusal taxonomy (`flagged`, and every non-verdict outcome is a typed refusal — "a gate must never silently bypass"). **Core home: effectively yes** — Warden lives in the core Container (server wires `container.warden`); the gate is application glue to relocate with H8.

### 3.7 `services/chat_runs.py`

`chat_runs.py:1-7`: conversation-only chat/voice turns admitted as **canonical chat Runs** (#1037) — `wire_chat_admission` admits, `ChatAttemptExecutor` executes, the Container terminalizes; a turn that cannot be admitted is refused 503 *before* the model call (#1108, "an ungoverned answer is not a fallback"). Already core-seamed; only the routes are hive-side. → H8 `MOVE` (merge with S11).

### 3.8 `services/chat_completion.py` (+`brief_chat`, `brief_commit`, `brief_store`)

`chat_completion.py:1-4`: the legacy "PM Fleet" chat completion — "real PM agent with real tools" (pre-Conduit agent loop with stored credentials). Superseded by the server's Conduit/`ConductorAgent` door. The `brief_*` trio is the Goal-intake pipeline: `brief_commit` carries crash recovery for interrupted Goal+brief write pairs (#1823, wired into hive lifespan `main.py:~270-285`) and imports `maistro_design.brief` (`brief_commit.py:77` — the import that makes hive un-importable in the root venv). **Core home: none** for the brief domain. → part of H13 `BUILD-CORE-FIRST`; `chat_completion` itself retires.

### 3.9 `services/home_layouts.py` (+`home_projections.py`, `home_eisenhower.py`)

`home_layouts.py:1-12`: durable, revision-checked, authority-split Workspace Home layout (#1048), generalized into the shared persistent adaptive composition runtime for Home *and* Projects (#2554) — "one durable store, one lock, one revision contract"; regions carry *references* (`(resource_type, resource_id)`) to canonical resources, never copies. Writes go through `PersistedStore` queued writes (`home_layouts.py:40`). `home_projections` renders widget data; `home_eisenhower` computes the priorities board. **Core home: partial** — `maistro/workshop/` already holds the composition models + runtime + registries + pg/sqlite stores (#2861/#2860, "data only… composition remains presentation over [the Run chain]", `workshop/model.py:1-6`); the *durable layout authority* still lives hive-side (and carries 5 of the 40 live Pyright errors in this worktree, Appendix B). → H24/H25 `MOVE` — finish the authority migration into `maistro.workshop`, then route over it.

### 3.10 `services/composition_modules.py` (+`project_composition.py`, `worksurface_views.py`)

`composition_modules.py:1-7`: the shared renderer's **identity authority** for first-party modules — every widget instance names `module@version` + representation + typed config; unknown module/version "fails closed (`ModuleUnavailable`)" so the renderer shows an honest "not available" instead of guessing. **Core home: partial** — `maistro/workshop/registry.py`. → H25 `MOVE`.

### 3.11 `services/workshop_events.py` (+`services/workshop_stream.py`)

`workshop_events.py:1-10`: Workshop Event Bus + declarative Kanban auto-actions (Slice 2G, ADR-121626-c306 / SPEC-121626-52fd): opt-in `WorkshopAutoAction` rules per Workspace (`backlog_status_changed`, `gate_resolved`, `run_paused`) driving `spawn_builders_dag`, `salvage_worktree`, `wake_workspace_agent` — checking Sentinel `APPROVAL_REQUIRED_EFFECTS` before protected actions and `maistro.builders.context.check_admission_holds` before admitting Builders Runs (recording `dependency_blocked`/`external_pr_overlap`/`surface_overlap` holds). Also cross-lane CI triage, quota pacing, library governance. `workshop_stream.py:1-6`: the unified `subscribe_runs` SSE projection — "strictly from local canonical services… ZERO outbound network calls", allowlisted typed events. **Core home: partial** — `maistro/events/` (bus/outbox/durable_log) exists; the auto-action rules engine and admission-hold integration are hive-only. → H20 `MOVE` (stream projection) with `BUILD-CORE-FIRST` sub-scope (rules engine).

### 3.12 `services/settings_store.py`

`settings_store.py:1-8`: durable Conductor settings (SPEC/ADR-082926-0b72) — `stores.settings` used to be a module-level model "that nothing wrote anywhere"; four surfaces returned 200 and every write was discarded at restart (#334). Because `PersistedStore.put` only enqueues a closure whose exceptions the writer loop swallows (#1238/#1179), **a write here is acknowledged only after it has been read back from the authoritative store and compared** (`settings_store.py:8-12`). `SettingsRecordStore` protocol with `Ephemeral` and `Persisted` implementations (`settings_store.py:111-:197`); `SettingsPersistenceError` (`:64`) is translated once to 503 for every caller (`main.py:389-397`). **Core home: none** — core config is env-driven only. → H33 `BUILD-CORE-FIRST` (durable settings record + read-back ack contract + 503 semantics, in core, then server routes).

### 3.13 `services/capabilities_wiring.py`

`capabilities_wiring.py:1-6`: registers app-supplied capability providers onto the core `Container`'s slots ("the core Container ships the canonical slots + dependency-free baselines (the approval inbox)"), adds the host-health monitor behind an httpx seam, and applies operator activation from `SettingsModel.capabilities` — "deliberately resilient: bad config or settings must never crash startup." **Core home: yes** — this is glue around `maistro.capabilities`. → H34 `MOVE`.


---

## 4. Middleware and cross-cutting differences

Both apps wire the same `maistro-core` primitives where they exist (`VersionNegotiationMiddleware`, `RequestIDMiddleware`, outbound policy). The differences are the security seams.

| Concern | maistro-server (`main.py:969-1112`) | hive-conductor (`main.py:332-399`) | Consolidation action |
|---|---|---|---|
| CORS | `CORSMiddleware`, explicit method list (GET/POST/PUT/PATCH/DELETE), **named** allow-headers: `Authorization`, `Content-Type`, `X-Request-ID`, `Idempotency-Key`, workspace-scope headers, CSRF header, external-interaction headers; exposes `X-Maistro-Run-Id`/`X-Request-ID`/`Retry-After` | `CORSMiddleware` with `allow_methods=["*"]`, `allow_headers=["*"]`, exposes request-id only (`main.py:338-352`) | Keep the server's explicit list; add anything the SPA provably needs |
| Authentication | Per-route `Principal` dependency over API-key bearer (fail-closed key→principal identity, #843/#1095, `api/auth.py`); cookie sessions via S9 stub + CSRF gate | `AuthMiddleware` (`middleware/auth.py:182`) gates every `/v1/` path: session cookie **and** bearer, public-prefix list (`:95`), pre-setup exemptions (`:88`), OAuth public routes (`:107`), origin checks (`origin_allowed :147`); transport safety asserted at startup (`main.py:~250`, #369 — fail the process on insecure cookie transport) | **MOVE the middleware pattern**: server gains an auth middleware wrapping S9 once sessions are durable; keep the bearer path; port the transport-safety assert |
| CSRF | Cookie-riding mutating requests must carry `X-Maistro-Request` (`api/auth.py:52-68`, ADR-077, ports ADR-070426-e9da); header allow-listed in CORS | No `csrf` references found in `middleware/` or `routes/auth.py` (grep) — enforcement location **UNVERIFIED** (Appendix A) | Server already owns the contract; nothing to port except verification |
| Privilege | none | `PrivilegeMiddleware` (`middleware/privilege.py:15`) — empty policy table, pass-through seam installed so the first restriction is a table entry, not a rewiring (#63) | **MOVE the seam** (cheap, and the owner's admin-surface families will want it) |
| Rate limit | `RateLimitMiddleware` (`api/rate_limit.py:88`) | none found | none |
| Payload size | `PayloadSizeLimitMiddleware` (`api/middleware.py:37`) | none (only the RUM ingest does a manual byte cap, `routes/rum.py` ingest path) | none |
| Request id / logging | `RequestIDMiddleware` (core) + JSON error envelopes carry it | `RequestIDMiddleware` + `RequestLogMiddleware` (`middleware/request_log.py:27`, sanitized query/user logging, #1063 id-on-500 contract) | Port `RequestLogMiddleware` if ops wants request logs; the 500-carries-id behavior differs (see below) — pick one |
| Version negotiation | core `VersionNegotiationMiddleware`; skips `/health /metrics /docs /redoc /openapi.json /a2a` | same middleware; skips `/health /docs /redoc /openapi.json` (`main.py:376-385`) | Unify skip list on the server's |
| Security headers | `SecurityHeadersMiddleware` (`api/middleware.py:134`), added last so even 413/429/406 carry them | `SecurityHeadersMiddleware` (`middleware/security_headers.py:93`) with **enforced CSP** (`:71`; drove vendored docs #1425 and the Vite `assetsInlineLimit` font carve-out in `vite.config.ts`) | **Port the CSP** to the server when the SPA moves — the SPA is built against it |
| Settings persistence 503 | none (no settings routes) | `SettingsPersistenceError` → 503 handler registered app-wide (`main.py:389-397`) | Moves with H33 (§3.12) |
| Unhandled exceptions | JSON `ErrorResponse` envelope with request id (`main.py:~1100-1112`) | PlainText 500 + request-id header (`main.py:~310-330`) | Keep the server envelope |
| Startup validation | Fail-fast: API-key identity, webhook secrets, `ROUTER_API_KEY` (`_validate_startup`, `main.py:~124-200`); deterministic `StartupPhase` exposed at `/health/startup` | Fail-fast on insecure session transport (#369); durable foundation start; default-settings apply; roster re-materialization (#840); brief-commit crash recovery (#1823); scheduler / memory-decay / evolution / design services started with logged degradation | Merge: server keeps its validations and **absorbs whichever lifespan services survive §8 rulings** |
| Degraded optional routers | n/a (no optional routers) | `_include_optional_router` (`main.py:64-102`): failure recorded on `app.state.optional_routers`, audited; OpenAPI dump refuses degraded apps (`scripts/dump-hive-openapi.py` docstring) | Port the pattern if optional package surfaces (design/evolution/rsi) move to the server |
| SPA static serving | none | catch-all fallback serving `frontend/dist` with traversal containment (`main.py:519-564`) | Moves with the frontend (Phase 9) |

**Hive has, server lacks:** cookie-session `AuthMiddleware`, `PrivilegeMiddleware` seam, enforced CSP, request logging, the settings-503 contract, the optional-router degradation contract, SPA fallback, and six lifespan background services.
**Server has, hive lacks:** rate limiting, payload-size cap, API-key principal-identity fail-fast, structured error envelope, deterministic startup phases, the task queue (recovery/lease/attempts #232/#2677), the Canvas job runner, and the OpenAI-compatible door.

---

## 5. The frontend contract

### 5.1 How `types.gen.ts` is generated

- `packages/hive-conductor/frontend/package.json:14`: `"gen:api": "openapi-typescript openapi.json -o src/api/types.gen.ts"`.
- `openapi.json` is produced by `scripts/dump-hive-openapi.py`, which **imports the hive-conductor app** (`BACKEND = …/hive-conductor/backend`, docstring: "Write the hive-conductor backend's OpenAPI document, byte-for-byte reproducible (#1048)"). It refuses to dump a degraded app (optional-router failures recorded on `app.state.optional_routers`), and CI regenerates both and fails on any diff.
- `src/api/types.gen.ts:1-3`: "This file was auto-generated by openapi-typescript. Do not make direct changes."

So **the SPA's entire type vocabulary describes the backend being retired.** First consolidation move for the contract: point the dump script at the maistro-server app (using `maistro_server.api.route_table.iter_effective_routes` — `api/route_table.py:1-40` exists precisely because `app.routes` needs flattening under lazy inclusion), regenerate, and let the drift gate police the new source.

### 5.2 `src/lib/*.ts` classification (46 modules)

| Class | Files | Fate |
|---|---|---|
| REST client base | `api.ts` (`API_BASE = ""`, same-origin; `ApiError` w/ human-safe copy, `api.ts:1-40`) | Keep pattern; retarget at server |
| REST wrappers (fetch via shared client; heaviest direct-fetch users: `evolution.ts` 6, `rsi.ts` 5, `attention.ts` 4, `interactions.ts` 3, `setup.ts` 2, `rum.ts` 2, `profile.ts` 2, `chatSessions.ts` 2) | `attention.ts`, `chatSessions.ts`, `composition.ts`, `containers.ts`, `credentials.ts`, `dagRuns.ts`, `decisionRouting.ts`, `evolution.ts`, `githubWorksurface.ts`, `goalInspection.ts`, `home.ts`, `interactions.ts`, `profile.ts`, `projects.ts`, `rsi.ts`, `rum.ts`, `setup.ts`, … | Replaced/regenerated by the types.gen flow; per-family edits only where dispositions change paths (H15→S17, H26→S19, H18→S20) |
| SSE / stream client | `workshopStream.ts` — binds `GET /v1/workspaces/{ws}/stream` (SSE), `/v1/dag-runs/{id}/evidence`, `/v1/hitl/{run}/{node}/answer`, `/v1/dag-runs/{id}/cancel` (`workshopStream.ts:1-8`) | **Keep the client pattern**; retarget paths per H20/H41/H9 |
| WebSocket | `dagTypes.ts` (uses `/v1/ws/dags/{id}/run`, H36) | Dies or retargets with the DAG decision |
| Not network (UI state / schemas) | `frames.ts` (Layer-2 shell layout registry: `chrome-tabs`/`calm-sidebar`/`bottom-tabs`, localStorage), `rumSchema.ts`, `debug.ts`, `uiState.ts`, `ids.ts`, `shellNav.ts`, `viewTemplates.ts`, `widgetModes.ts`, … | Unaffected by the backend move |

### 5.3 Dev proxy

`vite.config.ts` proxies `/v1` **and** `/health` → `http://localhost:8101` (the hive backend). After the move both point at maistro-server; `/health` keeps its own proxy entry only if the SPA probes it directly.

### 5.4 Pages that break under §2 dispositions

23 pages in `src/pages/` (Approvals, Attention, AuditLog, Backlog, CLI, Capabilities, Chat, Containers, Credentials, DagBuilder, DagRuns, Evolution, Goals, Home, Login, Memory, Profile, ProjectHost, Quotas, RSI, Schedules, Settings, Setup). The forced changes:

| Page | Why it breaks | What must land first |
|---|---|---|
| `Backlog.tsx` | calls flat `/v1/backlog*` (H15 DELETE) | S17 repoint (workspace-scoped paths + shapes) |
| `Goals.tsx` | calls hive inspection `/v1/workspaces/{ws}/goals` (H26 DELETE) | S19 already live; confirm `GoalInspectionView` fields the page uses (§8.13) |
| `ProjectHost.tsx` | calls hive `workspace_projects` incl. `/lineage` (H18 DELETE) | S20 + port the lineage read |
| `DagBuilder.tsx`, `DagRuns.tsx` | H40/H41/H42/H43/H44/H45 — the whole signal stack | Core builds (§7 Phase 7) — pages stay on hive until the core lands, then cut over in one release |
| `Chat.tsx` | H8 merged into S11 door | Phase 4 |
| `Login.tsx` + every authed call | H3 → S9 parity | Phase 1 (blocks everything) |
| `Home.tsx`, `Approvals.tsx`, `Attention.tsx`, `Settings.tsx`, `Profile.tsx` | MOVE/BUILD families H24/H9/H19/H33/H32 | Phases 3-5 |
| `Evolution.tsx`, `RSI.tsx`, `Containers.tsx`, `CLI.tsx`, `Setup.tsx` | DECIDE/ADMIN families | §8 rulings |

Dead/deliberate callers worth cleaning during the move: `/v1/creative-briefs` is *probed as intentionally absent* (`src/packages/canvas/DesignStudio.tsx:295-394`, "its absence is the honest disabled cause", #774/#988/#286); `/v1/dashboard/demos` survives only as a comment/type (`src/api/entities.ts:37`); `/v1/messages` appears in the generated types with **no live caller** in `lib/pages` (grep excluding `types.gen.ts`) — legacy of the retired `routes.messages` (#1049 merge note, hive `main.py:499-500`).

---

## 6. Blast radius of the frontend move

`grep -rl "hive-conductor/frontend"` across `.github/workflows/*.yml`, `tests/`, `scripts/`, `Dockerfile*`, `Makefile`, `packages/maistro-bootstrap/` → **28 files** (references counted per file):

| Group | Files (refs) |
|---|---|
| CI workflows | `.github/workflows/ci.yml` (5), `security.yml` (5), `release.yml` (3), `mutation.yml` (2) |
| Check/gate scripts | `scripts/check-build-context.py` (5), `scripts/js_dependency_gate.py` (4), `scripts/dump-hive-openapi.py` (2), `scripts/check-m3e-conformance-exit.py` (2), `scripts/check-frontend-api-routes.py` (1), `scripts/check-frontend-accessibility.py` (1), `scripts/check-frontend-no-bee-theme.py` (1), `scripts/verify-monorepo-layout.sh` (1) |
| Deployment | `packages/maistro-bootstrap/src/maistro_bootstrap/resolver.py` (1) |
| Tests | `tests/test_check_workspace_retirement.py` (7), `test_check_build_context.py` (6), `test_check_required_checks.py` (5), `test_check_frontend_typed_client.py` (5), `test_mutation_targets.py` (4), `test_js_dependency_gate.py` (3), `test_check_m3e_conformance_exit.py` (2), `test_check_license_inventory.py` (2), `test_check_frontend_no_bee_theme.py` (2), `test_autonomous_merge_review_regressions.py` (2), `test_unit_suite_execution_partition.py` (1), `test_devskim_scan_scope.py` (1), `test_check_autonomous_merge.py` (1) |
| Fixtures | `tests/fixtures/guarddog/README.md` (1) |

Notes: the Dockerfiles matched via CI/build-context scripts rather than literal path references in the two Dockerfiles grepped directly; `Makefile` had no hits. The gates that will go **red** if the path moves without them: `check-frontend-api-routes.py` (every SPA path must be a registered backend route — its docstring documents the ToolsLab 404 incident, #295), `check-frontend-typed-client` (its test), `check_build_context`, required-checks, and mutation targets. This is the fixed cost of Phase 9/10: ~28 file-touches plus fixture updates, most of them mechanical once the new path is chosen.

---

## 7. Consolidation plan — revised (dependency-ordered)

Ordering rule: **core domain → server route → frontend repoint → delete hive family.** The SPA stays served by hive until its phase's parity gates pass; nothing repoints "big bang".

| Phase | Prerequisite core module | Server routes landed | Frontend change | Hive deletion |
|---|---|---|---|---|
| **0. Survivor hygiene** | none | Delete S22 double-prefix (`chat_completions.py:73`/`models.py:15` router prefixes vs `main.py:1142-1143`) and S23 legacy root mounts (`main.py:1166-1174`) so the OpenAPI document has exactly one path per operation | none | none |
| **1. Identity** | `maistro.users` ✅ (this branch) | S9 → full H3 parity: register, registration policy + invitations, permissions admin, OAuth start/link/callback/convert, durable session store, elevate; port transport-safety assert (#369) + CSRF (exists, `api/auth.py:52-68`) | none (SPA still on hive) | none yet |
| **2. Contract repoint** | — (depends on P0/P1 shape) | Port `dump-hive-openapi` to the server app (via `iter_effective_routes`); regenerate `types.gen.ts`; drift gate now polices server schema | regenerated client committed; proxy still hive | none |
| **3. Straight MOVEs** | existing core stores | H5 credentials, H7 providers (minus Entra ruling §8.6), H10 schedules, H11 skills, H12 agents, H17 workspaces extras, H21 decision-routing, H31 memory, H32 profile, H34 capabilities, H35 harness, H46 audit, H47 quotas; port AuthMiddleware/Privilege/RequestLog/CSP + optional-router degradation | per-family lib wrapper retargets as each lands | per-family |
| **4. Chat + HITL + interactions** | `maistro.sessions`, approval stores, Warden | H8 (merged with S11 door, one chat surface + SSE), H9 HITL over `approval_store`/`durable_hitl_approval`, H4 + H22 folded into S13 | Chat/Approvals/interaction wrappers | H8/H9/H4/H22 |
| **5. Workshop composition + projections** | **BUILD-CORE-FIRST:** finish `maistro.workshop` durable authority (H24/H25); attention read-model (H19); auto-action rules (H20 sub-scope) | H24, H25, H19, H20 over the core runtime | Home/ProjectHost/Attention wrappers | H24/H25/H19/H20 |
| **6. Settings** | **BUILD-CORE-FIRST:** durable `SettingsRecord` + read-back ack in core (§3.12) | H33 + the 503 handler | `Settings.tsx` (5 `/settings/models` calls) | H33 |
| **7. DAG + signals** | **BUILD-CORE-FIRST:** runner-semantics audit → template CRUD over `maistro.graph` (H40); fold inspection into S6 (H41); then core lanes for thumbs (H42), node metrics (H43), eval-judge verdicts over `maistro.eval_workspace` (H44), optimizer signals (H45) | H40/H41 after the audit; H42-H45 as their core lanes land | `DagBuilder`/`DagRuns` cut over in **one release** (they stay on hive until this phase) | H36-H45 |
| **8. Owner rulings** | per §8 | converts each DECIDE family to KEEP/MOVE/BUILD/DELETE | page kept or removed | per ruling |
| **9. Frontend move** | all above | server serves the SPA (port the CSP + static fallback `main.py:519-564` pattern); vite proxy → server | **the move**: proxy flip, lib retargets (§5.4 table), update all 28 blast-radius files (§6) | frontend path refs leave the retirement ledger one gate at a time |
| **10. Delete hive backend** | everything | — | — | backend + service deletion under the shrink-only ledger (`WORKSPACE-RETIREMENT-DELETE-MAP.md`, SPEC-121926-8713 gate pattern); the 40 deferred Pyright errors in `services/` die with their files |

**Where the old plan was wrong** (WORKSPACE-CUTOVER-PLAN.md + its successors, written before §2-§6 were known):

1. **Parity direction inverted.** It treated hive's route table as the target for workspace/projects/backlog/campaigns/goals parity — but S16-S20 already exist canonically on the server (nested-mounted, live in the introspected table). Those families are repoint-and-delete, not build-on-hive.
2. **"Move DAGs" is not a route transplant.** The DAG *template* registry exists in core (`maistro/graph/dag_registry.py`), but the signal stack — node metrics, eval-judge verdicts, thumbs outcomes, optimizer aggregation — has **no core domain**. Four families are BUILD-CORE-FIRST; moving the routes first would have re-created the exact "wrong place" the owner flagged.
3. **The typed-client pipeline was assumed portable; it isn't.** `types.gen.ts` is generated from the hive app by a script that imports `main` and refuses degraded apps — repointing it is its own phase (P2) with its own gate, not a step inside "move the frontend".
4. **Identity was a hidden blocker.** The plan predates `maistro.users` (landed `71632d2769`/`dd06180b58`); every authed page depended on hive's foundation store. P1 is now unblocked and blocks everything else.
5. **Survivor debt unbudgeted.** The legacy root mounts (`main.py:1166-1174`) and the `/v1/v1/*` double-prefix would have poisoned the regenerated contract had the OpenAPI repoint happened before P0.
6. **Blast radius unbudgeted.** 28 files across CI/gates/tests (§6) — the old plan priced the frontend move as a package move, not a repo-wide surgery.
7. **Page-shape assumptions were already void.** The plan's own header concedes Project-first composition (ADR-120326-b51e) superseded its navigation model; Home/Attention/composition are projections and runtimes that need core homes (P5), not pages to transplant.

---

## 8. Open questions for the owner

1. **Onboarding wizard (H14 `/v1/projects`):** rebuild over `maistro.projects` scope on the server, or retire? Trade-off: a second "project" concept (intake wizard vs. scope) is exactly the kind of collision this consolidation exists to end — but the wizard is the only repo-scan→deploy intake path.
2. **Evolution + RSI (H51/H52):** keep as package-backed surfaces on the server (`maistro-evolve`, `maistro-rsi`) or retire with the old shell? Trade-off: research capability vs. 18 frontend call sites and two lifespan cadences to maintain.
3. **Design (H50):** server mounts the `maistro-design` router — accepted? Trade-off: requires fixing the root-venv dependency gap that currently makes hive the only importable home (Appendix A).
4. **Containers (H30):** keep as ADMIN-SURFACE on the server or move to a separate ops panel? Trade-off: docker control inside the product API vs. shrink of the product contract.
5. **Setup/install (H6, H37, H38):** rebuild onboarding on `maistro.users`, or port as-is? Trade-off: cleaner identity story vs. re-testing first-run flows.
6. **Providers (H7):** do the Entra entitlement/JIT/OAuth legs survive? Trade-off: enterprise SSO value vs. three hive-only services (`entra_*`) with no core home.
7. **GitHub worksurface (H27):** build a core domain or retire the page? Trade-off: project-GitHub binding is product-visible (5 call sites) but has no core seam.
8. **Commercial ledger (H48 vs S8):** one ledger (fold referrals into adoption settlements) or two? Trade-off: `maistro/referral/` is qualification-only today; two ledgers mean two reversal paths.
9. **RUM (H49):** keep perceived-load telemetry as an ops surface, or retire with the old shell? Trade-off: signal value vs. a hand-parsed ingest route.
10. **CLI bridge (H29) + widgets (H39):** keep, or drop the pages and let the CLI/tools hit the server API directly? Trade-off: page UX vs. surface area.
11. **Attention + auto-actions (H19/H20):** are these core domains (`maistro.workshop`) or legitimate server-side projections that never go lower? This decides one BUILD-CORE-FIRST lane's size.
12. **Goal read shape (H26):** does the SPA need `GoalInspectionView` beyond S19's `GoalResponse`? Trade-off: port a read model vs. extend S19 responses.
13. **Hive lifespan services** (scheduler, memory decay, evolution cadence, design preview/render, roster materialization, brief-commit recovery): which become server-lifespan responsibilities, and which become external workers (the `maistro-canvas-worker` pattern)? Trade-off: process count vs. failure isolation in the survivor.

---

## Appendix A — UNVERIFIED / evidence limits

- **hive route table is decorator-level, not machine-introspected:** importing `main` fails in the root venv — `ModuleNotFoundError: No module named 'maistro_design'` at `services/brief_commit.py:77` (traceback captured this session). The 52-family inventory above is complete at the `routes/*.py` decorator + `main.py` mount level; a handful of multi-line decorator paths (e.g. `routes/composition.py:1027-:1184`) were read as path families, not individually.
- Three of five `api/interactions.py` handlers (`:312`, `:346`, `:381`) had their mounted paths not individually confirmed in the 207-route introspection (the external settle/view pair was confirmed); treat their exact paths as UNVERIFIED until the P2 OpenAPI repoint prints them.
- Frontend "no caller" verdicts (H11, H39, H48) are based on a top-100 frequency cut of path literals excluding `types.gen.ts`; rare callers below the cut may exist.
- Hive CSRF enforcement location: no `csrf` hits in `middleware/auth.py` or `routes/auth.py`; either absent or enforced elsewhere — UNVERIFIED. The server contract (`api/auth.py:52-68`) is the target regardless.
- `packages/maistro-workshop/` currently contains only `README.md` at the paths listed (no `pyproject.toml`/`src/` found) — treat as skeleton.

## Appendix B — live diagnostics in retiring code (recorded, not actioned)

40 Pyright errors across `services/interactions.py` (18), `identity_health.py` (5), `home_projections.py` (6), `home_layouts.py` (5), `home_eisenhower.py` (6) were confirmed present via live LSP probe during this audit and **deferred** (session-only dispositions; commit `fe91d27263` already excludes this backend from pi-lens). They are real, they are in files Phase 10 deletes or rewrites, and they belong to the consolidation lane — not to a read-only audit.

---

*Evidence gathered 2026-12-20 at worktree tip `dd06180b58`. Route counts re-derivable: `uv run --frozen --no-sync python -c "from maistro_server.main import app; from maistro_server.api.route_table import iter_effective_routes; print(len({getattr(r,'path','') for r in iter_effective_routes(app.routes)}))"`.*

### 2.4 Complete mounted-path enumeration — maistro-server (live introspection, 207 routes)

Generated directly from `maistro_server.main.app` via `iter_effective_routes` at this tip (output appended verbatim below; this is the authoritative surface the OpenAPI repoint in Phase 2 will publish). `(path, methods)` pairs, sorted. Rows appearing both under `/v1/…` and unversioned are the Phase 0 deletions (S23); `/v1/v1/*` rows are S22.

```text
207 routes
 
GET /a2a/tasks/by-idempotency-key/{idempotency_key}
POST /a2a/tasks/create
GET,HEAD /docs
GET,HEAD /docs/oauth2-redirect
GET /health
GET /health/live
GET /health/ready
GET /health/startup
GET /health/version
GET /metrics
GET,HEAD /openapi.json
GET,HEAD /redoc
GET /runs/{run_id}
POST /runs/{run_id}/cancel
GET /runs/{run_id}/node-runs
GET /tasks
POST /tasks
DELETE /tasks/{task_id}
GET /tasks/{task_id}
GET /tasks/{task_id}/result
GET /user-model
POST /user-model/recall
DELETE /user-model/{lineage_id}
POST /user-model/{lineage_id}/correct
GET /user-model/{lineage_id}/history
POST /user-model/{lineage_id}/mark-private
POST /v1/admin/strikes/{target_user_id}/enable
POST /v1/admin/strikes/{target_user_id}/remove
POST /v1/admin/strikes/{target_user_id}/unlock
GET /v1/adoption/receipts/{receipt_token}
POST /v1/adoption/receipts/{receipt_token}/decision
GET /v1/adoption/receipts/{receipt_token}/offer
POST /v1/adoption/settlements
POST /v1/auth/elevate
POST /v1/auth/login
POST /v1/auth/logout
GET /v1/auth/whoami
GET /v1/catalog/{org_id}/extensions
GET /v1/catalog/{org_id}/extensions/{extension_name}
GET /v1/catalog/{org_id}/extensions/{extension_name}/versions/{version}
POST /v1/chat/completions
GET /v1/extensions/active
POST /v1/extensions/disable
POST /v1/extensions/expired-authorizations
GET /v1/extensions/health
GET /v1/extensions/health/{extension_id}
POST /v1/extensions/health/{extension_id}/operator
POST /v1/extensions/inspections
GET /v1/extensions/installations/{install_id}
POST /v1/extensions/installations/{install_id}/authorization
POST /v1/extensions/installations/{install_id}/installation
POST /v1/extensions/installations/{install_id}/pin
POST /v1/extensions/installations/{install_id}/remove
POST /v1/extensions/installations/{install_id}/resume
GET /v1/extensions/installations/{install_id}/transitions
POST /v1/extensions/installations/{install_id}/unpin
GET /v1/extensions/policy/orgs/{org_id}
PUT /v1/extensions/policy/orgs/{org_id}
GET /v1/extensions/policy/orgs/{org_id}/audit
GET /v1/extensions/policy/orgs/{org_id}/workspaces/{workspace_id}
PUT /v1/extensions/policy/orgs/{org_id}/workspaces/{workspace_id}
POST /v1/extensions/policy/orgs/{org_id}/workspaces/{workspace_id}/decisions
POST /v1/extensions/rollback
GET /v1/extensions/state
PUT /v1/extensions/state
GET /v1/extensions/telemetry/export
GET /v1/extensions/usage
POST /v1/interactions/external/settle
GET /v1/interactions/external/view
GET /v1/models
GET /v1/runs/{run_id}
POST /v1/runs/{run_id}/cancel
GET /v1/runs/{run_id}/node-runs
GET /v1/tasks
POST /v1/tasks
DELETE /v1/tasks/{task_id}
GET /v1/tasks/{task_id}
GET /v1/tasks/{task_id}/result
GET /v1/user-model
POST /v1/user-model/recall
DELETE /v1/user-model/{lineage_id}
POST /v1/user-model/{lineage_id}/correct
GET /v1/user-model/{lineage_id}/history
POST /v1/user-model/{lineage_id}/mark-private
POST /v1/v1/chat/completions
GET /v1/v1/models
POST /v1/webhooks/ci
POST /v1/webhooks/github
GET /v1/workspaces
POST /v1/workspaces
DELETE /v1/workspaces/{workspace_id}
GET /v1/workspaces/{workspace_id}
PATCH /v1/workspaces/{workspace_id}
GET /v1/workspaces/{workspace_id}/backlog
POST /v1/workspaces/{workspace_id}/backlog
GET /v1/workspaces/{workspace_id}/backlog/{item_id}
PATCH /v1/workspaces/{workspace_id}/backlog/{item_id}
GET /v1/workspaces/{workspace_id}/backlog/{item_id}/children
GET /v1/workspaces/{workspace_id}/backlog/{item_id}/claim
POST /v1/workspaces/{workspace_id}/backlog/{item_id}/claim
POST /v1/workspaces/{workspace_id}/backlog/{item_id}/claim/release
POST /v1/workspaces/{workspace_id}/backlog/{item_id}/claim/renew
GET /v1/workspaces/{workspace_id}/backlog/{item_id}/dependencies
DELETE /v1/workspaces/{workspace_id}/backlog/{item_id}/dependencies/{depends_on_item_id}
PUT /v1/workspaces/{workspace_id}/backlog/{item_id}/dependencies/{depends_on_item_id}
GET /v1/workspaces/{workspace_id}/backlog/{item_id}/dependents
GET /v1/workspaces/{workspace_id}/backlog/{item_id}/history
PUT /v1/workspaces/{workspace_id}/backlog/{item_id}/parent
GET /v1/workspaces/{workspace_id}/campaigns
POST /v1/workspaces/{workspace_id}/campaigns
GET /v1/workspaces/{workspace_id}/campaigns/{campaign_id}
GET /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/audit
GET /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/controls
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/controls
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/controls/{control_id}/clear
GET /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/items
PUT /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/items/{item_id}
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/items/{item_id}/park
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/parks/{park_id}/unpark
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/policy
POST /v1/workspaces/{workspace_id}/campaigns/{campaign_id}/usage
GET /v1/workspaces/{workspace_id}/goals
POST /v1/workspaces/{workspace_id}/goals
GET /v1/workspaces/{workspace_id}/goals/{goal_id}
POST /v1/workspaces/{workspace_id}/goals/{goal_id}/agent
GET /v1/workspaces/{workspace_id}/goals/{goal_id}/revisions
POST /v1/workspaces/{workspace_id}/goals/{goal_id}/revisions
GET /v1/workspaces/{workspace_id}/goals/{goal_id}/transitions
POST /v1/workspaces/{workspace_id}/goals/{goal_id}/transitions
GET /v1/workspaces/{workspace_id}/invites
POST /v1/workspaces/{workspace_id}/invites
DELETE /v1/workspaces/{workspace_id}/invites/{invite_id}
GET /v1/workspaces/{workspace_id}/members
DELETE /v1/workspaces/{workspace_id}/members/{user_id}
PUT /v1/workspaces/{workspace_id}/members/{user_id}
POST /v1/workspaces/{workspace_id}/projects
GET /v1/workspaces/{workspace_id}/projects/root
DELETE /v1/workspaces/{workspace_id}/projects/{project_id}
GET /v1/workspaces/{workspace_id}/projects/{project_id}
PATCH /v1/workspaces/{workspace_id}/projects/{project_id}
GET /v1/workspaces/{workspace_id}/projects/{project_id}/children
PUT /v1/workspaces/{workspace_id}/projects/{project_id}/defaults
GET /v1/workspaces/{workspace_id}/projects/{project_id}/memberships
POST /v1/workspaces/{workspace_id}/projects/{project_id}/memberships
DELETE /v1/workspaces/{workspace_id}/projects/{project_id}/memberships/{principal_id}
PATCH /v1/workspaces/{workspace_id}/projects/{project_id}/parent
GET /v2/canvas/assets
GET /v2/canvas/blobs/{blob_id}
GET /v2/canvas/designs
POST /v2/canvas/designs
DELETE /v2/canvas/designs/{design_id}
GET /v2/canvas/designs/{design_id}
PUT /v2/canvas/designs/{design_id}
GET /v2/canvas/designs/{design_id}/export/{format}
GET /v2/canvas/designs/{design_id}/exports
GET /v2/canvas/designs/{design_id}/exports/{export_id}
POST /v2/canvas/designs/{design_id}/publish
POST /webhooks/ci
POST /webhooks/github
GET /workspaces
POST /workspaces
DELETE /workspaces/{workspace_id}
GET /workspaces/{workspace_id}
PATCH /workspaces/{workspace_id}
GET /workspaces/{workspace_id}/backlog
POST /workspaces/{workspace_id}/backlog
GET /workspaces/{workspace_id}/backlog/{item_id}
PATCH /workspaces/{workspace_id}/backlog/{item_id}
GET /workspaces/{workspace_id}/backlog/{item_id}/children
GET /workspaces/{workspace_id}/backlog/{item_id}/claim
POST /workspaces/{workspace_id}/backlog/{item_id}/claim
POST /workspaces/{workspace_id}/backlog/{item_id}/claim/release
POST /workspaces/{workspace_id}/backlog/{item_id}/claim/renew
GET /workspaces/{workspace_id}/backlog/{item_id}/dependencies
DELETE /workspaces/{workspace_id}/backlog/{item_id}/dependencies/{depends_on_item_id}
PUT /workspaces/{workspace_id}/backlog/{item_id}/dependencies/{depends_on_item_id}
GET /workspaces/{workspace_id}/backlog/{item_id}/dependents
GET /workspaces/{workspace_id}/backlog/{item_id}/history
PUT /workspaces/{workspace_id}/backlog/{item_id}/parent
GET /workspaces/{workspace_id}/campaigns
POST /workspaces/{workspace_id}/campaigns
GET /workspaces/{workspace_id}/campaigns/{campaign_id}
GET /workspaces/{workspace_id}/campaigns/{campaign_id}/audit
GET /workspaces/{workspace_id}/campaigns/{campaign_id}/controls
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/controls
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/controls/{control_id}/clear
GET /workspaces/{workspace_id}/campaigns/{campaign_id}/items
PUT /workspaces/{workspace_id}/campaigns/{campaign_id}/items/{item_id}
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/items/{item_id}/park
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/parks/{park_id}/unpark
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/policy
POST /workspaces/{workspace_id}/campaigns/{campaign_id}/usage
GET /workspaces/{workspace_id}/members
DELETE /workspaces/{workspace_id}/members/{user_id}
PUT /workspaces/{workspace_id}/members/{user_id}
POST /workspaces/{workspace_id}/projects
GET /workspaces/{workspace_id}/projects/root
DELETE /workspaces/{workspace_id}/projects/{project_id}
GET /workspaces/{workspace_id}/projects/{project_id}
PATCH /workspaces/{workspace_id}/projects/{project_id}
GET /workspaces/{workspace_id}/projects/{project_id}/children
PUT /workspaces/{workspace_id}/projects/{project_id}/defaults
GET /workspaces/{workspace_id}/projects/{project_id}/memberships
POST /workspaces/{workspace_id}/projects/{project_id}/memberships
DELETE /workspaces/{workspace_id}/projects/{project_id}/memberships/{principal_id}
PATCH /workspaces/{workspace_id}/projects/{project_id}/parent
```

### 2.5 hive-conductor path families — condensed decorator enumeration

One line per router; paths as declared (mount prefixes per §2.2 table). Evidence: `grep -n "@router.(get|post|put|patch|delete|websocket)" routes/*.py` at this tip.

```text
agents:      /agents, /agents/{agent_id} (GET/PUT/DELETE), POST /agents, /agents/scan, /agents/{id}/scan, /agents/forge
api_docs:    /docs, /docs/static/{asset}, /docs/static/{nested:path}
attention:   GET /{ws}/attention, POST+DELETE /{ws}/attention/dismiss, GET /{ws}/attention/stacks/{root}, POST .../decide
audit:       GET /audit, /audit/export, /audit/retention, /audit/{entry_id}, POST /audit
auth:        GET /auth/oauth/{p}/start, POST /auth/oauth/{p}/link/start, GET /auth/oauth/{p}/callback, POST /auth/oauth/{p}/convert,
             POST /auth/register, /auth/login, /auth/logout, GET /auth/whoami, /auth/capabilities, POST /auth/elevate,
             PATCH /auth/users/{user_id}/permissions, GET+PUT /auth/registration/policy, POST+GET /auth/registration/invitations
backlog:     GET+POST /v1/backlog, GET+PATCH /v1/backlog/{id}, POST /{id}/reorder|block|unblock|decompose
canvas:      GET /v1/canvas/dag, POST /v1/canvas/eval, GET /v1/canvas/hill-climb/status
capabilities:GET /capabilities, POST /capabilities/discover, PATCH /capabilities/{slot}, GET+POST self-repair, GET+POST /capabilities/approvals
chat:        GET /chat/turns/{id}, GET+POST /chat/sessions, GET+DELETE /chat/sessions/{id}, POST /chat/workflows/run,
             POST /chat/sessions/{id}/messages, POST /chat/complete, POST /chat/stream
cli:         GET+POST /cli/sessions, GET /cli/commands, POST /cli/exec
composition: GET /{ws}/composition/modules, POST /{ws}/home/regions[...configure|move|resize], DELETE region, GET widget-data,
             POST/GET/DELETE /{ws}/projects/{pid}/composition[/regions|views|adaptive|baseline|widget-data] (45 decorators total)
containers:  GET+POST /containers, GET+DELETE /containers/{id}, POST start|stop|restart, GET logs, POST build, POST suggest
credentials: GET /credentials/providers, GET /credentials, GET+PUT /{pid}/config, POST /{pid}/test, PUT+DELETE /{pid}
dag_runs:    GET /dag-runs, /dag-runs/retention, POST /{id}/cancel, POST /{id}/hunks/apply, GET /{id}/evidence, GET /{id},
             GET /{id}/time-travel[/{seq}], POST /{id}/time-travel/{seq}/fork, GET /{id}/events
dags:        GET+POST /dags, GET+PUT+DELETE /dags/{id}, POST /{id}/activate, POST+DELETE nodes/edges, POST /{id}/run, POST /run-champion
decision:    GET /{ws}/decision/staging, POST /{ws}/decision/feedback, GET+POST(reset) /profile/decision-preferences
design:      POST+GET /design/projects, GET /design/projects/{id}, GET /design/{skills,packs,systems}, GET skills/{slug}/discovery,
             POST projects/{id}/render|consistency, GET projects/{id}/render/{job}
discovery:   GET+PUT /{ws}/discovery/config, POST run, GET items, POST items/{fp}/feedback, GET status
eval_judge:  GET+POST /eval-judge/{run_id}, GET /eval-judge
evolution:   GET status|population|population/{id}|champion|lineage/{id}|tournament/*, POST seed|cycle, POST pack-promotions/{id}/approve|reject
feedback:    POST /dag-runs/{id}/feedback, POST /dag-runs/{id}/nodes/{nid}/feedback
github_ws:   GET+PUT+DELETE /{ws}/projects/{pid}/github/binding, GET worksurface, POST adaptive-request, POST webhook-invalidate
goals:       GET /{ws}/goals, GET /{ws}/goals/{goal_id}
harness:     POST /harness/sessions, POST /{id}/send, GET /{id}/stream, DELETE /{id}
health:      GET /health, /health/ready
hitl:        GET /hitl/pending, GET /{run}/{node}[/surface], POST expire|{run}/{node}/reassign|cancel|answer,
             GET /hitl/invitations, POST {run}/{node}/invitations, POST invitations/{id}/revoke|reissue
home:        GET+PUT /{ws}/home/layout, POST regions/{rid}/pin, GET projections|adaptive, POST adaptive/dismiss|compose,
             GET+POST+DELETE priorities (override/snooze/preferences)
install:     GET+POST /install/session
int_access:  GET /auth/interaction-access/preview, POST /auth/interaction-access/redeem
interactions:GET /{ws}/interactions, POST /{ws}/interactions/{run}/{node}/remind
mcp:         GET+POST /mcp/servers, GET+DELETE /mcp/servers/{id}, POST approve|scan, POST /mcp/test, GET /mcp/tools, POST /mcp/discover
memory:      GET /memory/namespaces|entries|entries/{id}|stats, POST+PUT+DELETE entries, POST reinforce|decay|contradict
metrics:     GET /dag-metrics/retention, GET /dag-metrics, GET /dag-metrics/observations
optimizer:   POST /optimizer/{dag}/run, GET /{dag}/proposals|/proposals, POST proposals/{id}/accept|reject
profile:     GET+PUT+PATCH+DELETE /profile
program:     GET /program/context, GET /program/cpntext (typo dupe), POST interview/answer|guidance|pulse,
             GET /program/brief, POST brief/start|answer|draft, DELETE /program/brief
proj_widgets:GET+PUT /{ws}/projects/{pid}/composition, GET context, POST adaptive|regions/{rid}/pin|preferences
projects:    POST+GET /v1/projects, GET+DELETE /{id}, POST scan|deploy, GET scan|events, POST webhooks/external-build
providers:   GET /providers, PUT /{name}/key, POST /{name}/activate
quotas:      GET /quotas/providers|outcomes|models
referrals:   POST /referrals/settle|reverse, GET balance/{rid}, GET settlements/{rid}
rsi:         GET status|models|test-profiles|runs|runs/{id}|runs/{id}/reviews|runs/{id}/rlphd, POST runs|runs/{id}/stop|reviews/{sha}
rum:         POST+GET /rum/events, GET /rum/events/summary
schedules:   GET+POST /schedules, GET history|{id}, PUT+DELETE {id}, POST {id}/run
settings:    GET+PUT+PATCH /settings, GET record|volatile|reload(POST)|audit|quotas|models|features, PUT+DELETE volatile
setup:       GET status|questions|presets|presets/{name}, POST complete|presets/resolve
checklist:   GET /setup-checklist, POST {item}/dismiss|undismiss
skills:      GET+POST /skills, GET+PUT+DELETE /{id}, POST scan|forge, PATCH {id}/toggle
widgets:     GET /widgets/jira|airtable|metrics|airtable/fields|bases|tables, POST screenshot
ws_stream:   GET /{ws}/stream (SSE), GET+PUT /{ws}/workshop/auto-actions, POST /{ws}/workshop/events
ws_projects: GET root|{pid}|children|lineage, POST+PATCH /{pid}, DELETE /{pid}  (prefix /v1/workspaces/{ws}/projects)
workspaces:  GET persona-templates[/{id}/agents|checklist|feedback], POST persona-templates, GET themes,
             GET+POST /workspaces, GET /{id}, POST default|{id}/members|{id}/feedback, DELETE members/{uid},
             PATCH /{id}, PUT tool-bindings, GET+PUT branding, GET+PUT+DELETE agent persona, DELETE /{id}
ws:          WS /ws/tasks/{task_id}, WS /ws/dags/{dag_id}/run
```

### 5.5 Frontend path-literal evidence (lib/pages/components/hooks, excluding `types.gen.ts`)

Observed call-site frequencies (static grep, `${expr}` normalized to `{x}`; full sorted list captured in session evidence). Grouped by hive family — this is the "has frontend caller?" column's source:

| Calls | Paths (normalized) | Family |
|---|---|---|
| 6 | `/v1/chat/sessions` | H8 |
| 5 | `/v1/settings/models` | H33 |
| 5 | `/v1/profile` | H32 |
| 5 | `/v1/memory/entries` | H31 |
| 5 | `/v1/chat/stream` | H8 |
| 4 | `/v1/backlog/{x}` | H15 |
| 3 | `/v1/workspaces/{x}/projects/{x}` | H18 |
| 3 | `/v1/schedules/{x}` | H10 |
| 3 | `/v1/dags/{x}` | H40 |
| 3 | `/v1/dag-runs/{x}/cancel` | H41 |
| 3 | `/v1/backlog`, `/v1/backlog?include_archived=true` | H15 |
| 2 | workshop auto-actions, attention dismiss/stacks-decide, persona-templates (+agents), settings, schedules, rum/events, rsi, memory/entries/{x}, hitl answer, dags, dag-runs, credentials config/{x}, cli sessions/exec, chat sessions/{x}, auth login/logout/whoami/elevate, audit | H20, H19, H17, H33, H10, H49, H52, H31, H9, H40, H41, H5, H29, H3, H46 |
| 1 | tool-bindings, workshop events/library-status, stream, lineage, github binding/worksurface/adaptive-request, composition (views/regions/pin/preferences), children, root, members (2), interactions + remind, home (layout/projections/pin/adaptive-dismiss/priorities×5), goals (+`?limit=100`), decision staging, composition modules, attention, agent persona, `{ws}` itself, setup (4), setup-checklist (3), schedule run, quotas (3), providers (3), decision-preferences (+reset), optimizer proposals + accept/reject, hitl reassign/cancel/pending, evolution, dags nodes/edges/activate, dag-runs hunks/apply, dag-metrics (3), eval-judge (2), canvas (3), design (6), containers, capabilities, approvals, mcp, skills, widgets, referrals (none seen) | H17, H20, H18, H27, H25, H22, H24, H26, H21, H19, H37, H38, H10, H47, H7, H21, H45, H9, H51, H40, H41, H16, H50, H30, H34, H28, H11, H39, H48 |

Path literals observed in `src/` but with **no** backing route and no live caller in `lib/pages`: `/v1/messages*`, `/v1/dashboard/*` (type/comment remnants only — `entities.ts:37`), `/v1/creative-briefs` (deliberate absence-probe, `DesignStudio.tsx:295-394`).

### 7.1 Phase gates (mechanical acceptance per phase)

- **P0:** introspected table contains no `/v1/v1/*` rows and no unversioned business dupes; `openapi.json` regenerated from the cleaned app.
- **P1:** every H3 operation has a server counterpart returning equivalent status codes; session cookie flags + CSRF enforced; `assert_session_transport_is_safe` passes in the server lifespan; frontend `Login.tsx` flows green against the server in a canary.
- **P2:** `dump-hive-openapi` (renamed) imports the server app, refuses degraded optional routers, byte-reproducible output committed; `check-frontend-typed-client` green against the new document.
- **P3:** per family — server route answers with the core store injected via the Container (no lookalike stores, per `main.py` lifespan wiring discipline); hive family's route-permission ledger row shrinks.
- **P4:** a chat turn and a HITL answer both produce canonical Runs/NodeRuns visible via S6; `chat_gate` refusals observable in server logs.
- **P5:** a layout save survives a server restart via `maistro.workshop` stores (no hive `PersistedStore` in the path); attention projection answers from server-only sources.
- **P6:** settings PUT returns 200 only after read-back equality (§3.12 contract); unpluggable store ⇒ 503, never a silent write.
- **P7:** a DAG template created on the server runs to a canonical Run chain with node events; DagBuilder/DagRuns pages cut over in one release behind the parity gate.
- **P9:** `check-frontend-api-routes` green (every SPA path registered), vite proxy → server, all 28 §6 files updated, mutation targets green.
- **P10:** retirement ledger row for `hive-conductor/backend` reaches zero imports; the 40 deferred Pyright diagnostics die with the deleted files.

## Appendix C — evidence index (files this audit read, and what each contributed)

| Evidence | Contributed |
|---|---|
| `packages/maistro-server/src/maistro_server/main.py` (full read) | middleware order/args (§4), include_router list + `API_V1_PREFIX` (:1117) + mounts (:1112-:1174), legacy dupes (:1166-:1174), lifespan wiring (stores/boundaries/goal seam), startup validation |
| `packages/maistro-server/src/maistro_server/api/*.py` (decorator grep + targeted reads: `route_table.py`, `workspace_access.py`, `delegation.py`, `principal.py`, `workspaces.py:23-44`) | §2.1 rows S1-S23, nested-mount discovery, 503-offline patterns |
| live introspection via `iter_effective_routes` (207 routes) | §2.1 quirks (S22 double prefix, S23 dupes), §2.4 verbatim enumeration, tally correction |
| `packages/hive-conductor/backend/main.py` (full read) | §2.2 mounts (:399-:517), middleware order (:338-:399), Settings-503 handler, optional-router contract (:64-:102), SPA fallback (:519-:564), lifespan services, #1049 messages note (:499-:500) |
| `packages/hive-conductor/backend/routes/*.py` (decorator grep, all 50 files) | §2.2 rows H1-H52 with line refs |
| `packages/hive-conductor/backend/middleware/*.py` (def grep) + `services/settings_store.py` heads | §4 rows; CSRF absence check |
| hive service docstrings (15 files, first lines) | §3.1-§3.13 profiles |
| `packages/maistro-core/src/maistro/` directory listings + targeted docstrings (`workshop/model.py`, `capabilities/approval_store.py`, `capabilities/durable_hitl_approval.py`) | §3.0 core partial-homes map |
| `packages/hive-conductor/frontend/` (`package.json:14`, `types.gen.ts:1-3`, `vite.config.ts`, `lib/api.ts`, `lib/workshopStream.ts`, `lib/frames.ts`, path-literal greps incl. `DesignStudio.tsx` probes, `entities.ts:37`, pages listing) | §5.1-§5.5 |
| `scripts/dump-hive-openapi.py` + `scripts/check-frontend-api-routes.py` (docstrings) | §5.1 generation pipeline; §6 gate behavior |
| blast-radius grep (28 files + per-file counts) | §6 |
| `docs/architecture/WORKSPACE-CUTOVER-PLAN.md` (header + spine sections) | §7 "where the old plan was wrong" (items 1-7) |
| live LSP probe of 5 hive service files (40 Pyright diagnostics) | Appendix B |

*End of document.*
