# UI options catalog — round 1 (operator console, run inspection, workspace surfaces)

**Kind:** research options catalog for owner selection. This document implements
nothing and decides nothing by itself; the owner answers the decision table in
[§6](#6-decision-table-owner-answers-here) with option letters, and chosen
options are implemented by their owning issues (#65 for M3-scoped product
hierarchy, #1036 for the inspection/control substrate it must consume).
**Evidence head:** all as-is claims were verified against the shipped tree at
`f4579ae07bbff3c66c7cd31d3476849a1a16fb67`; anchors are `file:line` pairs
listed in [§7](#7-evidence-appendix). Like
[CONDUCTOR-DESIGN-SYSTEM-AUDIT.md](../product/CONDUCTOR-DESIGN-SYSTEM-AUDIT.md),
this is a catalog, not a decision record — no registry front matter on purpose.

## 1. Scope (round 1)

1. **Conductor operator console** — fleet/run overview density, status
   truthfulness (canonical overlay), filter/navigation.
2. **Run inspection detail** — progressive disclosure for Run/NodeRun/Attempt
   depth, event/recovery timelines, correlation IDs.
3. **Workspace/Project layout** — duplication accounting UX (#1419),
   membership/scope presentation.

Out of scope for round 1: anything requiring a canonical-model change, any
production code change, and every dormant surface (§2 "Dormant stays
dormant", §8).

## 2. Ground rules — the canonical presentation law

These rules are already accepted and bind every option below. Options are
written to comply; patterns that would violate them are listed in
[§8](#8-rejected-patterns-and-why) rather than offered.

- **The projection rule.** The UI projects canonical state and never produces
  it: no product-private Run/Goal store, no client-derived terminal status,
  no second lifecycle. Codified for the inspection seam by #1036 ("Conductor
  Run inspection reads and controls canonical Run truth") and generalized in
  the M8-J research contract (`docs/research/909-human-agent-interaction-
  generative-ui-mixed-initiative.md`): "a UI experiment that fails this rule
  is not an M8-J result."
- **Status truthfulness.** Nonterminal statuses are exactly
  `created/queued/running/waiting/paused`; a missing status renders as
  "Status not recorded", never as a guessed state; stale reads are labeled
  ("Run evidence may be stale") rather than silently shown; unknown status
  cannot mint completion (`lib/dagRuns.ts:35`, `pages/DagRuns.tsx:157,243`).
  A finished run is execution evidence and never promotes itself to a
  finished Goal (`pages/Goals.tsx:145` verdict banner).
- **Design grammar** (ADR-091626-ba4f and the Workspace narrative it encodes):
  four actor colours for "who decided this"; **ages on every wait**; cited
  why-panels; three honest undo outcomes; **four state faces** (loading /
  empty / error / data) that never wear each other's face; 12px type floor;
  one accent; mono only for ids, hashes, key=value and seq numbers; nothing
  animates unprompted. Token-level work is done; component/page work is the
  remaining gap (`docs/product/CONDUCTOR-DESIGN-SYSTEM-AUDIT.md`, "Switchover
  status").
- **Accessibility floors** (`docs/frontend-accessibility-standards.md`):
  supported from 320 CSS px; body text ≥ 16px, metadata ≥ 12px; controls
  ≥ 44px block dimension; 4.5:1 text contrast; visible `:focus-visible`;
  native semantics. Any "density" option below must be read inside these
  floors — density comes from layout and hierarchy, not from smaller text.
- **Terminology** (`docs/product/TERMINOLOGY.md`): product terms in UI copy —
  Workflow/Step/Worker/Workflow Run — internal terms only in code-facing
  contexts.
- **Shipped-surface truth.** Every control that can imply work needs a
  truthful execution contract (`docs/architecture/shipped-surface-truth.md`);
  the checker flags timer-driven state combined with execution-looking
  language. Polling options below are framed as bounded re-reads of the
  canonical seam (setInterval), matching the existing pattern.
- **Dormant stays dormant.** #54's contract: dormant cognitive features
  remain honestly dormant. No option in this catalog surfaces Evolution
  (hidden for v1.0 per route inventory, `packages/hive-conductor/docs/route-
  inventory.md`) or any Turing/autonomous surface.

## 3. Surface 1 — Conductor operator console

### 3.1 As-is (verified)

- Home (#1048) is a per-Workspace mission-control projection: pinned vs
  adaptive regions over `/v1/workspaces/{id}/home/layout` + `/home/
  projections`, with honest `ok / empty / unavailable` section states
  (`pages/Home.tsx:76-91`).
- Attention (#1049) and Approvals (#2278) are read-model projections over
  HITL pauses, failed Runs, messages and pending proposals; settle actions
  post to canonical doors; dismiss is preference evidence only
  (`pages/Attention.tsx:1-4`).
- The primary nav is a flat 20-entry icon rail (`components/AppShell.tsx:39`);
  icon labels show on hover, and permission-gated entries are hidden entirely
  (or suffixed "· locked" in the mobile drawer, `AppShell.tsx:228,249`).
- The runs list (`/dag-runs`) shows only an id prefix, a start time, and an
  event count per row (`pages/DagRuns.tsx:203-215`) — **no status column**,
  no Workspace, no Goal linkage, no filters, no search. There is no
  fleet-level (all-Workspaces) run overview anywhere: Home, Goals and
  Attention are Workspace-scoped.

### 3.2 Frictions

1. **Overview density without overview.** An operator cannot answer "what is
   running right now across my Workspaces, and what failed since I last
   looked?" from one screen; the runs list withholds the single most
   important column (canonical status) and offers no filter.
2. **Truthfulness is detail-only.** Stale/unknown handling exists in the run
   detail but the list cannot even be wrong truthfully — it is silent about
   status.
3. **Navigation recall burden.** 20 icon-only destinations rely on recall;
   established operator-tool practice pairs a stable rail with a command
   palette and/or labelled grouping for infrequent destinations.

### 3.3 Research basis (established practice, applied under §2)

- "Visibility of system status" as the first-order heuristic for operator
  consoles; status belongs in the list, not only in the detail.
- Observability-console conventions: shareable, URL-encoded filter state
  (deep-linkable saved views), dense sortable tables, sparkline columns for
  trend-at-a-glance (Tufte's data-ink framing: the sparkline carries trend
  without a chart surface).
- Command palettes (⌘K) as low-recall navigation complements in dense tools;
  they must navigate only — never mutate (keeps the shipped-surface truth
  contract trivially intact).
- maistro's own narrative grammar ("ages on every wait", four state faces)
  already prescribes the truthful-over-polished default.

### 3.4 Decisions

**D1 — Fleet/run overview density.** What replaces the status-silent list?

| Letter | Option |
|---|---|
| A | **Status-first run table.** Promote the runs list to a dense table: canonical status chip (four state faces), Workspace, Goal link, started/age (ages on every wait), duration, per-run node progress micro-bar. Same `/v1/dag-runs` seam; list stays truthful by rendering "Status not recorded" where the seam returns none. |
| B | **Fleet cockpit row above the table.** Option A plus a compact multi-Workspace strip (per-Workspace running/failed/waiting-human counters, each count linking to the filtered table). Counters read the same inspection seam per Workspace; nothing aggregates into a new store. Higher scope: needs a cross-Workspace read pattern agreed with #1036's scoped-read policy. |
| C | **Minimal:** keep the current sidebar list; add only a status dot and Workspace tag per row. Cheapest; leaves fleet question unanswered. |

**D2 — Status truthfulness presentation.** How is canonical overlay shown?

| Letter | Option |
|---|---|
| A | **State faces + provenance chips everywhere.** The four state faces (loading/empty/error/data) plus an explicit truthfulness chip on every rendered status: "canonical", "projection-only (read-only)", "evidence as of HH:MM:SS", "stale — last good read HH:MM:SS". Generalizes the existing detail-page stale banner to every surface, using the bundled design system's tokens. |
| B | **Chips with tooltip provenance.** Same chips, but the canonical/projection distinction lives in a tooltip why-panel instead of inline. Less noise, hides the distinction from scan-reading operators. |
| C | **Raw-evidence mode.** Everything in A, plus a persistent "evidence" footer per panel naming the seam endpoint and read latency. Maximum auditability, maximum noise; suits admin personas over ordinary users. |

**D3 — Filter/navigation.**

| Letter | Option |
|---|---|
| A | **Faceted filters + saved views** on the run table: status, Workspace, Goal, time window, text search over ids; full state URL-encoded so every view deep-links. Read-only over the seam; no new store. |
| B | **Command palette** (⌘K / `/`): fuzzy navigation to pages, runs (by id prefix), Goals, Workspaces. Navigation-only; selection navigates to existing routes. |
| C | **Grouped, labelled nav**: keep the rail, add persistent labels grouped by task domain (Inspect / Author / Operate / Account), permission-gated groups collapsing as today. Directly attacks recall burden; costs horizontal space on narrow viewports (must respect the 320px floor). |
| D | A + B (filters/palette; grouping deferred). |
| E | Keep as-is this round. |

## 4. Surface 2 — Run inspection detail

### 4.1 As-is (verified)

- The detail pane renders canonical execution evidence — NodeRuns with nested
  Attempts (status, runtime, cancellation cause, error) and recorded
  artifacts — as an always-expanded nested list (`pages/DagRuns.tsx:314-349`).
- A fixed six-node "legacy activity sketch" (hard-laid PM demo topology)
  re-plays legacy `pm_node_*` SSE events; node states are re-derived
  client-side by a documented replica of the backend derivation
  (`pages/DagRuns.tsx:352-421,488-494`). The page's own header comment
  states the legacy stream "does not carry canonical lifecycle/Attempt
  changes", so the page re-reads the shared inspection seam on a bounded 10s
  cadence and never derives canonical status from legacy frames
  (`pages/DagRuns.tsx:112-114`).
- Correlation surfaces today: raw ids in mono, `canonical_run_id` shown when
  it differs from the legacy id, Goal context chip linking back to the Goal
  page (`pages/DagRuns.tsx:243-249`). The canonical event envelope carries
  `run_id / node_run_id / attempt_id / correlation_id`
  (`packages/maistro-core/src/maistro/events/envelope.py:156-161`), but the
  legacy stream the UI subscribes to exposes none of those fields.
- Runs listed in the Goal history carry lineage as prose ("started by another
  run", persona, requesting principal) and a collapsible recorded-provenance
  block (`pages/Goals.tsx:50-52,72-73`); no child-Run navigation exists in
  the run detail's evidence panel.

### 4.2 Frictions

1. **Depth without disclosure.** NodeRuns/Attempts are flat-expanded: long
   runs become an unscannable wall; collapsed counts would let an operator
   find the one failed Attempt among hundreds.
2. **Two timelines, one honest.** The legacy sketch dominates the visual
   field while carrying the least trustworthy data; the canonical evidence
   list carries truth but has no time axis, so recovery transitions
   (e.g. WAITING → recovered, attempt cancellation causes) read as prose
   footnotes rather than events on a line.
3. **Correlation is write-only.** Ids are shown but cannot be copied or
   followed; `correlation_id` exists canonically and is invisible in the UI;
   cross-linking (Run ↔ child Run ↔ Goal ↔ Invocation) is possible only via
   the Goal chip.

### 4.3 Research basis

- Progressive disclosure (Nielsen Norman Group): show the level that answers
  the current question; collapse depth behind counts; expand on demand. The
  Run → NodeRun → Attempt hierarchy is a natural three-level ladder; child
  Runs are a fourth.
- Distributed-tracing waterfall convention: time-aligned spans per
  NodeRun/Attempt, correlation id as first-class copyable key, failures
  visually anchored on the same axis as their retry/recovery — the standard
  shape operators expect from trace viewers.
- "Why-panels" and actor colours from maistro's own grammar map directly:
  each Attempt row can cite who/what ran it (runtime id) and why it ended
  (cancellation cause, error) without leaving the row.

### 4.4 Decisions

**D4 — Progressive disclosure for Run/NodeRun/Attempt.**

| Letter | Option |
|---|---|
| A | **Three-level master-detail.** Run header (status faces + provenance chips per D2); NodeRun table rows (status, ordinal, age, error headline, collapsed Attempt count); clicking a row opens a slide-over with that NodeRun's Attempts, artifacts and events. Child Runs listed in the slide-over as canonical links, not inlined. |
| B | **Collapse in place.** Keep the nested list, wrap each NodeRun/Attempt subtree in disclosure with counts on collapsed summaries. Minimal change; no time axis; slide-over-less mobile story is fine but scan cost stays high on wide runs. |
| C | **Waterfall timeline first.** Attempts as time-aligned lanes (trace-viewer shape) with click-through to the same detail slide-over as A. Richest recovery reading; highest implementation cost. Per-attempt timestamps already exist in the seam response (`packages/hive-conductor/backend/services/dag_run_inspection.py:307-319` returns `started_at`/`finished_at` for NodeRuns and Attempts); the gap is frontend-only — the typed evidence model drops them (`lib/goalInspection.ts:9-18`). |

**D5 — Event/recovery timeline.** What happens to the legacy sketch?

| Letter | Option |
|---|---|
| A | **Canonical timeline replaces the sketch.** One chronological timeline sourced from canonical events (envelope fields: type, timestamp, run/node/attempt/correlation ids), with recovery transitions (WAITING → resumed, attempt re-drives, cancellation causes) as marked rows. The six-node PM sketch is retired with the legacy feed that feeds it. Most truthful; removes the client-side `deriveStates` replica entirely. |
| B | **Canonical timeline above, sketch demoted below** behind a "legacy replay" disclosure until parity ships. Keeps today's live-motion reassurance; keeps two sources on one page and the replica code alive longer. |
| C | **Retire the sketch now, table-only timeline.** Canonical events as a dense table (no lane visualization) until D4/C-style lanes are chosen later. Smallest step; loses at-a-glance concurrency. |

**D6 — Correlation IDs.**

| Letter | Option |
|---|---|
| A | **Copyable id chips + paste-to-search.** Every run/node/attempt/correlation id renders as a copy chip; pasting any id into the run search (D3-A) resolves it through the inspection seam and lands on the owning view. |
| B | **Readable aliases.** Ids gain short stable aliases (e.g. `vigil-otter-42`) for prose and chat, raw id on hover/copy; aliasing is presentation-only, derived deterministically from the id, never stored. |
| C | A + B. |

## 5. Surface 3 — Workspace/Project layout

### 5.1 As-is (verified)

- The Workspace tab strip (#1421) switches persona-Workspaces, creates with
  a persona picker, archives/restores; a `showArchived` toggle keeps retired
  tabs reachable (`components/WorkspaceTabs.tsx`). The tab read distinguishes
  loading / ready / error so "no workspaces" never impersonates "read failed"
  (`context/WorkspaceContext.tsx:34-39`).
- Membership roles in the presentation layer are typed
  `owner | editor | viewer` (`context/WorkspaceContext.tsx:5`,
  `packages/hive-conductor/backend/models/workspace.py:16`), while the
  canonical Workspace model defines `owner | contributor | member`
  (`packages/maistro-core/src/maistro/workspaces/model.py:28-30`). The
  mapping between the two vocabularies is implicit.
- Scope reads as raw ids: the Goal card renders `workspace_id / project_id`
  as bare mono text (`pages/Goals.tsx:175-177`); there is no Project
  navigation anywhere in the product UI — the canonical Root Project and
  project hierarchy are invisible as structure.
- Duplication accounting (#1419): the verified ownership map
  (`docs/architecture/WORKSPACE-DATA-OWNERSHIP-MAP.md`) documents the four
  representations (canonical identity/membership; presentation projection;
  migration journal + quarantine; recovery mirror), their owners, fields,
  consumers and code-as-behaves retention. No user-facing surface accounts
  for any of this today.

### 5.2 Frictions

1. **Role vocabulary drift.** A member sees "editor" or "viewer" in the UI
   with no stated relationship to the canonical `contributor`/`member` roles
   the authorization path enforces — a truthfulness gap exactly of the kind
   #1419 targets (presentation restating, or replacing, canonical meaning).
2. **Scope is opaque.** `9f4c… / 2ab7…` communicates nothing; Workspace ▸
   Project ▸ Goal is the #65 hierarchy and the UI never draws it.
3. **Retained data has no account.** #1419's boundary asks for an account of
   what is stored and for how long, using the verified ownership map — the
   map exists and is good; nothing renders it.

### 5.3 Research basis

- Transparency patterns for data-account pages: name each stored
  representation, its role, and its retention as the system actually
  behaves; never invent policy durations (already the ownership map's rule).
  Best presented where the data lives (Workspace settings), with the living
  doc as the cited authority rather than a UI restatement that will drift.
- Breadcrumb scope presentation mirrors the #65 hierarchy and gives every
  id-bearing row a place in it; established hierarchy-navigation practice.
- Field-level provenance ("why-panel") from maistro's own grammar: a value
  that comes from a projection says so at the point of display.

### 5.4 Decisions

**D7 — Duplication accounting UX (#1419).**

| Letter | Option |
|---|---|
| A | **Workspace "Data account" panel.** A Workspace-settings panel that renders the four representations from the same verified facts as the ownership map (representation, role, owner, retention-as-code-behaves), each row linking to the map section as authority. The panel states the map's rule in plain words: none of these is an alternative authorization truth. Regenerated from the map, not hand-copied, so it cannot drift into policy invention. |
| B | **Field-level provenance notes.** Values known to be projections (presentation record fields) carry an inline why-panel: "presentation copy; canonical owner: shared Postgres WorkspaceStore". Lighter; no single place sees the whole picture. |
| C | A + B, sequenced A first. |

**D8 — Membership/scope presentation.**

| Letter | Option |
|---|---|
| A | **One role vocabulary, canonical-anchored.** Render canonical roles (`owner/contributor/member`) verbatim in all surfaces; retire the `editor/viewer` presentation vocabulary via one mapping at the API boundary (implementation owned by the canonical-owner lane; this catalog only fixes the direction). |
| B | **Product labels + canonical on hover.** Friendly labels ("can edit", "can view") with the canonical term in the why-panel. Preserves today's words; adds a translation layer that must be kept truthful. |
| C | **Scope breadcrumbs.** Replace raw `workspace_id / project_id` pairs with `Workspace ▸ Project` breadcrumb rows (names resolved through the same canonical reads; ids stay as copy chips per D6). Composable with A or B. |
| D | A + C. |

**D9 — Sequencing of chosen options.** (process, not pixels)

| Letter | Option |
|---|---|
| A | All chosen options land as slices of #65 (M3 product hierarchy), preserving one inspection seam and one implementation owner. |
| B | Operator-console quick wins (D1-A, D2-A, D3-A/B, D6-A) may land independently against the #1036 seam as small PRs; hierarchy-dependent options (D4-A/C, D7, D8) wait for #65. |
| C | Owner annotates sequencing per decision row in the table. |

## 6. Decision table (owner answers here)

Owner: fill the **Answer** column with one letter per row (any letter is a
complete answer; blank = not selected this round).

| # | Decision | Options | Answer |
|---|---|---|---|
| D1 | Fleet/run overview density | A status-first table · B + fleet cockpit strip · C minimal dots | **A** |
| D2 | Status truthfulness presentation | A faces + provenance chips · B chip tooltips · C + evidence footers | **A** |
| D3 | Filter/navigation | A filters + saved views · B command palette · C grouped nav · D A+B · E as-is | **D** |
| D4 | Run/NodeRun/Attempt disclosure | A master-detail slide-over · B collapse in place · C waterfall lanes | **C** |
| D5 | Event/recovery timeline vs sketch | A canonical replaces sketch · B both, sketch demoted · C table-only | **C** |
| D6 | Correlation IDs | A copy + paste-to-search · B readable aliases · C both | **C** |
| D7 | Duplication accounting (#1419) | A data-account panel · B field provenance · C both | **C** |
| D8 | Membership/scope presentation | A canonical roles verbatim · B product labels + hover · C breadcrumbs · D A+C | **D** |
| D9 | Sequencing | A all via #65 · B quick wins independent · C per-row notes | **B** |

## 7. Evidence appendix

All references at head `f4579ae0`; paths relative to
`packages/hive-conductor/frontend/src` unless noted.

| Claim | Anchor |
|---|---|
| Runs list shows id prefix/time/event count only; no status column | `pages/DagRuns.tsx:203-215` |
| Stale-read label; missing status fallback | `pages/DagRuns.tsx:157,243`; `lib/dagRuns.ts:35` |
| Always-expanded NodeRun/Attempt evidence; artifacts | `pages/DagRuns.tsx:314-349` |
| Seam serializes NodeRun/Attempt `started_at`/`finished_at`; frontend type drops them | `packages/hive-conductor/backend/services/dag_run_inspection.py:305-319`; `lib/goalInspection.ts:9-18` |
| Legacy six-node sketch; client-side state replica | `pages/DagRuns.tsx:352-421,488-494` |
| Legacy stream lacks canonical lifecycle; bounded re-read | `pages/DagRuns.tsx:112-114` |
| Canonical `canonical_run_id` + Goal back-link | `pages/DagRuns.tsx:243-249` |
| Canonical envelope correlation fields | `packages/maistro-core/src/maistro/events/envelope.py:156-161` |
| Goal verdict banner (runs never finish a Goal) | `pages/Goals.tsx:145-147` |
| Raw scope ids on Goal card | `pages/Goals.tsx:175-177` |
| Home state faces ok/empty/unavailable | `pages/Home.tsx:76-91` |
| Attention is a projection; canonical settle doors | `pages/Attention.tsx:1-4` |
| Flat 20-entry icon rail; locked suffixes | `components/AppShell.tsx:39,228,249` |
| Presentation role vocabulary `owner/editor/viewer` | `context/WorkspaceContext.tsx:5`; `packages/hive-conductor/backend/models/workspace.py:16` |
| Canonical roles `owner/contributor/member` | `packages/maistro-core/src/maistro/workspaces/model.py:28-30` |
| Four stored representations, roles, retention | `docs/architecture/WORKSPACE-DATA-OWNERSHIP-MAP.md` |
| Evolution hidden for v1.0 (dormant) | `packages/hive-conductor/docs/route-inventory.md` (HIDE v1.0 row) |
| Design grammar targets & switchover status | `docs/product/CONDUCTOR-DESIGN-SYSTEM-AUDIT.md` |
| A11y floors | `docs/frontend-accessibility-standards.md` |
| Projection rule contract | `docs/research/909-human-agent-interaction-generative-ui-mixed-initiative.md` |
| Product terminology | `docs/product/TERMINOLOGY.md` |

## 8. Rejected patterns and why

- **Optimistic status rendering** (painting `cancelled`/`completed` before
  the seam confirms): violates status truthfulness; the cancel path already
  models the right shape (disable control, await canonical read,
  `pages/DagRuns.tsx:262-286`).
- **Skeleton screens implying specific progress** (fake node-by-node
  shimmer): the shipped-surface truth checker treats execution-looking
  progress without producers as a facade; the four state faces already
  cover the wait honestly.
- **A client-side aggregation store** for fleet counters (D1-B): counts
  must be computed per read from the seam; a persisted fleet snapshot would
  be a second Run-state authority.
- **Surfacing dormant/autonomous surfaces** (Evolution, RSI autonomy, Turing
  cognitive hooks) as "run inspection extras": #54 keeps them honestly
  dormant; RSI remains surface-gated (`rsi`), Evolution stays unregistered
  (#2275, restore owner #51).
- **Role synonyms invented per page** (D8 without a single mapping): exactly
  the presentation-restates-identity drift #1419 closed for Workspace data.

## 9. Implementation ownership (for whoever is chosen to build)

- #65 owns implementation of chosen options where M3-scoped; it must consume
  the #1036 inspection/control seam and must not replace it.
- Nothing here changes canonical identity, status, or cancellation
  semantics; #1036 remains the seam's authority, including its remaining
  repair paths (stale/unknown reader semantics, #2466 mutation checks).
- Any implementation adds inventory deltas per the suite-inventory contract
  and keeps every new control's shipped-surface-truth disposition truthful.


## Owner decision record (2026-12-02, relayed via fleet assistant)

- D1 **A** — status-first run table
- D2 **A** — state faces + provenance chips everywhere (truth at a glance; downgrade to B only if proven noisy)
- D3 **D** — faceted filters + saved views AND command palette (data-finding + navigation)
- D4 **C** — waterfall timeline lanes first (recovery reading is the product need; evidence-model timestamp fix included)
- D5 **C** — retire sketch now, table-only interim (D4-C waterfall becomes the real timeline; avoids building it twice)
- D6 **C** — copyable id chips AND readable aliases
- D7 **C** — data-account panel + field provenance, panel first
- D8 **D** — canonical roles verbatim + scope breadcrumbs
- D9 **B** — operator-console quick wins land now against the #1036 seam; hierarchy-dependent options (D4-C, D7, D8) wait for #65

Executed by the winning model from the Phase-1 leaderboard (#2619 Protocol v4) in round 2.
