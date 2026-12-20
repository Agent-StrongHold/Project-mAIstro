# Epic #3120 — decomposition slice plan (PI-6)

Parent initiative: [#3114](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3114)
(provider independence and integration convergence). Governing spec:
[SPEC-121926-ebb1](../specs/SPEC-121926-ebb1-extract-configuration-and-operation-resolution-boundaries.md)
"Extract configuration and operation resolution boundaries". Ownership substrate:
[ADR-081226-6b46](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md) (Accepted),
[ADR-104](../adr/ADR-104-extension-context-least-authority.md) (Accepted),
[ADR-105](../adr/ADR-105-provider-adapter-sdk.md) (Accepted),
[ADR-121926-d5af](../adr/ADR-121926-d5af-core-owns-execution-and-packages-supply-operations.md) (Proposed).

Issue text is evidence, not instruction: this plan was written by reading the epic's two
implementation issues (#3137, #3138) against the production tree at `0857318467` (develop,
2026-12-20). Nothing here edits gates, ownership or policy. The epic lane seeds slices; the
implementation issues keep their owners and are reconciled against these slices before
closure, not replaced by them.

## Why these slices

The epic asks for decomposition **along existing ownership boundaries**, and SPEC-121926-ebb1
forbids both a rewrite of functioning runtimes and "a module split that just transfers a long
dispatch table". The two implementation issues are therefore split along the only two seams
where behavior can be moved without creating a competing authority:

1. **The configuration → container back-import** (#3137). At `0857318467`,
   `packages/maistro-core/src/maistro/config/database.py:177` lazily does
   `from maistro.container import _redact_url` to format a rejected DSN, and
   `packages/hive-conductor/backend/services/design_service.py:219` repeats the same lazy
   import. `_redact_url` itself lives at
   `packages/maistro-core/src/maistro/container.py:4173` in a 4,856-line wiring module that
   imports configuration. Redaction is a pure stdlib URL rewrite; it belongs **below** both
   importers. DSN conversion (`to_sync_url`/`to_async_url`) and migration ownership (alembic)
   stay where they are.

2. **The tool catalog and operation resolution inside the chat orchestrator** (#3138).
   `packages/hive-conductor/backend/services/chat_completion.py` is 3,784 lines holding, in one
   module: the catalog (`PM_TOOLS`, line 355), the handler registry (`_TOOL_HANDLERS`, line
   2529), the scope projection (`TOOL_SCOPES`, line 3619, and `get_scoped_tools`, line 3660),
   authorization and dispatch (`_execute_tool`, line 2588, gating via
   `services/chat_gate.py`), and the turn itself (`run_chat_completion_streaming`, line 3195,
   `noqa: C901`). Projection and resolution are separable from turn sequencing without touching
   Run/Invocation owners, the approval gate, audit or response scanning.

The duplicate-list problem is measurable today and is the concrete rot the extraction fixes:
`TOOL_SCOPES["dashboard_edit"]` names `create_widget`, `remove_widget` and `explain_widget`,
none of which exist in `PM_TOOLS` (dead scope entries), while `_TOOL_HANDLERS` registers
`hill_climb` and `mutate_workflow` with no catalog entry (dispatchable but never projected by
`get_scoped_tools`). Aliases must be counted separately from operations: `fetch_program_state`→
`poll_jira`, `get_jira_issue`→`get_issue`, `detect_blockers`/`scan_risks`→`check_blockers`.

## Dependency order

```
S1 redactor leaf ──► S2 config isolation (closes #3137 path)
S3 characterization ──► S4 catalog extraction ──► S5 resolution extraction ──► S6 closeout (epic)
```

S3 can start in parallel with S1/S2. S4 assumes #3117 (declarative operation packages and host
policy) is far enough along to know what "typed operation selection" resolves against; S5
additionally assumes #3116 (dispatch correctness) has landed its characterization. Per the
initiative delivery order, #3120 slices are applied *as the affected entrypoints change*, and
aliases are retired only after verified parity, active Run drain and rollback proof (S6).

## Slices

### S1 — `pi6-url-redactor-leaf-module` (P1) — under #3137

**Scope.** Move `_redact_url` from `maistro.container` into a new stdlib-only leaf module (no
imports from `maistro.container` or `maistro.config`; container imports the leaf, so the
config → container edge disappears). `maistro.config.database` and hive-conductor
`design_service.py` consume the leaf. Keep `container._redact_url` as a forwarding alias only
while callers exist (spec rollback clause). Do not touch `to_sync_url`, `to_async_url`,
`resolve_migration_target_url` or alembic ownership.

**Acceptance criteria.**

- In a fresh process, import configuration alone and format an invalid DSN containing a secret
  sentinel: the sentinel is absent from the formatted message and `maistro.container` is not in
  `sys.modules` (SPEC-121926-ebb1 AC-1).
- Redaction parity pinned by tests: userinfo dropped, scheme/host/port/path preserved,
  unparseable input reported as `<scheme>:<unparseable>` (current behavior at
  `container.py:4173`).
- No new container→config import edge; `uv run ruff check .`, `uv run ruff format --check .`
  and mypy clean; no `quality/*.json` ledger edits.

### S2 — `pi6-config-import-isolation-entrypoints` (P1) — under #3137, completes it

**Scope.** Split startup helpers in `config/database.py` only where the redaction path
requires it; verify bootstrap composition (`maistro-bootstrap`) imports configuration without a
reverse edge, keeping DSN conversion and migration ownership unchanged.

**Acceptance criteria.**

- SPEC-121926-ebb1 AC-2 matrix executed: empty configuration, explicit SQLite, composed
  PostgreSQL and driver-qualified PostgreSQL; migration target and selected runtime backend
  recorded separately; the canonical acceptance fails on an unintended runtime.
- No container import through error formatting and no new import cycle (#3137 AC).
- Exact revision, exercised entrypoint, test commands, results and remaining exclusions
  recorded (#3137 AC). A required skipped case cannot establish completion.
- Grounding tests: `packages/maistro-core/tests/config/test_database_resolution.py`,
  `packages/maistro-core/tests/test_container_database_config.py`.

### S3 — `pi6-chat-route-characterization` (P1) — under #3138, prerequisite

**Scope.** Before any extraction, characterize the product chat route through the real
entrypoint (`run_chat_completion_streaming` plus the non-streaming twin and `_execute_tool`):
allow, deny, cancellation, expired-grant and unavailable paths (SPEC-121926-ebb1 AC-3 "before"
side). Inventory the three name lists (`PM_TOOLS`, `_TOOL_HANDLERS`, `TOOL_SCOPES`) with
aliases counted separately from operations, and record a branch-complexity baseline for the
affected functions (the C901-exempt state machine included). No production change in this
slice.

**Acceptance criteria.**

- Executable characterization suite (extends
  `packages/hive-conductor/backend/tests/test_chat_streaming.py`,
  `test_m0_tool_containment.py`, `test_chat_voice_gates.py`) that asserts a single Run,
  identical approval identity and no extra credential read on each of the five paths.
- Duplicate-list inventory recorded (dead scope entries and catalog-less handlers named above)
  with the alias/operation counts, as the baseline S4 must improve.
- Complexity baseline recorded per affected function for S4/S5 non-regression claims.

### S4 — `pi6-tool-catalog-extraction` (P2) — under #3138

**Scope.** Extract the tool catalog (`PM_TOOLS`), handler registry (`_TOOL_HANDLERS`) and
scope projection (`TOOL_SCOPES`, `get_scoped_tools`) into a dedicated catalog module with **one
registration authority**; derive scope membership from the catalog so the duplicate name/scope
lists are eliminated rather than relocated. Keep the `get_scoped_tools` import path working for
existing callers (`backend/tests/test_platform.py`, `test_widget_tools.py`) via forwarding while
callers exist. Dispatch order, approval, audit and response scanning stay in place.

**Acceptance criteria.**

- Projection parity: for every scope (`None`/`chat`, `memory`, `deck`, `dashboard_view`,
  `dashboard_edit`) and the unknown-scope fallback, the projected list matches the
  characterization baseline; dead scope entries are resolved deliberately (removed or given a
  real catalog entry), and catalog-less handlers (`hill_climb`, `mutate_workflow`) get an
  explicit projection decision — no silent behavior change.
- All aliases still resolve to the same handlers; no competing registration authority appears
  (SPEC AC-4); the split does not merely transfer the dispatch table.
- Branch complexity of the projection and its callers does not regress against the S3 baseline.

### S5 — `pi6-operation-resolution-extraction` (P2) — under #3138; depends on #3116 + #3117

**Scope.** Extract typed operation selection at the turn boundary so
`run_chat_completion_streaming` and the non-streaming twin own sequencing only: resolving a
requested tool name to (handler, scope, approval class) goes through the extracted catalog and
#3117's operation discovery, with missing capabilities reporting unavailable rather than
falling back (initiative #3114). Run and Invocation owners, cancellation and exception
ownership unchanged.

**Acceptance criteria.**

- SPEC-121926-ebb1 AC-3 "after" side: allow, deny, cancellation, expired-grant and unavailable
  paths behave identically through the same route — single Run, identical approval identity, no
  extra credential read; approval, audit, response scanning and dispatch order retained
  (#3138 AC).
- Complexity delta and eager/lazy/type-only import edges reported separately; no new runtime
  cycle; the state machine's branch count does not regress.
- Exact revision, exercised entrypoint, test commands, results and exclusions recorded (#3138
  AC). Required skipped cases cannot establish completion.

### S6 — `pi6-parity-and-evidence-closeout` (P2) — epic closeout

**Scope.** Epic-level evidence bundle and owner reconciliation: link the candidate revision,
supported entrypoints, executed tests and remaining exclusions for both implementation issues;
reconcile #3137 and #3138 with the existing owners (`config/database.py`, `maistro.container`,
`services/chat_gate.py`, alembic migrations, Run/Invocation state owners); confirm complexity
and authorization ratchets intact with no exemptions; retire forwarding aliases only after
verified parity, active Run drain and rollback proof.

**Acceptance criteria.**

- Epic AC-1 verified at the former entrypoints: extracted components have explicit inputs, one
  lifecycle owner and executable parity; unnecessary dependencies removed.
- SPEC-121926-ebb1 AC-1..AC-4 `ac-state` markers flipped with evidence links (current state:
  all four `unproven`, pending #3137/#3138 runs).
- Neither child closes the parent (#3120) alone; closure follows initiative #3114's
  reconciliation requirement.

## Verification battery for implementing lanes

- `uv run ruff check .` and `uv run ruff format --check .`
- Targeted: `uv run pytest packages/maistro-core/tests -x -q` (S1/S2),
  `uv run pytest packages/hive-conductor/backend/tests -x -q` (S3–S5)
- `uv run mypy packages/maistro-core/src` (plus touched packages)
- Relevant `scripts/check-*.py` CI gates (e.g. `check-bootstrap-boundary.py`,
  `check-cross-package-imports.py`, `check-doc-links.py` for any new docs)
- No `quality/*.json` edits; suite deltas recorded under `docs/testing/inventory-notes/` when
  tests are added or moved.

## Exclusions (all slices)

- No independent rewrite of the chat orchestrator or container wiring; behavior moves, nothing
  is re-designed.
- No new authorization path, event authority, goal store or scheduler (canonical
  `Goal → Graph → Run → NodeRun → Attempt` spine untouched).
- No vendor dispatch retirement, package contribution or rollback portability — those belong
  to #3116–#3121.
- No registry acceptance or release claim; ADR-121926-d5af stays Proposed until its own lane
  integrates it.
