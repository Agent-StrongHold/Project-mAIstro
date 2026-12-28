# M3-E extraction inventory — shipped subsystem pages/functions (#2555)

> **Owner direction (2026-12-28):** [Core, server and Workshop](CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Use this inventory as checklist input rather than extracting code from these pages.

**Status:** living scoping inventory — owned by [#2555](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2555) (epic [#1046](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1046), milestone [#7](https://github.com/Agent-StrongHold/Project-mAIstro/issues/7)).
**Evidence commit:** `5d3ce4e6f` (worktree `auto-2555`, base = develop `5d3ce4e6f1eee425693ba0b1f2bb9a24365d3709`).
**Re-verification:** every route/line citation, all 21 per-page read/write call counts, the KnowledgeBase direct-fetch list, `DeckBuilder.tsx:68` chat-complete call + sanitizer sinks, `rsi.ts:137/:178`, the gated nav entries (`schedules.write`/`containers.control`, Attention `dags.write` comment) and the zero-hit `ModuleRegistry`/`register_module` grep were independently re-run and confirmed at merged head `b724bad87` (develop `3caeb79dd` merged 2026-12-03). #2551–#2554 and draft PR #2558 remained open at capture time 2026-12-03T22:00:04Z; the sequencing claim below is current.
**Re-verification (3rd pass, job 6243564a, head `33088c2e2`):** all citations, op counts and the zero-hit `ModuleRegistry`/`register_module` grep independently re-reproduced at this head; local gates green (`ruff check`/`format`, `verify-monorepo-layout.sh`, `check-backlog-consistency.py` 167 items, `check-workspace-retirement.py` CI-exact 78→78 importers / 89 rows, `check-suite-inventory.py` 21 suites / 39,221 identities after a full `uv sync --locked --extra dev` — the 9 earlier suite-collection errors were an incomplete venv sync, not code). #2551–#2554 + draft PR #2558 still open per dispatch snapshot 2026-12-03T22:23:44Z; items 2–5 remain sequenced behind them.
**Re-verification (4th pass, head `2b24d8416`):** all 26 route line numbers, 21/21 per-page call-site op counts, KnowledgeBase 9-endpoint fetch span (`KnowledgeBase.tsx:55-131`), `DeckBuilder.tsx:68` + sanitizer sinks, `rsi.ts:137/:178`, gated nav scopes and the zero-hit `ModuleRegistry`/`register_module` grep (production tree only; `.venv` site-package name collisions excluded) re-reproduced at this head; gates re-run green (`ruff check`/`format --check` 7663 files, `verify-monorepo-layout.sh`, `check-backlog-consistency.py`, `check-workspace-retirement.py` CI-exact 78→78 / 89 rows, `check-suite-inventory.py` 21 suites / 39,221 identities). #2551–#2554 open + PR #2558 open/draft per dispatch snapshot 2026-12-03T22:50Z; branch diff vs develop remains docs-only (`quality/`, `docs/testing/` untouched).
**Scope:** checklist item 1 of #2555 — inventory shipped pages/functions and assign module, representation, operation, security/release disposition and owner. Route citations and counts below are historical at the evidence commit, not a new all-functions acceptance claim. A first production extraction now exists for Goal Run history (see below); this is not a registered contextual module or issue completion. Remaining extraction, contextual hosts, discovery and parity evidence are sequenced behind [#2551](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2551)–[#2554](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2554) and the draft contract PR [#2558](https://github.com/Agent-StrongHold/Project-mAIstro/pull/2558), all open at the evidence commit.

**Authority clause.** This inventory is evidence, not execution authority. Like [shipped-surface-truth.md](shipped-surface-truth.md) it must point at the canonical owner; it creates no second Run, Graph, Invocation, product, identity, or security-policy lifecycle, and no new nav destination. Extraction rows below describe *future* reuse of module actions registered under #2552; none of that runtime exists at the evidence commit (repo-wide `ModuleRegistry`/`register_module` grep: zero hits in `packages/*/src`).

## Method — what counts as evidence

1. **Routes:** the only SPA route registration site, [`packages/hive-conductor/frontend/src/App.tsx:186-260`](../../packages/hive-conductor/frontend/src/App.tsx) at the evidence commit; nav entries from [`AppShell.tsx:39`](../../packages/hive-conductor/frontend/src/components/AppShell.tsx) (`fullNav`). Route/disposition cross-check: [`packages/hive-conductor/docs/route-inventory.md`](../../packages/hive-conductor/docs/route-inventory.md) (#1417).
2. **Operations:** per-page data-layer calls read from each page module at the evidence commit (`apiGet<T>`/`apiPost`/… from [`src/lib/api.ts`](../../packages/hive-conductor/frontend/src/lib/api.ts), or page-specific `src/lib/*` clients). Machine-checked backend/client surface dispositions live in [`quality/shipped-surface-truth.json`](../../quality/shipped-surface-truth.json) ([doc](shipped-surface-truth.md)); capability-level Workspace/API/CLI grounding is [FEATURE-PARITY-MATRIX.md](FEATURE-PARITY-MATRIX.md) (#1874). This document adds no claims that contradict them.
3. **Release dispositions:** cutover plan §5/§9 and the coordinated delete map [WORKSPACE-RETIREMENT-DELETE-MAP.md](WORKSPACE-RETIREMENT-DELETE-MAP.md) (#2274). Extraction does **not** change any delete row; coordinated delete stays #2274.

## Module taxonomy (per #2555)

`Goal/Run` · `backlog` · `approvals/attention` · `capability` · `schedules/calendar` · `quota` · `activity/provenance` · `memory/research` · `design/artifacts` · `graph editor` · `terminal/runtime` · `credentials/settings`

Representation vocabulary: **widget** (compact contextual card), **inspector** (read/detail view), **editor** (authoring/mutation), **operator** (start/stop/execute controls).

## Inventory — shipped supported pages/functions

Reads/writes are observed call counts per page module at the evidence commit (`r` = read-style calls, `w` = mutating calls).

| Page/function | Route (`App.tsx`) | M3-E module | Representation(s) | Operations (evidence) | Security disposition | Release disposition | Owner |
|---|---|---|---|---|---|---|---|
| Home | `/home` (192) | — (composition host, not a module) | host: inline widget regions | r2/w1 over `/v1/workspaces/{id}/home/layout`+`projections` ([Home.tsx:4-9](../../packages/hive-conductor/frontend/src/pages/Home.tsx)) | projection only; owns no Goal/chat/backlog/run authority | KEEP — default landing (#1048/#1050) | #1048 |
| Chat | `/chat` (194) | terminal/runtime (conversation host) | conversation host | r2/w1 (chat sessions/stream) | durable chat contract | KEEP — #1822 M3-D | #1822 |
| Attention | `/attention` (197) | approvals/attention | widget (orchestration inbox) | r1 read-only projection; backing API requires `dags.write` | read-only UI; authorization at API | KEEP — #1049 MERGE target | #1049 |
| Missions | `/missions` (198) | backlog | editor | r2/w6 | legacy until merge | MERGE → Backlog, **DELETE v1.0** | #82 / #2274 |
| Backlog | `/backlog` (199) | backlog | widget + editor | r4/w5 | canonical Workspaces backlog | KEEP — canonical | #82 |
| Approvals | `/approvals` (202) | approvals/attention | widget with actions | r2/w3 over capability + HITL doors | parity P-1 (same doors as CLI) | KEEP | #2278 |
| DAG Builder | `/dags` (203) | graph editor | editor | r4/w7 | edits over canonical Graph only | PROJECT → Graph editing | #65/#1036 |
| DAG Runs | `/dag-runs` (204) | Goal/Run + activity/provenance | inspector | r3 | read-only inspection | PROJECT → Run inspection | #65/#1036/#251 |
| Goals | `/goals` (205) | Goal/Run | inspector | r1 (`lib/goalInspection`) | read-only inspection; completion is evidence-backed, not run-status-inferred | PROJECT → Goal/Run inspection | #65/#1036 |
| Schedules | `/schedules` (206) | schedules/calendar | editor | r1/w5 over canonical `ScheduleStore` | nav entry shown only with `schedules.write` | PROJECT | #92 (M3-B) |
| Capabilities | `/capabilities` (211) | capability | inspector + picker | r1/w2 | unified slots/providers surface; legacy `/agents` `/skills` `/mcp` `/topology` redirect here and must not revive deleted modules | KEEP | #2273 |
| WorkItems | `/work-items` (216) | backlog | inspector (URL-only) | r1 | URL-only legacy | MERGE → Backlog, **DELETE v1.0** | #82 / #2274 |
| KnowledgeBase | `/knowledge` (217) | memory/research | editor | direct `fetch`: `/v1/memory/namespaces`, `/v1/memory/entries` (GET/POST/DELETE/reinforce), `/v1/profile` GET+PATCH, `/v1/settings` GET, `/v1/chat/stream` (`KnowledgeBase.tsx:55-131`, retired in #2274) | memory-scope rules apply (#776/#1047) | **DELETE v1.0** → Workspace/user memory | #776/#1047 |
| Deck Builder | `/decks` (222) | design/artifacts | editor | local-state editing + one mutating deck-assist call `POST /v1/chat/complete` ([DeckBuilder.tsx:68](../../packages/hive-conductor/frontend/src/packages/canvas/DeckBuilder.tsx)); every render sink passes [deckSanitizer](../../packages/hive-conductor/frontend/src/packages/canvas/lib/deckSanitizer.ts) (#752/#873) | **Deck sanitizer boundary** — all sinks sanitized; keyboard-complete | KEEP (reachable from `/decks` and Design Studio) | #769 |
| Quotas | `/quotas` (229) | quota | widget/inspector | r3 (invocation usage) | read-only | PROJECT → Invocation usage | #718 |
| Audit Log | `/audit` (230) | activity/provenance | inspector | r3 over core audit store | read-only; dual-write store deletion is ledger Phase 2 | PROJECT → core audit store | P0.4 (§5) |
| CLI | `/cli` (231) | terminal/runtime | operator + inspector | r1/w3 | retained contract | PROJECT v1.0 | #292 |
| Design Studio | `/design-studio` (239) | design/artifacts | editor + inspector | r13/w6 | product-identity route; `/cli/canvas` compat redirect | KEEP / PROJECT v1.0 (blocker) | #95/#286/#773 |
| Containers | `/containers` (241) | terminal/runtime | operator | r2/w2 | nav entry shown only with `containers.control` | PROJECT v1.0 (retained contract) | #382 |
| Docs | `/docs` (242) | — (documentation surface) | none (static) | no backend calls | static content | KEEP | — |
| RSI | `/rsi` (251) | activity/provenance + Evolve/RSI execution | operator + inspector | `startRsiRun`/`stopRsiRun` ([rsi.ts:137](../../packages/hive-conductor/frontend/src/lib/rsi.ts), :178) | **`PermissionBoundary permission="rsi.execute"`** wraps the route (`App.tsx:251`); 403 renders safe explanation + elevation | PROJECT → Evolve/RSI Run inspection | #51/#50 (M4/M5) |
| Memory | `/memory` (252) | memory/research | editor | r1/w3 | Workspace/user memory scope | PROJECT | #776/#1047 |
| Settings | `/settings` (253) | credentials/settings | editor | r2/w2 (settings service) | durable settings contract (#1050) | PROJECT | #1050 (M3-E) |
| Profile | `/profile` (254) | credentials/settings | editor | w2 (profile) | user-scoped | KEEP | #1050 |
| Credentials | `/credentials` (255) | credentials/settings | editor | r1/w5 | [CREDENTIAL-AUTHORITY](CREDENTIAL-AUTHORITY.md) — conductor is the credential authority; no secret material in UI state beyond display | PROJECT → credential router consumers | #58 |
| Evolution | **not routed** (`App.tsx:243` #2275 comment) | activity/provenance (Evolve) | none on release surface | module in-tree only (`lib/evolution.ts` clients exist; page unrouted) | **staged Evolve boundary — HIDE v1.0**, restore v1.2; no stub may advertise availability | HIDE (restore v1.2) | #51 / #2275 |
| Login / Setup | Login = auth gate rendered at [`App.tsx:151`](../../packages/hive-conductor/frontend/src/App.tsx) (not a route); `/setup` (179) | — (auth surfaces) | — | auth/session only | identity boundary | KEEP | — |

**Compatibility redirects (no page module):** `/dashboard`→`/home` (Dashboard deleted, #2274), `/agents` `/skills` `/mcp` `/topology`→`/capabilities` (#2273), `/optimizer` `/optimization-inbox` `/messages`→`/attention` (#1049), `/cli/canvas`→`/design-studio` (#95). Redirects must not revive deleted page modules.

## Security boundaries this extraction must preserve

1. **Staged Evolve:** Evolution stays HIDE for v1.0 (#2275). Extracting any Evolve-derived widget must not create a shipped route or advertise availability before the v1.2 restore scope.
2. **RSI:** `/rsi` executes only under the `rsi.execute` permission boundary; a contextual RSI inspector/operator must resolve the same authorization, not a parallel one.
3. **Deck:** every Deck render sink passes the sanitizer (#752/#873); a contextual deck widget/inspector reuses the same sanitizer — no new unsanitized sink.
4. **Attention/HITL:** approvals and attention actions go through the same capability + HITL doors as CLI (parity P-1); contextual action buttons must not open a second authorization path.
5. **Credentials:** credential display never moves secret material into shared widget state; conductor remains the authority.

## Contextual host current state (gap statement for items 3–4)

What exists at the evidence commit:

- **Home regions** ([Home.tsx](../../packages/hive-conductor/frontend/src/pages/Home.tsx)): inline compact sections over canonical projections; selecting navigates to the resource's full surface via the backend-provided `href`.
- **WidgetMicroChat** ([WidgetMicroChat.tsx](../../packages/hive-conductor/frontend/src/components/WidgetMicroChat.tsx)): inline/conversation micro-chat with `ask`/`edit` modes and a local `expanded` flag — the only existing expand/collapse seed, with local-only state and no module-action backing.
- **WorkspaceAgentDock** ([WorkspaceAgentDock.tsx](../../packages/hive-conductor/frontend/src/components/WorkspaceAgentDock.tsx)): Agent dock in the shell.

What does **not** exist at the evidence commit (items 2–5 remain open; the later independent presentation extraction below does not satisfy them):

- No module registry or registered module actions (repo-wide `ModuleRegistry`/`register_module` grep over `packages/*/src`: zero hits); modules cannot yet be discovered "via library and Agent".
- No registered inspector/full-screen contextual hosts for subsystem functions. The later route-free Goal Run history component is consumed by the existing page, not a persistent contextual host.
- No focus/selection/draft persistence across expand/collapse/reopen (only WidgetMicroChat's local expanded flag).
- No per-module browser-parity evidence set linked to the retirement inventory.

## Sequencing

- Checklist item 1 (this inventory) is runtime-independent and lands first. Stateless presentation extraction may also proceed without inventing registry or host contracts; registration and contextual acceptance still require the dependencies below.
- Items 2–5 depend on #2551 (composition architecture + contract), #2552 (module/representation/action registration), #2553 (Project tabs + working context), #2554 (shared persistent composition runtime). Draft contract: PR #2558 (`docs/architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md`) — implementation slices consume the **accepted** contract, not this draft.
- Extraction is additive reuse; **no delete row** in [WORKSPACE-RETIREMENT-DELETE-MAP.md](WORKSPACE-RETIREMENT-DELETE-MAP.md) changes because of #2555. Coordinated delete remains #2274. When extraction slices land, each row here gains its parity/security evidence link per the last #2555 checklist item.

## First production slice — Goal Run history (partial, not acceptance)

[`GoalRunInspector`](../../packages/hive-conductor/frontend/src/components/goals/GoalInspector.tsx)
now renders canonical Run history, lineage and provenance outside the page
module. [`Goals.tsx`](../../packages/hive-conductor/frontend/src/pages/Goals.tsx)
consumes it and retains its existing canonical read, Goal outcome banner,
selection and Run-navigation callbacks. No route, registry, store, execution or
authorization path was added. Existing Evolve/RSI/Deck boundaries are untouched.

[Executed browser evidence and residual blockers](../testing/inventory-notes/README.md) (folded slug `2555-goal-inspector-extraction`; [baseline.json](../testing/inventory/baseline.json)):
four tests exercise the actual component and page integration, including two
hosts for one Run, keyboard actions, literal hostile provenance, empty history
and replacement props. These are fixture-driven interaction tests, **not**
per-module server authorization or full contextual parity proof. Frontend lint
still requires a prohibited-in-this-lane baseline reduction, and the adjacent
legacy whole-row-click test needs reconciliation with the semantic Run button.
Items 2–5 and the issue DoD remain unfulfilled.
