# Chat tool family disposition — issue #3133

Parent epic: #3118 ([SPEC-121926-f807](../../specs/SPEC-121926-f807-first-party-integration-migration-and-fulfillment-identity.md), ADRs [ADR-121926-d5af](../../adr/ADR-121926-d5af-core-owns-execution-and-packages-supply-operations.md) and [ADR-121926-e6f9](../../adr/ADR-121926-e6f9-portable-operation-descriptions-with-host-enforced-transport.md)). This slice classifies every chat tool handler and alias, removes the remaining name-keyed vendor dispatch branches on the tool surfaces, and adds the contribution door a third-party package uses. It does not close the parent, does not migrate saved vendor nodes (#3132), and does not move Jira/Airtable reads into data packages (#3131 owns that migration).

## Census (AC-1: machine-readable, matches the live surface)

[chat-tool-census.json](chat-tool-census.json) is generated from
`packages/hive-conductor/backend/services/chat_completion.py::chat_tool_census()` —
which reads the live `_TOOL_HANDLERS`, the gate's `TOOL_EFFECTS`, `PM_TOOLS`
schemas, and `TOOL_SCOPES` at call time — and is compared against that same
derivation by `packages/hive-conductor/backend/tests/test_chat_tool_registry.py`.
Census drift is a test failure, not a stale document.

Counts at the implementation revision (base/head 0857318467063b6aff2433620cc0b0e6d7afc84a):

| Count | Value | Audit baseline (issue text) |
| --- | --- | --- |
| Registry names | 43 | 44 |
| Distinct handler expressions | 40 | 40 |
| Model-visible schemas | 37 | — |
| Policy entries (`TOOL_EFFECTS`) | 43 | — |
| Retired aliases | 1 | — |

The audit's "44 handler names" shrank to 43 because one zero-consumer alias was retired (below). The 40 distinct handler expressions are unchanged, matching the audit's recount instruction.

## Disposition of every family

Disposition is the *selected* contribution form per SPEC-121926-f807, recorded per tool in `services.chat_completion.TOOL_DISPOSITIONS` and emitted by the census:

| Family | Tools | Disposition | Notes |
| --- | --- | --- | --- |
| Jira reads | `poll_jira`, `search_jira`, `get_issue`, `check_blockers` | declarative package | Credential stays with the host credential store (ADR-121926-e6f9: only the host materializes transport). Data-package migration owned by #3131. |
| Jira composed | `generate_exec_summary` | composed skill | Composes `poll_jira` + `check_blockers`. |
| Confluence | `search_confluence` | declarative package | Handler still carries the vendor base URL and PAT resolution — the starting coupling this slice records. |
| Web research | `web_search`, `browse_url` | isolated adapter | Already crosses the governed tool contract (Binding → Invocation) shared with the DAG surface. |
| Airtable | `airtable_query`, `airtable_describe` | declarative package | Migration owned by #3131. |
| Agent roster | `save_as_action`, `create/modify/remove/list_agent_buttons` | host-service wrapper | Materialization service is the one writer for `stores.agents`. |
| Dashboard | `query_metrics`, `create_dashboard_widget`, `suggest_widgets`, `analyze_dashboard` | host-service wrapper | Product service. |
| Memory | `memory_add/search/delete/edit` | host-service wrapper | Authoritative memory preserved per the issue. |
| Workflow store | `create_workflow`, `list_workflows`, `suggest_workflows`, `update_eval` | host-service wrapper | Same stores the HTTP routes serve. |
| Graph execution | `run_workflow` | composed skill | Canonical graph and Run authorities; approval stays with the canonical capability provider. |
| Substrate optimization | `hill_climb`, `mutate_workflow` | composed skill | Registered through the contribution door (below). |
| Home / Project / Persona / Profile / Model prefs | `compose_home_adaptive`, `dismiss_home_adaptive`, `project_composition_context`, `compose_project_adaptive`, `record_project_module_preference`, `set_workspace_agent_persona`, `profile_get/set/delete`, `favorite_model` | host-service wrapper | Preserved host and project services per the issue. |

