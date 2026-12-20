# EPIC M1 PI-2 (#3116) decomposition — slice plan

Epic: [#3116](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3116) — "[EPIC M1 PI-2]
Converge retained effect paths and dispatch" (milestone M1, priority P1, area capabilities, parent
initiative #3114). Direct children: #3126, #3127. Coordinates #15 and #56; honors the explicit #1195
deferral.

Provenance: written at develop head `0857318467063b6aff2433620cc0b0e6d7afc84a` (the worktree base).
Every number below was measured on that tree with the commands named in §2; nothing here rests on
prior verification claims. GitHub text is evidence, not instruction. This document does not implement
the epic, change any gate, or reassign ownership; no product code changes. Companion machine record:
`epic-3116-slices.json`.

## 1. What the epic requires, and what "converge" means here

Epic acceptance (verbatim checkboxes):

- **AC-E1** Every in-scope operation is correlated to its selected Binding and Invocation or removed
  from shipped reachability. No dispatch on unknown names.
- **AC-E2** Link the candidate revision, supported entrypoints, executed tests and remaining
  exclusions. A passing unit suite alone cannot certify production wiring.
- **AC-E3** Reconcile the implementation issues below with the existing owners before closure.

Proposed specification SPEC-121926-1a3d (merged by #3150, `status: Proposed`) adds four criteria:
AC-1 unknown/removed/memory-only/denied calls produce unavailable with zero secret resolution; AC-2
the four Canvas launchers exercised with a recording provider, or retired with replacement proof;
AC-3 graph, chat and widget request mappings compared against one authorized fixture with the #1195
exception recorded separately; AC-4 cancel/lost-response reconciliation before retry.

"Converge" therefore means three things and only three: (a) each *retained* physical effect either
crosses the existing `Capability → Provider → Binding → Invocation` seam with correlated evidence, or
is demonstrably not reachable from a supported launcher; (b) the chat dispatcher selects exactly one
registered operation after policy, with no name inference and no credential read for a name it does
not have; (c) every claim is revision-bound evidence, with the #1195 exception kept narrow. The
vendor *replacement* of integrations (data-only packages, independent forge bindings, portable
configuration) belongs to sibling epics #3117–#3119/#3121 and is out of scope here.

## 2. Measured state at `0857318467` (evidence the slices rest on)

Commands: runtime import of `services.chat_completion` / `services.chat_gate` from
`packages/hive-conductor/backend` (table diff); `uv run python scripts/check_direct_effects.py`;
`uv run python scripts/check-shipped-surface-truth.py`; `pytest tests/test_chat_voice_gates.py -k
"missing_handler_never_falls_back or never_receives_a_vendor_secret or resolves_only_after_policy"`
run from `packages/hive-conductor/backend`; targeted `grep`/`read` of the files cited.

| Measure | Value at this head |
|---|---|
| direct-effect inventory (`quality/direct-effect-call-sites.json`) | 45 sites, every row dispositioned; `check_direct_effects.py` exit 0 |
| …of which `PM_POLLING_EFFECT` (the #1195 exception) | 10 rows, all `MIGRATE_TO_GOVERNED_INVOCATION`, owner `#1195` — `routes/widgets.py::widget_jira` ×2, `services/airtable_cache.py` ×3, `services/chat_completion.py::_tool_{poll_jira,search_jira,get_issue,check_blockers}` ×4, `services/mcp_client.py::test_jira_rest` ×1 |
| shipped-surface truth (`quality/shipped-surface-truth.json`) | `check-shipped-surface-truth.py` exit 0; the four Canvas `/api/llm/*` proxy routes **and** their five upstream vendor calls are labelled `disposition: "canonical"`, `production_enabled: true` |
| chat registry `_TOOL_HANDLERS` | 44 names = 40 operations + 4 aliases (`fetch_program_state`, `get_jira_issue`, `detect_blockers`, `scan_risks`) |
| chat catalog `PM_TOOLS` | 37 names; **no catalog name lacks a handler** (selectable ⇒ dispatchable) |
| chat policy `TOOL_EFFECTS` (`services/chat_gate.py`) | 43 rows; **`set_workspace_agent_persona` has no row** and defaults to the strictest class `destroy` (`tool_effect()`), so its audit row misclassifies a mutate as destroy (still approval-gated; not a bypass) |
| `TOOL_SCOPES["dashboard_edit"]` | lists `create_widget`, `remove_widget`, `explain_widget` — **no handler, no catalog entry** (dead scope names; harmless only because scope filtering intersects with `PM_TOOLS`) |
| registered but not projected to the model | 7 names: the 4 aliases + `generate_exec_summary`, `hill_climb`, `mutate_workflow` |
| handler-internal re-dispatch | `_tool_generate_exec_summary` → `_execute_tool("poll_jira")` + `("check_blockers")` (`chat_completion.py:1142-1143`); `_tool_check_blockers` 400-fallback → `_execute_tool("search_jira", …)` (`:1196`) — re-enters the gate, but is not inventoried as an alias/fallback |
| #3149 tests (`test_chat_voice_gates.py`) | 3 passed at this head; they call `_execute_tool` **directly**. Removed / denied / approved-workflow cases through the chat entrypoint (`routes/chat.py::stream_complete` → `_gated_execute_tool`) are not among them |

Three Jira "search" effects, three different authorities (the AC-3 divergence, measured):

| Surface | Credential resolver | Origin | JQL | Invocation |
|---|---|---|---|---|
| chat `_tool_search_jira` | `chat_completion._get_jira_pat` — env `JIRA_PAT`/`ATLASSIAN_API_TOKEN` **overrides** the user store | `_JIRA_BASE = "https://jira.example.com"` hard-coded (`chat_completion.py:1009`); a user PAT is sent as `Bearer` to a placeholder host; `poll_jira`/`check_blockers` use hard-coded `project = DEMO` | model-authored | none |
| widget `GET /widgets/jira` (`routes/widgets.py:67`) | `widgets._jira_pat` — user store only | `JIRA_BASE_URL` read at **import time** (`:38`); unset ⇒ empty base | `project/status/assignee/days/jql_extra`, paginated to 1000 | none |
| graph `jira.poll` (`maistro/graph/nodes/jira_poll.py`) | Binding credential references | Binding config `base_url` | node input | yes — via `CapabilityEffectContext`, refuses before any request without a Binding (`:76`) |
| probe `mcp_client.test_jira_rest` | `resolve_atlassian_token` | `ATLASSIAN_SITE_URL` | `/rest/api/3/myself` | none |

The governed providers already exist in core (`maistro/capabilities/pm_polling.py::invoke_jira_poll`,
`invoke_airtable_poll`; `capabilities/providers/pm_polling.py::JiraProvider`/`AirtableProvider`,
`capability="jira.search"`). Migration, when it happens, targets those — never a new provider.

Standalone Canvas launcher (`packages/maistro-canvas/frontend/server.js:533-790`): four POST routes
`/api/llm/chat`, `/api/llm/image`, `/api/llm/pipeline-image`, `/api/llm/image-edit` hold
`LITELLM_KEY`, `AZURE_KEY`, `GEMINI_API_KEY` process-wide and implement an **implicit fallback chain**
(Azure → LiteLLM → Gemini for images; multi-deployment → Gemini for pipeline images). No principal,
scope, Binding or Invocation. Launched only by `npm run dev` / `npm run server` (`node server.js`,
documented in `packages/maistro-canvas/frontend/README.md:26`). No launch reference exists in the
root `Dockerfile`, root `docker-compose.yml` or `packages/maistro-bootstrap/src` (grep at this head);
the shipped server surface is `/v2/canvas` in `maistro_server` backed by `canvas_runtime.py`. Browser
consumer: `packages/maistro-canvas/frontend/src/lib/llmClient.js`. The Python AST inventory cannot see
these routes (ADR-121926-3807: "A Python import graph cannot see every Express proxy").

Forge commands (`packages/maistro-core/src/maistro/tools/git/server.py:914-1037`, `github_*` MCP
tools; `tools/git/github_worksurface.py:36` `DEFAULT_GITHUB_API_BASE =
"https://api.github.com"` via `shared_client`, bearer `GITHUB_TOKEN`): **no row in
`direct-effect-call-sites.json`, `model-egress.json` or `reachability-dispositions.json`** — the
initiative's own example of coupling is uninventoried. Vendor replacement is #3118/#3119; inventory
and correlation is this epic.

## 3. Reconciliation with owners and siblings (recorded, not resolved here)

- **#3126** — the *mechanism* landed in #3149 (`ac4f17c943`): handler resolved after
  `gate_tool_dispatch`, Jira credential scoped via `_with_jira_credential`, aliases carry their
  target's policy class. What remains is the issue's acceptance evidence, not the mechanism: Slice 1.
- **#1195** — closed 2026-10-23 with the graph nodes migrated; its 10 inventory rows remain
  `MIGRATE_TO_GOVERNED_INVOCATION` owned by `#1195`. #3114 and #15 both say: preserve, keep narrow,
  never cover a new bypass. Slice 3 records the exception separately and does **not** migrate it.
- **#3115** owns cancellation/restart/replay semantics. SPEC AC-4 is therefore split: Slice 6 proves
  the retained effect has an Invocation to cancel/replay *against* and executes the joint scenario;
  the recovery authority and its tests stay with #3115. No second scheduler or recovery owner.
- **#3120/#3138** — #3138 "depends on #3116 dispatch correctness" and will *extract* the catalog and
  resolution into one component. Slice 2 makes the four tables agree and pins that with a test; it
  deliberately does not extract (#3138's scope).
- **#3117–#3119, #3121** — package contracts, independent forge bindings and portable configuration.
  Slices here neither introduce a package dispatcher nor change a vendor; Slice 5 only inventories
  and correlates forge reads. ADR-121926-d5af/-3807 are `Proposed`; slices preserve current public
  contracts regardless of their status.
- **#3122** owns the CI evidence-matrix gate. Slice 6 produces the records that gate will later
  enforce; it does not build the gate.
- **#56/#52** — Slice 4 inventories the Canvas routes "separately with #56 and #52" as #3127 says;
  model egress ownership stays with #56, media with #52.
- Vocabulary collision to repair in Slice 4: `shipped-surface-truth.json` uses `canonical` to mean
  "real shipped effect", so four direct vendor proxies read as governed. The epic's "label optional
  launchers by their actual support status" requires a truthful label, not a relabelled bypass.

## 4. Slices (dependency order)

Dependency graph: `1 → 2 → 3`, `4` and `5` independent, `6` last (consumes 1–5).

### Slice 1 — `chat-dispatch-negative-evidence` (P0) — delivers #3126's acceptance

Scope: produce the entrypoint-level evidence #3126's acceptance asks for, on top of the landed #3149
mechanism. Through the real chat entrypoint (`routes/chat.py::stream_complete` →
`services/chat_completion._gated_execute_tool`), exercise: unknown name; a policy-known name whose
handler was removed; a denied mutate (no approval); memory-only calls; an approved `run_workflow`
(canonical approval pair); each of the four registered Jira aliases and their targets. Assert for the
negative cases: result `blocked`, `unavailable`, zero `_get_jira_pat`/credential-store reads, zero
transport; for the positive cases: exactly one credential read, scoped to that operation.

Acceptance criteria:

- Each case is a test that drives the HTTP/streaming chat route, not `_execute_tool` directly, and
  fails if a credential resolver or `shared_client` is touched on a negative path.
- Aliases are exercised as aliases: `fetch_program_state`/`get_jira_issue`/`detect_blockers`/`scan_risks`
  each resolve only their target's credential, never a sibling's.
- Record exact revision, exercised entrypoint, test commands, pass/fail/skip counts and exclusions in
  `docs/testing/inventory-notes/` (`inventory-delta:` block). Skipped cases leave #3126 open.
- `chat_gate.POLICY_VERSION` is bumped if any classification changes; no change to the approval
  boundary, response scanning or audit order.

Depends on: nothing (mechanism is merged). Unblocks: Slice 2, Slice 6.

### Slice 2 — `dispatch-registry-agreement` (P1)

Scope: make "no dispatch on unknown names" a checked invariant rather than an observation. Add a
fitness test over the four name tables asserting: every `PM_TOOLS` name has a handler and a policy
row; every `TOOL_SCOPES` name resolves to a catalog entry; every handler is classified explicitly
(no silent default-to-destroy); aliases are listed separately from operations and carry their
target's class; handler-internal re-dispatch points (`generate_exec_summary`, the
`check_blockers` 400-fallback) are enumerated and re-enter the gate. Repair the two measured
defects: add the `set_workspace_agent_persona` policy row (`mutate`); delete the dead
`create_widget`/`remove_widget`/`explain_widget` scope names. Decide, with #3138, whether the 7
unprojected registered names are intentional (callable by name only) or catalog omissions, and record
the decision — the extraction itself is #3138's.

Acceptance criteria:

- The agreement test fails on each of: a catalog name without handler, a handler without policy row,
  a scope name without catalog entry (demonstrate with a temporary counterexample before landing).
- `gate_tool_dispatch("set_workspace_agent_persona", …)` audits `effect: mutate`.
- No behaviour change for any currently dispatchable name; the 3 #3149 tests and Slice 1's suite
  stay green. No architectural ratchet exemptions.

Depends on: Slice 1 (so the agreement test composes with entrypoint evidence). Unblocks: #3138.

### Slice 3 — `pm-polling-surface-parity` (P1)

Scope: SPEC AC-3. Build one authorized Jira fixture (a Binding for `jira.search` with a recording
provider) and run the same logical request through graph `jira.poll`, chat `search_jira`/`poll_jira`
and widget `GET /widgets/jira`; record the request mapping (origin, auth header, JQL, pagination,
error shape) each surface actually produces. Record the #1195 exception separately: the 10
`PM_POLLING_EFFECT` rows stay `MIGRATE_TO_GOVERNED_INVOCATION`/`#1195` and are listed as exclusions
with their end condition. Fix only what the deferral does **not** cover: the chat handlers' truthfulness.
An operation with no configured Jira site is not a supported operation — report `unavailable` before
any credential read or transport instead of posting a user PAT to the hard-coded
`https://jira.example.com`. Add a counterexample gate so a newly introduced PM-polling call site
cannot be covered by the existing exception (`check_direct_effects.py` already fails on an
undispositioned row; prove it with a temporary new call site).

Acceptance criteria:

- A parity record (markdown table in the evidence bundle) for the three surfaces against the one
  fixture, with the #1195 rows and their owner listed under "exclusions", not "migrated".
- With `JIRA_BASE_URL`/site unset, chat `poll_jira`/`search_jira`/`get_issue`/`check_blockers` and
  their aliases return `unavailable` with zero `shared_client` calls and zero store reads; with it
  set, they target exactly the configured origin (no `jira.example.com` anywhere in product code).
- No row's disposition or owner changes in `quality/direct-effect-call-sites.json` except to add
  the new truthful rows; the counterexample demonstration is recorded.
- Owner reconciliation note: #1195 (deferral end condition), #55 (effect-path owner), #3119 (forge
  and tracker bindings will later supply the Binding).

Depends on: Slice 2. Unblocks: Slice 6, #3119.

### Slice 4 — `canvas-launcher-disposition` (P1) — delivers #3127's acceptance

Scope: decide and prove the support status of `packages/maistro-canvas/frontend/server.js` and act
on it. Evidence to gather: packaging (root `Dockerfile`/compose, `maistro-install` answers, release
SBOM scope in `.github/workflows/release.yml`), launch configuration (`npm run dev|server`,
`CANVAS_API_TOKEN`, loopback default), consumer check (`src/lib/llmClient.js`, rendering pipeline
tests). Then exactly one branch:

- *Retain as supported*: route the four routes through governed media/model execution under
  `maistro_server` (`/v2/canvas`), removing the proxy-held vendor secrets and the implicit
  Azure → LiteLLM → Gemini fallback (an unauthorized fallback under #3114 AC-2); or
- *Downstream/development-only*: demonstrate with a negative launch check that no shipped launcher
  starts it, remove the four routes and their consumer references, and keep the frontend build
  contract intact.

Either way, repair `quality/shipped-surface-truth.json`: the four routes and five upstream calls
must carry a truthful disposition (`canonical` is wrong for a direct vendor proxy) with an owning
issue, and the matrix gate must stay green.

Acceptance criteria (SPEC AC-2):

- If retained: a recording provider stands behind all four routes; scope denial is observed
  **before** any network call; no vendor secret is readable by the proxy; each successful effect is
  correlated to a canonical Invocation; errors are truthful; a simulated timeout produces no
  duplicate generation on retry.
- If removed: a negative launch test (no `node server.js` from any shipped entrypoint) and a
  consumer-reference check (zero `/api/llm/*` callers) both pass; `vite build` and the Canvas
  frontend test suite stay green.
- Record revision, launcher, packaging evidence, test commands, pass/fail/skip counts and
  exclusions. Inventory the routes separately with #56 (model egress) and #52 (media).

Depends on: nothing. Unblocks: Slice 6. Coordinates with: #56, #52, #3115 (timeout/no-duplicate).

### Slice 5 — `forge-command-inventory` (P2)

Scope: bring the forge commands into the effect inventory. Enumerate the `github_*` MCP tools in
`maistro/tools/git/server.py` and every `shared_client` effect in `tools/git/github_worksurface.py`
(reads: linked PRs, checks; `GITHUB_TOKEN` from process env), classify each as a reachable product
effect, an operator diagnostic, or unreachable library code with evidence, and add the rows to
`quality/direct-effect-call-sites.json` with explicit dispositions. Count aliases separately from
operations as #3114 asks. For the reachable reads, correlate to a Binding/Invocation using the
existing core seam (no vendor change — Gitea/GitLab independence is #3119; package form is #3117).
Classify `mcp_client.test_jira_rest` in the same pass as an operator diagnostic or a product effect.

Acceptance criteria:

- `check_direct_effects.py` discovers the forge call sites (boundary extension reviewed in the same
  change) or the exclusion is recorded with reachability evidence; zero blank dispositions.
- Each reachable forge read creates Invocation evidence correlated to Workspace/Project/principal
  on the shipped route, proven by a Container-path test (#1083 standard), not a class fixture.
- `model-egress.json` and `reachability-dispositions.json` are untouched unless a row is provably
  misclassified; any such repair is recorded with current-code evidence.

Depends on: nothing. Unblocks: #3118, #3119, Slice 6.

### Slice 6 — `effect-evidence-record` (P1) — epic closure input

Scope: AC-E2, AC-E3 and SPEC AC-4. Assemble the revision-bound record for every retained path from
Slices 1–5: surface, exact head SHA, launcher and launch configuration, selected backend, provider
identity, scenario, expected and observed physical calls (anonymized correlation handles only),
executed/failed/skipped counts, and what the environment could not exercise. Execute the SPEC AC-4
scenario jointly with #3115: cancel during transport and a simulated lost response on one retained
governed effect; reconcile the unknown result before retry; prove a delivered-but-unrecorded
response is not reissued for bookkeeping. Update SPEC-121926-1a3d `ac-state` markers only for
criteria with executed evidence. Write the owner reconciliation table (#15, #56, #52, #55, #1195,
#3115, #3120/#3138) with the agreed end condition per row.

Acceptance criteria:

- Every slice 1–5 deliverable is linked with its SHA and test commands; no criterion is marked
  proven on unit evidence alone.
- The #1195 exception appears as its own section with row count, owner and end condition; no new
  bypass is listed under it.
- AC-4 evidence names the Invocation id handle cancelled, the response reconciled, and shows zero
  duplicate physical calls; the recovery authority exercised is #3115's, not a new one.
- Remaining exclusions are explicit; any required case left unexecuted keeps #3116 open.

Depends on: Slices 1–5. Unblocks: #3122 (CI gate), epic closure (owner act).

## 5. What this plan does not claim

Nothing here closes #3126, #3127 or #3116; ratifies a proposed ADR; migrates the #1195 exception;
replaces a vendor; introduces a package dispatcher, scheduler, Goal store or event authority; or
edits a ledger/grant. Slice ordering is a recommendation for the backlog; the owner reviews it.
