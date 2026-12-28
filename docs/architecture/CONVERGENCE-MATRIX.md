# Architecture Convergence Matrix

**Status:** living document — structurally checked by `scripts/check-convergence-matrix.py` on every PR; ownership/prose truth last re-audited from current `develop` during the 2026-08-24 M0 closeout.
**Scope:** every production module in this repository (`packages/*/src` plus the flat `packages/*/backend` applications), partitioned into subsystems.
**Naming:** rows may still say "Agent Conductor" or "Conductor" — that is the `packages/hive-conductor` BFF layer. The v1.0 product surface is **Workspaces** ([WORKSPACE-CUTOVER-PLAN.md](WORKSPACE-CUTOVER-PLAN.md)).
**Answers:** [#28](https://github.com/Agent-StrongHold/Project-mAIstro/issues/28) (M0-A1).

The convergence program has one execution identity — `Workspace/Project → Graph → Run → NodeRun → Attempt → ExecutionRuntime` — and one effect path — `Capability → Provider → Binding → Invocation`. Every competing owner below is either legitimate domain state, a compatibility/projection surface, or explicit convergence debt.

## What the checker enforces

`scripts/check-convergence-matrix.py` fails CI when the two tables disagree, module prefixes stop partitioning every production module, a row's unreachable share disagrees with the reachability ratchet, a disposition leaves the fixed vocabulary, a cited ADR/SPEC does not exist, or an **ownership claim names a module that no product path reaches** (#378) — see [How to read an ownership cell](#how-to-read-an-ownership-cell-378) for the grammar those columns now follow. Fifteen such claims were in the table when that check was turned on, all of them now annotated with what is actually true.

It still **does not prove a prose ownership claim**. Reachability proves that code can be reached, not that an advertised control is active, and a cell that names no module at all — “OS file permissions”, “per-route” — says something no import graph can settle. That residue is counted rather than waved at: the ownership census is checked, so the number of unverifiable cells cannot grow unnoticed. Future product-path changes that alter these claims must update this matrix in the same PR; acceptance evidence names the fact that settles each row.

## Disposition vocabulary

| Verdict | Meaning |
|---|---|
| **KEEP** | Canonical owner, or domain state that is legitimately its own. No lifecycle/effect migration planned. |
| **MIGRATE** | Owns lifecycle/effect state or a product path that still bypasses the canonical owner. |
| **RETIRE** | Superseded. Delete after parity is demonstrated; M1 #35 owns that burn-down. |
| **CONNECT** | Correct design, no complete production entry point yet. Needs wiring, not redesign. |
| **LIBRARY** | Published surface or test scaffolding. Unreachable by construction and honestly so. |

## Ownership

`Lifecycle owner` is the authoritative “what state is this work in” record today. `Persistence owner` is what survives restart. `Authorization owner` is what decides whether the work is allowed.

### How to read an ownership cell (#378)

The three owner columns have a grammar, and the checker holds them to it. A code span shaped like a module path — `` `runs.pg_store` `` — is a **claim**: it says that module owns this today. Cells abbreviate (`design.engine` for `maistro_design.engine`), so a claim is resolved against the row's own module prefixes first and must land on exactly one production module; a name that resolves to none, or to several, fails.

A bare claim asserts a **current, reached** owner. To say anything else, annotate it in the parenthesis that follows:

| Annotation | Means | Checked |
|---|---|---|
| *(none)* | Current owner, reached by some product path. | The module is not in the unreachable set. |
| `(canonical)` | Current owner, and the canonical one for this concept. | As above. |
| `(unreachable)` | Current owner in design, but **no product path reaches it**. | The module really is unreachable — a stale annotation on a wired module fails too. |
| `(planned)` | A future owner, not a claim about today. | The row may not be `KEEP`; a subsystem still waiting for its owner is `CONNECT` or `MIGRATE`. |
| `(delegated)` | This row reads another subsystem's owner rather than owning it. | Exempt from the single-lifecycle-owner rule below. |

Three further rules follow from the columns' meanings. A `KEEP` column whose every owner is unreachable or planned owns nothing today, so it is not `KEEP`. A module may be the current, undelegated **lifecycle** owner of at most one subsystem — two rows claiming one work-state record is the contradiction the convergence program exists to remove. And a cell that opens with a declared absence (`—`, `n/a`, `none`, `itself`) may not also name a module.

**What is not checked.** A cell may instead describe a non-module owner in prose — “age-encrypted file”, “OS file permissions”, “per-route”. Those are honest and unverifiable, and pretending otherwise would be the same defect this section fixes. The census below is checked, so the size of that gap cannot drift: of the 156 owner cells, 56 name a module, 72 declare there is no module owner, and 28 are prose the checker cannot reach.

<!-- matrix:ownership-census claims=56 declared=72 prose=28 -->
<!-- matrix:ownership -->
| Subsystem | Modules | Canonical concept | Lifecycle owner | Persistence owner | Authorization owner |
|---|---|---|---|---|---|
| Run / NodeRun / Attempt lifecycle | `maistro.runs`, `maistro.runtime` | Run, NodeRun, Attempt, ExecutionRuntime | itself (canonical) | `runs.pg_store` (canonical, #132), `runs.sqlite_store`, `runs.store` | caller-supplied `actor_principal_id` only |
| Graph execution | `maistro.graph` | Graph, Node, GraphExecutionState | `graph.durable_runs.canonical_store` over `maistro.runs` + `graph.durable_runs.continuation` | `graph.durable_runs.stores` (document-shaped; kept for pre-convergence records) | — |
| Request front door and DI | `maistro.conduit`, `maistro.container` | Request admission | none — Conduit decides and delegates, holds no state | — | container-wired Warden/Sentinel |
| Task queue and runner | `maistro.tasks` | Admission receipt | `tasks.queue` + `tasks.status` (second universal lifecycle) | with a database, a QUEUED canonical Run committed before the `202` and recovered at startup (#91); `TaskRecord` upsert otherwise (ADR-018) | `security.task_policy` |
| A2A delegation | `maistro.a2a` | Child Run | `a2a.lifecycle` worker pool (third universal lifecycle) | — | `a2a.guest_peers` trust tiers |
| Recurrence / schedules | `maistro.scheduling` | Trigger definition → Run | canonical: `evaluate()` decides, the Run owns execution | `scheduling.store` + `scheduling.pg_store` (PostgreSQL, SQLite, in-memory) | schedule's `actor_principal_id` |
| Repo tooling | `scripts`, `_vulture_whitelist` | CI gate / ratchet ledger | the workflow step that runs it | `quality/*.json` ledgers | — |
| Planning and wave orchestration | `maistro.orchestrator` | Graph synthesis | wave state in `orchestrator.waves` | — | — |
| Builders pipeline | `maistro.builders` via `maistro.cli._builders_tui` | ReAct interactive turn plus reusable five-stage Builders domain composition | `maistro.graph.durable_runs` through `maistro.builders.interactive` (canonical Run/NodeRun/Attempt); legacy executor is parity-only | canonical Run/Graph stores via `maistro.runs.wiring`; session history retains run IDs | — |
| Workspace / Project scope | `maistro.workspaces`, `maistro.projects` | Workspace, Project — the scope roots | n/a (scope, not execution) | `projects.store`, `projects.scope_store`, `workspaces.store`, `workspaces.backlog.store` (BacklogItems, #98: in-memory + SQLite; PostgreSQL falls back to in-memory until its slice lands) | `projects.authorization` |
| Agents | `maistro.agents`, `maistro.agents.persistent`, `maistro.agent_session` | Node implementation / Provider; PersistentAgent — the durable intelligence identity that survives model changes, restarts and hibernation (persistent-agent.md §3.1; explicitly not the graph-node runtime it uses); AgentSession / AgentAction / AgentRunLedgerEntry — the persistent agent's session and action ledger | per-agent ad-hoc for the runtime; `agents.persistent.model` (unreachable, §12.5 v1 subset; set_status the only mutation) and `agent_session.model` (unreachable, session status and per-action terminal outcomes) for the unwired families | `persistence.pg_agents` for the runtime; `agents.persistent.store` (unreachable) and `agent_session.store` (unreachable) Protocol + in-memory reference, SQLite/PG twins | `agents.intents` routing table only for the runtime; the persistent family's owner door validates a `user` owner against the canonical `User`, `team` fails closed |
| Capability / Provider / Binding / Invocation | `maistro.capabilities` | the canonical effect path | `capabilities.invocation` | `capabilities.invocation_store`, `approval_store`; durable Binding and Invocation stores on SQLite or PostgreSQL through `capabilities.effect_context` when a database is configured (#1321), in-memory otherwise | `capabilities.governed_invocation` |
| Model providers | `maistro.providers` | Provider implementations | n/a | — | — |
| Router and classifier | `maistro.router`, `maistro.classifier` | Provider selection policy | n/a (pure decision) | — | — |
| Tool execution | `maistro.tools` | Invocation | shipped hive tool effects execute beneath canonical Invocations: the boot/chat seam constructs `GovernedToolExecutor` (`services.governed_tools`, #57) and legacy DAG tool nodes run inside their legacy-tool Invocation (no-identity compat branch retired, #57) | — | `tools.approval` reached by `tools.contracts` (#2316 ADR-051 irreversible gate); `tools.reversibility_registry` reached by `tools.contracts` — the #57 governed executor resolves every admitted tool call's tier from it (#57) |
| Sandbox isolation | `maistro.sandbox` | ExecutionRuntime implementation | its own session records | — | — |
| Skills, code registry, repertoire | `maistro.skills`, `maistro.code_registry`, `maistro.repertoire`, `maistro.extensions`, `maistro_ext_sdk`, `maistro_ext_harness` | Capability supply chain; the published extension SDK is the family's out-of-tree author contract, and the host harness (#974) is its local conformance runner over those public contracts | per-package registries | `skills.marketplace` stores | `code_registry` signing + trust tiers |
| Credentials | `maistro.credentials` | Binding material | `credentials.router` scoped rotation state, reached from Provider selection on the Invocation path (#58) | encrypted per-user store | — |
| Quota and billing | `maistro.quota` | Invocation cost accounting | `quota.tracker` | `persistence.pg_quota`, `persistence.sqlite_quota`, `quota.sqlite_usage_log` | — |
| External integrations | `maistro.integrations` | Provider implementations | n/a | — | — |
| Delivery gateway | `maistro.delivery` | Effect channel | its own send records | — | — |
| Warden / Sentinel / Gate | `maistro.security` | trust boundary + policy decision point | `security.strikes` protocol-backed lockout state | audit durable via `persistence.pg_audit`; PostgreSQL deployments use `PgStrikeTracker`, non-PostgreSQL deployments use the in-memory tracker (#134/#217) | itself (canonical) |
| Authentication and identity | `maistro.auth`, `maistro.identity`, `maistro.users` | Principal — the request-scoped identity; User — the durable human principal every per-person fact hangs off | `users.model` — the User's status lifecycle (set_status the only mutation, deleted keeps the row attributable); the request-scoped Principal itself remains lifecycle-less | service-key store; `users.pg_store`, `users.sqlite_store`, `users.store` (in-memory reference) for the canonical User | itself (canonical) |
| Authorization, privilege, governance | `maistro.privilege`, `maistro.policy`, `maistro.governance` | Authorization decision | n/a | — | itself (canonical, ADR-068 partly unbuilt) |
| Secrets vault | `maistro.vault` | Secret material | n/a | age-encrypted file | OS file permissions |
| Memory | `maistro.memory` | Learning, Episode, Outcome | n/a (domain state) | `persistence.pg_learnings`/`pg_outcomes` on a `postgresql://` URL, `sqlite_*` on SQLite, in-memory otherwise; pgvector embeddings live on learning rows when configured | `memory.scopes`, `memory.exposure` |
| Sessions | `maistro.sessions` | Conversation history | `sessions.store` TTL pruning | `persistence.pg_sessions` on PostgreSQL, `sqlite_sessions` on SQLite, in-memory otherwise | session trust floor |
| Archive tier | `maistro.archive` | Cold storage for records that are still authoritative | n/a (placement, not lifecycle) | object storage or a local directory; tombstone stays in PostgreSQL where required | inherits record scope |
| Relational persistence | `maistro.persistence` | Storage adapters | n/a | itself — `pg_*` is wired for PostgreSQL; SQLite remains for homelab/local use | — |
| Local state writer | `maistro.state` | Single-writer SQLite | n/a | itself | — |
| Ontology | `maistro.ontology` | Semantic object layer | n/a | `ontology.registry` (in-memory) | — |
| Portability / backup | `maistro.portability` | Foreign-format agent/skill import/export (ADR-101 §3); deployment backup/restore (ADR-081) unbuilt | n/a | file exports | — |
| Events and checkpoints | `maistro.events` | Event envelope, checkpoint, outbox | n/a | `events.pg_stores` with a pool, else durable SQLite or in-memory; `events.outbox` | — |
| Observability | `maistro.observability` | Trace, metric, log | n/a | exporter-dependent | — |
| Resilience | `maistro.resilience` | Retry, circuit, SLO | circuit state per dependency | in-memory | — |
| Collaboration | `maistro.collaboration` | Multi-actor editing | its own session records | — | — |
| Reactor loop | `maistro.reactor` | Trigger evaluation loop | n/a | — | — |
| Prompts and personas | `maistro.prompts`, `maistro.personas` | Node/agent configuration | n/a | `persistence.pg_prompts` still has no production importer | — |
| Codebase analysis | `maistro.codebase` | Tool implementation | n/a | — | — |
| Core CLI | `maistro.cli` | Client of the Conductor API; `maistro portability` converts agent/skill files locally | n/a (remote) | — | server-side |
| Shared contracts and config | `maistro`, `maistro.types`, `maistro.protocols`, `maistro.constants`, `maistro.config`, `maistro.http` | Types and protocols | n/a | — | — |
| Test scaffolding | `maistro.testing` | Test doubles | n/a | — | — |
| maistro-server HTTP app | `maistro_server` | Product entry point | `maistro.tasks.queue` (delegated) receipt plus canonical Run spine | inherited | `maistro.auth` + rate limiter |
| Agent Conductor HTTP surface | `main`, `routes`, `middleware`, `protocols`, `adapters`, `models`, `stores`, `config`, `logging_setup`, `settings_defaults` | Product entry point | mixed: `stores` in-memory dicts, `models` SQLAlchemy | `models` + `services.pg_store` | `middleware` auth + `middleware.privilege` (installed, empty policy table — #63) |
| Agent Conductor services | `services` | Product services | `services.dag_run_store` — projection receipt over canonical Run truth: lifecycle (status + finish time) reconciled against the canonical Run at every read (#35, #1036), non-terminal canonical states mirrored open with no invented finish, display-only | `services.pg_store` | per-route |
| Canvas ability | `maistro_canvas`, `maistro-canvas-frontend-server` | Graph of canvas Nodes | `canvas.executor` pipeline + `canvas.runner` claim/lease/reap state machine (static import from `build_canvas_runtime`; started in the default composition by `maistro_server.main`'s lifespan and by `maistro-canvas-worker`, #2311) | `canvas.store` (PostgreSQL LayerRecord — explicitly transitional per ADR-045, #2311; `_wire_canvas_ability`, #851; also hosts the SPEC-203 queue the runner claims) + `canvas.asset_store` / `canvas.composition` AssetInstance CONNECT (#2311; legacy canvas.tool RETIRED with structural parity evidence) | `maistro_canvas.auth` |
| Open Design integration | `maistro_design` | Renderer Providers | `design.engine` | `design.stores` | `design.trust` |
| Evolve tournament optimizer | `maistro_evolve` | Graph of evaluation Nodes | `evolve.cycle` orchestrates; no universal work-state machine of its own | `evolve.serialize` (unreachable) | — |
| RSI autorun | `maistro_rsi` | Run per improvement cycle | `rsi.coordinator` orchestrates; result records, no universal work-state machine | `rsi.spec_tracker`, quarantine ledger | `rsi.quarantine` gate |
| Turing self-model | `maistro_turing`, `maistro-turing-backend` | Optional cognitive Providers | `turing.runtime` actor + chat session; no universal work-state machine | backend DB via `TuringMemoryBridge` | backend `middleware.auth` |
| ADR/spec registry CLI | `maistro_registry` | Governance tooling | n/a | filesystem | — |
| Bootstrap installer | `maistro_bootstrap` | Installer | n/a | filesystem | — |

## Disposition and evidence

`Unreachable` is the share of the subsystem's production modules that no entry point reaches, from a fixed vocabulary, recomputed by the checker from the same import graph and the same `quality/reachability-baseline.json` the reachability ratchet enforces:

| | |
|---|---|
| `none` | none of them |
| `few` | up to a fifth |
| `some` | up to a half |
| `most` | more than half, but not all |
| `all` | every module in the subsystem |

A share rather than the `19/62` this column used to carry, because the denominator is the subsystem's module count: any pull request that added a module anywhere invalidated the cell for every other open pull request, on a line none of them wrote (#605, ADR-082926-061d). For the exact counts behind each word, run `python scripts/check-convergence-matrix.py --census`.

`Dependencies` names convergence work that must land before the row reaches its target.

<!-- matrix:disposition -->
| Subsystem | Real entry point | Unreachable | Disposition | Governing ADR/spec | Acceptance evidence | Dependencies |
|---|---|---|---|---|---|---|
| Run / NodeRun / Attempt lifecycle | reached via `maistro.graph.durable_runs` from `services.dag_agents` | `none` | KEEP — canonical (`maistro.runs.admission_identity`, #1851, consumed read-only by the claim loop's read side since the #41 stage-1 wiring — the write-side activation that mints generations and compares owner fences stays the #1845 fence repair) | ADR-081226-a66b, ADR-081426-1f7c, ADR-081626-f383, ADR-082826-b601 | property/conformance tests in `formal/` plus core lifecycle suites | #42, #43, #45, #251 |
| Graph execution | `services.dag_agents.run_registered_dag`; `maistro.container` node resolver | `few` | MIGRATE — traversal state must separate from lifecycle state | ADR-062, ADR-081226-69ee | a durable graph execution whose Run/NodeRun/Attempt records reproduce the traversal | #44, #34 |
| Request front door and DI | `maistro.container.route_request` | `none` | MIGRATE — Conduit is constructed but no shipped product routes through it | ADR-019, ADR-096 | a real Conductor chat turn that traverses Conduit and yields a `run_id` | #41, #53 |
| Task queue and runner | `maistro_server.main`, `adapters.task_backend` | `none` | MIGRATE — becomes an admission receipt over a canonical Run; with a database, admission already commits the Run first and restart recovers it (#91) (`maistro.tasks.admission_generation`, #1852, is consumed read-only by the claim loop's read side since the #41 stage-1 wiring — write-side activation stays the #1845 fence repair) | ADR-018, ADR-056, ADR-097 | task submission returns a `run_id`; `TaskRecord` no longer holds terminal truth | #41, #43 |
| A2A delegation | `maistro.a2a` exported API; no shipped caller | `none` | MIGRATE — delegation must create child Runs | — | one local and one remote delegation with durable `parent_run_id` correlation | #47 |
| Recurrence / schedules | `services.scheduler` background loop | `none` | KEEP — converging: the cursor is canonical and durable, execution is not | ADR-082126-f69c (supersedes ADR-046) | `services/scheduler.py` advances the canonical `ScheduleStore` only after a Run exists (#231). Recurring ticks and manual `fire_now` both admit through the canonical spine (#231, #1120): a manual fire claims `(schedule_id, "manual:" + fire_id)` as a first-class occurrence instead of executing through `run_registered_dag`, which now also requires the canonical Run/continuation owners and refuses without a Container (#1113). Admitted Runs execute via the #251 consumer tick, which manual fire triggers promptly; multi-node Runs still wait on durable Graph traversal — #44/#34 | #46, #62, #231, #251, #1120 |
| Repo tooling | the `.github/workflows/*.yml` step that executes the script | `few` | KEEP — the 43 rooted scripts are the gate set; the 19 unrooted are dispositioned, 10 of them behind a disabled workflow and 1 reached only through a shell installer | ADR-082526-aef8 | `scripts/check-reachability.py` roots tooling at the workflow steps that run it; `tests/test_check_reachability.py` | #33, #236, #249 |
| Planning and wave orchestration | `maistro.orchestrator` exported API | `none` | MIGRATE — wave fan-out/fan-in belongs to Graph nodes. (`some` → `none` with #2314: SPEC-255 fan_out/fan_in/types load from the waves package surface and ``agent.synth_dag`` validates width through ``validate_fan_out_width``.) | — | a wave plan that executes as a Graph with per-branch NodeRuns | #44, #34 |
| Builders pipeline | `maistro builders` -> Textual `CodingScreen` -> canonical interactive adapter | `none` | MIGRATE — shipped ReAct turns use canonical Run/NodeRun/Attempt; five-stage definitions remain domain composition and the legacy executor is parity/reference-only. (`some` → `none` with #2317: logger / spec_coverage / spec_templates / verifier now load from the BuilderPipeline path, so the subsystem's production modules are all reachable.) | ADR-090, SPEC-201 | a real TUI-backed turn retains a canonical `run_id` and records one physical NodeRun/Attempt; the #459 scenario-1 Builders -> canonical Run -> Conductor inspection/control executes for real against the durable SQLite spine (`tests/cross_product_parity`, cancelled mid-flight through the same id) — the suite's schedule/golden scenarios and #1036's own closeout rows remain open; Evolve is deferred to v1.2 (#51) and is outside the M1 suite | #49, #56, #459, #1036 |
| Workspace / Project scope | `routes.projects`, `routes.workspaces` | `none` — the M7-A2 Project-scoped Rubric store (`projects.rubric_store`) is exported public API of `maistro.projects` (import-reachable; its scoring/fence consumers are later M7 work) | CONNECT — the shipped compose stack has one durable Workspace/Membership owner: Hive's embedded runtime and maistro-server share `canonical_workspaces` in maistro-engine's PostgreSQL, and Hive's `stores.workspaces` mirror is only imported once on that path. Hive's Workspace views still need a Hive presentation record, so a Workspace created only through maistro-server authorizes in Hive but is not listed there. All three Run stores validate Graph scope in `create_run`. Still open: the Turing backend's per-process `InMemoryWorkspaceStore`. No longer open: `WorkspaceRoutingAdmitter` re-resolves every admission through `create_root`, which refuses a Workspace id no canonical store owns before any Project or Run row is minted and fences a cached admitter after delete (`packages/maistro-core/tests/tasks/test_workspace_routing.py`, `packages/maistro-core/tests/persistence/test_workspace_scope_fence_pg.py`); migration 073 added the `canonical_projects -> canonical_workspaces` FK `NOT VALID` and `canonical_workspace_deletions` tombstones, proven by `packages/maistro-core/tests/persistence/test_workspace_orphan_disposition_migration.py` and `packages/maistro-core/tests/workspaces/test_workspace_tombstones.py` | ADR-081226-9944, ADR-081426-b1d3, ADR-092326-97c4 | every Run carries a Project id enforced at the store boundary; every Root Project's Workspace exists in the one canonical store | #37, #38 |
| Agents | `maistro.container` factory; `services.agent_materialization` | `some` | MIGRATE — agents become Node implementations behind Providers; #2312 wired auditor/feedback/spawner/store/tournament/HTTP tools onto `create_agents`. The persistent-agent identity and agent-session ledger families (persistent-agent.md §3.1, landed with #3196 as store twins) are CONNECT — all-unreachable until W1 #3231 wires the container (none → some) | ADR-004, ADR-035 | agent invocation creates an Invocation record; per-agent event emission retired | #55, #56, #34, #3231 |
| Capability / Provider / Binding / Invocation | `services.capabilities_wiring`, `routes.capabilities` | `few` | KEEP — canonical effect path, incompletely adopted | ADR-081226-6b46 | every shipped model/tool effect has an Invocation row | #55, #56, #57 |
| Model providers | `maistro.container` provider wiring | `none` | KEEP | — | provider parity tests; no new direct caller escapes | #56 |
| Router and classifier | `maistro.container.route_request` | `none` | KEEP — pure decision layer; classifier decision logging records every `classify` (ADR-089) | ADR-007, ADR-089 | scoring tests; router chooses Provider, never executes | — |
| Tool execution | `services.tool_executor`, `maistro.container` | `few` | MIGRATE — tool calls must be governed Invocations; empty `tools.media` deleted (#2320); ADR-051 approval decision core wired on irreversible GovernedToolExecutor calls (#2316) | ADR-050, ADR-051, SPEC-252, SPEC-253 | tool call produces Invocation + authorization + expected-effect evidence; irreversible calls consult ApprovalGate / plan state | #57, #59, #2316 |
| Sandbox isolation | `maistro.sandbox` selector + canonical sandbox MCP/evolve/RSI/builders/opencode adapters | `none` | MIGRATE — supported code execution enters through the selector; the last direct adapters (builders Docker, opencode launcher) converged onto it in #76, and the `python -m` rlimit helper is a static import edge from `backends.bubblewrap` rather than a string the import graph could not follow, so 0 of 18 modules in this subsystem are unreached | ADR-093, ADR-054, SPEC-190 | Kata VM profile is selected when evidenced; unsupported hosts refuse | #76, #42, #34 |
| Skills, code registry, repertoire | `routes.skills`, `services.mcp_client`; out-of-tree author surface: `maistro-ext-sdk` console script (`maistro_ext_sdk.cli`); out-of-tree conformance runner: `maistro-ext-harness` console script (`maistro_ext_harness.cli`, `python -m maistro_ext_harness`) | `few` | MIGRATE — one governed supply-chain path (trust-policy design context in Proposed ADR-083, not shipped authority); the published SDK module prefix is the family's out-of-tree author contract — the monorepo product has no caller in it by design, and the no-product-import rule is gated (`packages/maistro-ext-sdk/tests/test_import_hygiene.py`); the harness module prefix is the local host harness over those same public contracts (#974), likewise product-free by design (`packages/maistro-ext-harness/tests/test_import_hygiene.py`) | ADR-069, ADR-070 | signed-code verification on real register/load path; SDK manifest parsed and rejected before any extension import, unknown authority fails explicitly, and the shipped `examples/minimal-extension` validates from a copied directory (#949) | #59, #34, #949, #974 |
| Credentials | `routes.credentials`, `services.user_credentials` | `none` | KEEP — `credential_store_v2` is retired by #1186; the live Hive surface uses the canonical per-user encrypted `UserCredentialStore`, while pool/rotation converged onto Provider selection (#58) | ADR-063 | real Invocation outcome triggers scoped rotation — proven in `tests/capabilities/test_credential_routing.py` (#58); live CRUD remains owner-scoped through `UserCredentialStore` | #56, #57 |
| Quota and billing | `routes.quotas`, `maistro.container` | `none` | MIGRATE — cost attaches to Invocation; #718 wired the recorder at Invocation terminalization; #2318 runs explicit ``maybe_reconcile`` / OpenRouter verifiers on that path (Mistral's admin verifier remains schema-gated until #1205 confirms the Admin reply shape) | ADR-085 | token/cost metadata on Invocation | #56, #63 |
| External integrations | exported API | `all` | RETIRE — Workspaces v1.0 has no owner (#2320); MCP/Capabilities is the shipped external-tool path; physical delete waits on #35 | ADR-029 | none — RETIREd, not a wiring target | #2320 |
| Delivery gateway | `maistro.container` (`wire_process_delivery_gateway`) | `none` | CONNECT — #2312 installed the process ChannelRegistry + log channel; governed Invocation recording of delivery effects remains #57 | — | delivery effect recorded as Invocation | #34, #57 |
| Warden / Sentinel / Gate | `maistro.container`, `maistro_server` middleware | `few` | MIGRATE — core/server enforcement exists; Hive product-path coverage still incomplete; (#2315: `ToolGuardrail` on Agent tool path + admin `/v1/admin/strikes/*` reads `Container.strike_recovery`; `task_policy` gates task admission, `trust_boundary` grants gate sandbox tool ops, the OIDC auth selector selects `auth_jwt` (+cookie wrapper) with `auth_demo_cookie` quarantined; `flag_response` remains CONNECT-parked) | ADR-073, ADR-072, ADR-072726-0d6b | durable strikes on PostgreSQL are proven (#217); real Hive chat must prove Warden/Sentinel traversal | #66, #67, #74, #2315 |
| Authentication and identity | `routes.auth`, `middleware`, `maistro_server` auth | `none` | MIGRATE — credentials are canonical, but no single principal crosses the HTTP boundary: three parallel principal classes (hive `HiveUser`, canvas `CurrentUser`, core `_SubsystemIdentity`) and 28 files reading a dict-shaped `request.state.user` remain (Workspace cutover P0.1). The canonical User store (`maistro.users`, #3196) is landed and wired into the maistro-server auth seams — the durable principal now exists; the parallel-class convergence is what stays open | ADR-077 | Argon2id registration + bcrypt upgrade; every authenticated request yields one `maistro.identity.Principal` and the principal-identity ledger is empty (#53 AC-P1); the users conformance suite across the in-memory/SQLite/PG twins | #32, #53 |
| Authorization, privilege, governance | `maistro.policy`, hive `middleware.privilege` (installed #63) | `few` | CONNECT — approver matrix partly unbuilt; (`some` → `few` with #116: the canonical promotion contract wired the governance package initializer — the graph template promotion gate now imports it — and added the promotion module itself, moving the subsystem from 3-of-9 to 2-of-10 unreachable); hive `_PROTECTED_OPS` already scopes ~18 `/v1` prefix families for mutating (and some read) routes but default-allows everything else; `route-permissions.json` — the P0.2 declaration registry — starts empty with 40 undeclared prefixes (Workspace cutover P0.2) | ADR-028, ADR-068, ADR-081226-6e34 | beyond-authority action resolves approver scope from policy; every mounted prefix is scoped, public or exempt by declaration and undeclared is denied (#53 AC-P2) | #60, #53, #373 |
| Secrets vault | `maistro.cli`, installer | `none` | KEEP | — | round-trip encryption tests | — |
| Memory | `routes.memory`, `maistro.container` | `few` | KEEP — domain state; provenance and archive policy still converge. (`some` → `few` with #776: the per-Workspace working-graph seam joined `maistro.container`'s reachable set, growing the subsystem's denominator while the unreachable count held at 6.) | ADR-034, ADR-011, ADR-091, ADR-057, ADR-082226-5104 | scoped pgvector recall is schema-ready and wired but not live by default: `learnings.embedding vector(1536)` + HNSW cosine exist and `DurableHybridLearningStore` composes scope with the search in one query, yet no production entrypoint constructs an embedding client, so the column stays NULL without one (#188); archive conformance passes; producing Run provenance/policy remain | #64, #133, #188 |
| Sessions | `routes.chat`, `maistro_server.api.ws` | `none` | KEEP — correlates to Runs, does not own them. (`some` → `none`: ADR-048 `sessions.search` filters Workspace chat lists through `conversation_sessions.list_for`) | ADR-048 | session id correlated on Run without owning lifecycle | #64 |
| Archive tier | `maistro.container` when `archive_url` is set | `none` | KEEP — storage tier, not lifecycle | ADR-082226-5104 | filesystem + S3 conformance; archive-eligibility policy still open | #133 |
| Relational persistence | `maistro.container` (both backends), Alembic | `few` | KEEP — PostgreSQL canonical stores and SQLite homelab adapters are wired. (`none` → `few`: `persistence.pg_decision_preferences` is CONNECT — no service constructs the PostgreSQL preference store yet, ADR-121626-ebe5) | ADR-082226-5104, ADR-087, ADR-012 | container selects durable prompt/audit stores with backend conformance; one relational module unreachable (`pg_decision_preferences`) | — |
| Local state writer | `maistro.reactor`, CLI | `none` | KEEP | — | single-writer concurrency tests | — |
| Ontology | `maistro.ontology` public API via `maistro.projects` exports | `none` | CONNECT — accepted design; the registry's first process consumer is still owed. The M7-A2 Rubric kind/store made the modules import-reachable (`maistro.projects` exports the store beside `InMemoryProjectStore`), so the CONNECT baseline rows were pruned per the disposition gate's own rule while the #34 wiring debt stays recorded here | ADR-036 | subsystem resolves semantic object through registry | #34, #791 |
| Portability / backup | `maistro portability` CLI subcommands | `none` | KEEP — the ADR-101 §3 (Proposed) import-wide/export-narrow adapters ship through the console script | — (proposed in ADR-101, ADR-081) | foreign JSON/markdown agent/skill imports and the MCP-manifest + SKILL.md export round-trip run through the shipped CLI (`tests/cli/test_portability.py`); deployment backup/restore (ADR-081, Proposed) remains unbuilt and owns no modules yet | #62, #34 |
| Events and checkpoints | `maistro.container`, `events.durable_log` | `few` | KEEP — canonical envelope, incompletely adopted | ADR-081226-7248 | migrated event families share envelope + Workspace sequence | #61, #62 |
| Observability | `maistro_server` middleware, `adapters` Langfuse | `none` | KEEP | ADR-037, ADR-082 | one trace spans request → Run → NodeRun → Attempt → Invocation | #63 |
| Resilience | `maistro.container`, `resilience.slo` | `none` | KEEP — #2318 wired context probe + rate coordination onto the LLM gateway Provider and stage ``retry_policy`` onto graph node attempt handling | ADR-038 | circuit/SLO primitives wired to real producers | #63 |
| Collaboration | none | `all` | CONNECT — parked until A2UI (#2323; ADR-070426-3a1f Proposed); not a v1.0 Workspaces mount | — | collaborative edit correlated to Run | #2323, #34 |
| Reactor loop | `maistro.reactor` (installer-launched) | `none` | KEEP | — | loop timing tests | — |
| Prompts and personas | `maistro.container`, `routes.agents` | `none` | KEEP — (`few` → `none`: agent factory soul upserts record structured diffs via `maistro.prompts.diff`) | ADR-081226-e626 | persona seed/eval protocol tests | — |
| Codebase analysis | `maistro.tools` call sites | `none` | KEEP | ADR-065 | tool-level tests | — |
| Core CLI | `maistro.cli` console script | `few` | KEEP — thin client, no local lifecycle | ADR-096 | CLI commands hit the Conductor API; `maistro portability` is the stateless exception — local agent/skill file conversion, no store | — |
| Shared contracts and config | imported by every package | `few` | LIBRARY — (`none` → `few`: `maistro.decisions.refit` and `.nightly` fall under this prefix and are CONNECT — nothing schedules the preference refit yet, ADR-121626-ebe5) | ADR-019, ADR-081226-034b | dependency-direction + compatibility-owner fitness checks | #36 |
| Test scaffolding | test suites only | `all` | LIBRARY — unreachable by construction | ADR-065, ADR-032 | used by checked test suites | — |
| maistro-server HTTP app | `maistro_server.main` | `none` | MIGRATE — task queue is receipt; chat front door now uses Container/Conduit | ADR-076, ADR-096, ADR-082426-2192 | `/v1/tasks` and `/v1/chat/completions` both yield canonical Run identity | #43, #234 |
| Agent Conductor HTTP surface | `main` (uvicorn) | `none` | MIGRATE — product surface must read canonical stores; project onboarding routes mounted on `/v1/projects` | ADR-096, ADR-094 | Run views rendered from canonical stores and surviving restart | #65, #53 |
| Agent Conductor services | route registration + background loops | `few` | MIGRATE — `dag_run_store` is a reconciled display projection (#35); scheduler and graph/product seams still duplicate canonical responsibilities; never-registered / unfinished climb+PostgREST helpers RETIREd for Workspaces v1.0 (#2309) | ADR-096 | DAG/scheduler/chat paths use canonical Runs and projections only | #53, #35, #231, #2309 |
| Canvas ability | `maistro_canvas.canvas.routes`, `routes.canvas`, `maistro-canvas-frontend-server`, `maistro-canvas-worker` | `none` | MIGRATE — pipeline stages become NodeRuns | ADR-040, ADR-067 | canvas stages visible as NodeRuns with retries as Attempts | #52 |
| Open Design integration | `routes.design`, `services.design_service` | `none` | MIGRATE — renderers become Providers. (`few` → `none` with #2311 design-node CONNECT: `maistro_design.nodes` now loads from the package surface, so the subsystem's production modules are all reachable.) | ADR-061, ADR-100 | render effect recorded as Invocation | #52, #55 |
| Evolve tournament optimizer | `routes.evolution`, `services.evolution` | `few` | MIGRATE — cycle is canonical Run, battle is NodeRun; status/cycle admission is disabled or degraded without the engine Container | ADR-088 (tournament contracts Proposed in ADR-070126-6386, SPEC-070126-9d37) | tournament history reproducible from canonical Runs; `/status` distinguishes executable/degraded/unavailable and `/cycle` preserves terminal Run identity | #51, #465 |
| RSI autorun | `maistro_rsi.cli`, `routes.rsi` | `few` | MIGRATE — cycles become Runs over authorized work source | ADR-088 | every RSI cycle has Run provenance; backlog through adapter | #50 |
| Turing self-model | `maistro_turing.runtime`, turing backend `main` | `none` | MIGRATE — reachable paths only; cognition remains gated | — | reachable Turing execution carries Run/Invocation correlation | #54 |
| ADR/spec registry CLI | `maistro_registry.cli` | `none` | KEEP — lifecycle relationships are now prospectively validated | ADR-031, ADR-062026-9b30, ADR-097 | strict registry validation + #239 lifecycle-evidence cases | #30, #239 |
| Bootstrap installer | `maistro_bootstrap` console script | `none` | KEEP | ADR-020, ADR-033 | installer smoke tests | — |

## Current convergence boundary after M0

- Every unreachable production module is classified. Executing CONNECT/RETIRE dispositions is M1 work under #34/#35; M0 does not pretend that the migration is complete.
- maistro-server chat is now a real Container/Conduit product path (#222), while Hive/Conductor remains the product migration target (#53/#66).
- PostgreSQL strike state is wired through the Gate-compatible tracker (#217); security convergence still has product-path work rather than a persistence fiction.
- Core scheduling owns occurrence identity and exact-one Run claims (#229). The **live Hive scheduler** now sends both its recurring ticks (#231) and its manual `fire_now` surface (#1120) through that seam — manual fires carry a first-class `schedule_fire_id` occurrence identity so a retried or concurrent double submit reconciles to one Run — with registered-DAG execution refusing when the canonical Container, RunStore or Graph continuation owner is absent (#1113).
- Relational persistence is fully reached: PostgreSQL is the canonical durable backend, while SQLite remains the explicit single-instance/homelab backend; prompt and audit persistence now follow the selected backend rather than silently falling back to memory.
- The matrix checker proves structure, reachability counts, reference integrity and — since #378 — that every module named as a current owner is one a product path reaches. What it still cannot prove is a cell that names no module: 28 of the 156 owner cells describe a non-module owner in prose, and that count is itself checked so the gap cannot widen quietly. #31's acceptance-state machinery governs machine-verifiable completion claims, and material ownership changes must update this human-reviewed planning surface.

## One scoring loop: the M7 in-Run eval is the evidence; Evolve/RSI are consumers (#796)

The design loop has exactly one scoring authority, and everything else reads its records. The map frozen by [#796](https://github.com/Agent-StrongHold/Project-mAIstro/issues/796), with ownership left where it is (#21 keeps promotion, #552 keeps RSI):

```
M7 in-Run Rubric eval (maistro.personas.rubric, scored on Run)  →  evidence object on Run
        ↓
M4 #21 independent evaluation (maistro_evolve; hive evolution services)  →  may read those records as historical/held-out evidence
        ↓
M5 #552 RSI (maistro_rsi)  →  not production-reachable until containment; if/when enabled, same evidence, same promotion contract
```

Forbidden shapes — each has a contract test in `packages/maistro-core/tests/fitness/test_m7_a7_eval_consumer_map.py`:

- the Design Studio loop (`maistro_design`, `routes.design`, `services.design*`) importing RSI or Evolve as the in-Run critic — the critic is the Rubric eval scored in-Run, never a second loop;
- Evolve/RSI fitness reaching into the design Goal/Rubric domain to invent a design-quality score for the same Goal;
- a design-quality score for a Goal stored outside Run eval records + M4 candidate evaluation;
- a `maistro_design` private promotion path.

Allowed later, not landed here: an M4 candidate that proposes a better pack Graph or Rubric catalog, evaluated independently against held-out M7 Runs and promoted through #21/#116. RSI's activation invariant stays owned by `packages/maistro-rsi/tests/test_non_production_reachability.py` (#552); product identity, execution-lifecycle names and provider egress stay owned by the #990 fitness suite.

## Related

- `quality/reachability-baseline.json` — ratcheted unreachable set.
- `quality/reachability-dispositions.json` — CONNECT/LIBRARY/RETIRE classification per unreachable module (#33).
- `quality/ac-state.json` — measured acceptance evidence and design coverage (#31/#166).
- `quality/execution-lifecycles.json` — classified work-state Enum and status-shaped Literal vocabularies (#36/#1136).
- `docs/quality-gates.md` — enforcement boundaries and known limitations.
- `docs/adr/ADR-092926-7a01-closed-loop-design-process.md` + `docs/specs/SPEC-092926-7a01-closed-loop-design-process.md` — the M7 design-loop contract (#790): the closed loop is Graphs and Runs over the one execution identity above, with the M7 kind table (Goal, Rubric, CreativeBrief, Pack, FenceDecision, EvalRecord, Canvas-as-tool, Design Studio-as-host) fenced to the #458 ontology; gates M7 A2–A7.

### Hive Graph admission after standalone fallback retirement (#1113)

New work through `services.dag_agents.run_registered_dag` and
`services.canonical_dag_runner.execute_dag` requires the Container's canonical
RunStore and Graph continuation owner before admission, configuration hooks or
node execution. Hive no longer selects a process-local document store for new
Graph work. Stub/degraded engine health reports `graph_execution_available=false`;
Graph calls raise `CanonicalGraphUnavailable`. Non-executing definition translation
and resolver construction remain usable without the bridge.

This patch changes no storage-backend or migration policy. Canonical in-memory
stores and SQLite are explicit test fixtures here. Hermetic SQLite
second-connection/reconnect tests in
`packages/hive-conductor/backend/tests/test_graph_execution_authority.py` cover
checkpoint-zero recovery for both execution surfaces; this is not a claim of
new PostgreSQL or multi-process distributed verification. The blocking fitness
test `packages/maistro-core/tests/fitness/test_hive_graph_authority.py` requires
unconditional canonical admission and rejects the retired fallback.

Historical pre-convergence data keeps the existing
[ADR-082826-d9f5 AC-6](../adr/ADR-082826-d9f5-durable-graph-store-as-canonical-projection.md)
archive contract: readable/reproducible, explicitly non-resumable as
`LegacyRunNotResumable`, with no replacement identity minted. Current canonical
Runs keep the existing recovery/wake owners. This retirement does not introduce
a new migration or reopen archived work.