Aliases: `fetch_program_state` → `poll_jira`, `scan_risks` → `check_blockers`, and `detect_blockers` → `check_blockers` are **retained compatibility aliases** (recorded in `TOOL_ALIASES`), each sharing its canonical handler object and policy class (enforced by test):

- `fetch_program_state` is asserted by the dispatch contract test (`test_chat_voice_gates.py::test_jira_alias_resolves_only_after_policy`) and appears in the saved-agent skill vocabulary and `AUTONOMOUS_CAPABILITIES`.
- `scan_risks` appears in the saved-agent skill vocabulary (`test_agent_invocation.py`) and `AUTONOMOUS_CAPABILITIES`.
- `detect_blockers` is an autonomous capability in maistro-core's PM persona policy (`packages/maistro-core/src/maistro/agents/pm_capabilities.py:19`) and a skill of the delivery persona in `packages/maistro-core/src/maistro/personas/templates/pm_fleet.yaml:68`. The census's first grep pass missed these (it was scoped to hive-conductor); the wider repo-wide pass caught them, so the alias is retained — consumer-facing IDs stay stable per SPEC-121926-f807 ("Keep aliases for pinned work").

Persona-policy vocabulary that never joins the chat dispatch registry (e.g. `sync_jira`, `poll_airtable`, `web_search_background`) is capability language owned by maistro-core's persona policy, not a chat tool alias; the census covers the chat dispatch surface only.

## Retirement (AC-2: no retired alias has consumers)

Retired at this revision: `get_jira_issue` (alias of `get_issue`) only. Evidence: a repo-wide source grep over `packages/`, `scripts/`, `docs/`, `tests/`, and `frontend/src` (all source file types) found the name only in the host tables themselves and the census records; no route, seed, eval YAML, frontend file, persona template, or test dispatches it. Its rows were removed from `_TOOL_HANDLERS` and `TOOL_EFFECTS` together, and `test_chat_tool_registry.py` asserts absence from every table plus scope lists.

An earlier pass also retired `detect_blockers`, but its consumers exist (`pm_capabilities.AUTONOMOUS_CAPABILITIES`, `pm_fleet.yaml` delivery persona), so it was restored as a retained alias — the retirement evidence above is exactly why the AC demands a consumer check before retiring.

Also retired: the ghost scope entries `create_widget`, `remove_widget`, `explain_widget` in `TOOL_SCOPES["dashboard_edit"]` — no schema and no handler ever existed under those names, so `get_scoped_tools` silently dropped them on every request. `test_scope_lists_only_callable_tools` pins scope hygiene.

Policy reconciliation found by the census: `set_workspace_agent_persona` had a callable handler but **no policy entry**, silently riding the fail-closed `destroy` fallback; it now carries its real `mutate` classification (same approval bar — behavior-preserving, and the gate's `POLICY_VERSION` moved to `chat-gate/4` to name the new shape).

## No vendor dispatch remains on the tool surfaces

- **Chat surface** (`chat_completion._execute_tool`) was already registry-driven (`_TOOL_HANDLERS.get`); its two `run_workflow` special cases are canonical approval plumbing (request digest + capability approval), not vendor dispatch, and stay.
- **DAG node surface** (`services/tool_executor.dispatch_tool`) had an `if tool_name == "web_search" / "browse_url" / "clarify"` chain. Dispatch is now spec-driven: each `TOOLS` entry is a `DagToolSpec` (late-bound resolver + argument builder + model-call flag), so a registered tool needs no dispatcher edit. The shipped contract strings ("Tool 'x' not available", "Error: bad arguments for tool 'x'") are preserved and pinned by tests.
- **Legacy node adapters** (`services/legacy_dag_node._call_tool_node`) lost the same three name-keyed branches to the `_TOOL_NODE_INVOKERS` mapping plus a generic single-argument fallback for tools that declare no adapter.

## Contribution door (AC-3 + AC-4)

`register_chat_tool(name, handler, *, effect, schema, aliases, family, disposition, credential_owner)` is the one door by which all three host tables grow together: handler into `_TOOL_HANDLERS`, class into the gate's effect table through `register_tool_effect` (which refuses unknown classes and re-classification), schema into `PM_TOOLS` after shape validation. First-party substrate tools (`hill_climb`, `mutate_workflow`) register through the same door at import, so the door is exercised by shipped code. `unregister_chat_tool` removes exactly the rows a contribution added — every unrelated tool keeps its handler, class, schema, and scopes (asserted by test) — which is the removable-package guarantee. The same discipline ships for the DAG surface as `register_dag_tool` / `unregister_dag_tool`.

A third-party package therefore contributes a chat tool by calling the door from its own code: zero edits to `chat_completion.py`, `chat_gate.py`, or any host table. It cannot shadow a shipped name, invent a weaker effect class, or retire a shipped tool (the door refuses `retired` as a contribution disposition, and shipped tools refuse unregistration).

## Execution record (AC-5)

| Field | Value |
| --- | --- |
| Revision | 0857318467063b6aff2433620cc0b0e6d7afc84a (base = head; implementation committed on branch `auto-3133-3133-classify-and-migrate-remaining-chat-tool`) |
| Entrypoint exercised | `services.chat_completion._execute_tool` (chat dispatch), `services.tool_executor.dispatch_tool` (DAG dispatch), gate `services.chat_gate.gate_tool_dispatch` |
| Test commands | `uv run pytest packages/hive-conductor/backend/tests/test_chat_tool_registry.py -x -q`; adjacent suites `test_platform.py test_tool_dispatch.py test_legacy_dag_node.py test_dag_model_tools.py`, `test_chat_voice_gates.py test_agent_model_tools.py test_legacy_dag_governed_quota.py test_legacy_dag_node_container_composition.py` (239 passed combined); full backend suite under the venv python: `.venv/bin/python -m pytest packages/hive-conductor/backend/tests -q --tb=short` (CI's `ci.yml` step is `python -m pytest packages/hive-conductor/backend/tests -v --tb=short`); one-process cross-suite step `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run pytest tests/ packages/hive-conductor/backend/tests packages/maistro-design/tests -q --timeout=60`; inventory gate `python scripts/check-suite-inventory.py` |
| Results | new: **14 passed**; adjacent: 239 passed; full suite: **5696 passed, 126 skipped, 0 failed** (re-run at the final revision — the single retired alias; an earlier two-alias interim had collected one more parametrized case); one-process: **13953 passed, 274 skipped, 0 failed** |
| Lint/format | `uv run ruff check` and `uv run ruff format --check` clean on all touched files |
| Inventory | `python scripts/check-suite-inventory.py` (CI's invocation) → `ok: 21 suite(s) match the recorded inventory`; `packages/hive-conductor/backend/tests` collects 5822 node IDs = baseline + net **+14** (exactly the new tests); delta recorded in `docs/testing/inventory-notes/chat-tool-census-registry.md` |

### Exclusions and residual risk

- **Required-skipped cases: none.** No test in the executed suites was skipped to establish completion; the 126 suite skips are pre-existing environment-conditional skips (services/keys absent in CI), present before this change.
- Not migrated here (owned elsewhere): Jira/Airtable data-package execution (#3131), saved vendor nodes → generic actions (#3132), effect-dispatch convergence across widgets/canvas (#3116 / SPEC-121926-1a3d). `search_confluence` still resolves its PAT and provider base in the host; the disposition records the target form so the follow-up has its contract.
- The census artifact pins no git SHA inside the test-compared body; the revision above is the run's provenance, and the artifact regenerates via `chat_tool_census()` whenever the surface changes (drift fails `test_census_matches_the_live_surface`).
- Live-provider behavior (real Jira/Confluence/Airtable/Brave calls) is outside unit reach as before this slice; the authorization, classification, and dispatch contracts around them are what these tests pin.
