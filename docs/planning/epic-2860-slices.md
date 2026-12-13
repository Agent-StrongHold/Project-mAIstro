# Epic #2860 Slice Plan: mAIstro's Workshop

**Epic:** [#2860](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2860) — mAIstro's Workshop: core/shell boundary, widget registry, and importable workspace patterns
**Milestone:** M3 | **Priority:** P1 | **Parent:** #1046
**Design Reference:** #2859 (`docs/design/reference/worksurface/`) | **Design Delta:** #2806
**External Dependencies:** #2551, #2552, #2554 | **Related:** #1048, #804, #1047, #2274, #2671, #943, ADR-091626-ba4f, WORKSPACE-CUTOVER-PLAN P0.6

---

## Slice Overview (Dependency Order)

| # | Slice | Title | Priority | Depends On | Sub-Issues |
|---|-------|-------|----------|------------|------------|
| 1 | `core-protocols` | Core Protocols Foundation | P0 | #2551, #2552, #2554 | #2861 |
| 2 | `host-shell-split` | Host/Shell Split & Build Boundary | P0 | #2861, #2671 | #2862 |
| 3 | `catalog-package` | Catalog Package (ProductTemplate, ProductFormat) | P0 | #2861, #2862 | #2863 |
| 4 | `commerce-package` | Commerce Package (Order, Fulfillment, Preflight) | P0 | #2861, #2862 | #2864 |
| 5 | `canvas-protocols` | Canvas Protocols (LayeredPage, CharacterRig, AssetSheet) | P0 | #2861 | #2865 |
| 6 | `pattern-schema-bookmaker` | Pattern Schema & BookMaker Pattern | P0 | #2861, #2863, #2864, #2865, #2859 | #2866 |
| 7 | `further-patterns` | Further Workspace Patterns (Data-Only) | P1 | #2866 | #2867 |

---

## Slice 1: Core Protocols Foundation (`core-protocols`)

**Priority:** P0 | **Sub-Issue:** #2861 | **Blocks:** All subsequent slices

### Scope
Implement the five new core protocols in `core.protocols` with `runtime_checkable` interfaces, in-memory references, and durable SQLite/PostgreSQL implementations under the existing conformance discipline.

### Deliverables
- `WorkspaceTemplateStore` — CRUD for versioned workspace templates (patterns)
- `WorkspaceImporter` / `WorkspaceExporter` — Import validates packages present, registers widgets, persists Workspace with layout; export round-trips byte-stable for layout, graph, and seed
- `WidgetRegistry` — Populated from mounted manifests before any layout renders; unknown widget IDs resolve to honest unavailable state
- `CompositionRuntime` — Drives worksurface composition from registered widgets
- `ExtensionManifest.ui` contribution — Declared widgets, views, required host surface; closed vocabulary validated by existing manifest pipeline
- `WorkspaceLayoutStore` — Generalizes `home_layouts` / durable layout boundary (#2554); no parallel authoritative store

### Acceptance Criteria
- [ ] All five protocols defined in `packages/maistro-core/src/maistro/core/protocols/` with `Protocol` + `runtime_checkable`
- [ ] In-memory reference implementations registered in DI container
- [ ] Durable implementations (SQLite/PostgreSQL) pass conformance tests
- [ ] `ExtensionManifest.ui` schema validates declared widgets/views without importing package code
- [ ] `WorkspaceLayoutStore` replaces `home_layouts` authority; migration path documented
- [ ] WidgetRegistry populated from mounted optional routers before first layout render
- [ ] Unknown widget IDs render "requires package X" state, never blank

### Definition of Done
Merged protocols with real consumer tests (not types or mocks); conformance suite green.

---

## Slice 2: Host/Shell Split & Build Boundary (`host-shell-split`)

**Priority:** P0 | **Sub-Issue:** #2862 | **Depends On:** `core-protocols`, #2671

### Scope
Split `hive-conductor` into `core.host` (API) and `core.shell` (minimal SPA). Enforce the shell boundary as a build error — importing package UI from shell fails compilation.

### Deliverables
- `core.host` package — Owns API mounting, optional-router reporting, degraded startup
- `core.shell` package — Owns only: workspace list, worksurface tabs, composition runtime, Workshop Agent composer, pattern picker, import/export, widget registry
- Build/lint rule — Fails any shell import of package UI code
- Package UI contributions — DesignStudio, DeckBuilder, canvas UI move to manifest-declared contributions
- Mounted-package report — Shell receives report; unmounted package renders "requires package X"
- Branding — Copy says "mAIstro's Workshop" and "Workshop Agent"; bee/hive/Conductor retired per #2671
- Retirement ledger — Entries updated; no route/store/authorization authority duplicated

### Acceptance Criteria
- [ ] `packages/core-host` and `packages/core-shell` exist with clean separation
- [ ] Shell compiles zero package-specific UI; `App.tsx` only consumes manifest contributions
- [ ] Build rule (eslint/tsc/custom) fails on `import ... from 'package-ui'` in shell code
- [ ] Optional routers from mounted packages reported to shell at startup
- [ ] Unmounted package route renders honest unavailable state with package name
- [ ] All user-facing copy updated; no "hive", "conductor", "bee" in UI strings
- [ ] Retirement ledger in `docs/architecture/RETIREMENT-LEDGER.md` updated
- [ ] CI gates pass with boundary enforced

### Definition of Done
Split lands behind existing CI gates; boundary is a failing build when violated.

---

## Slice 3: Catalog Package (`catalog-package`)

**Priority:** P0 | **Sub-Issue:** #2863 | **Depends On:** `core-protocols`, `host-shell-split`

### Scope
Implement `catalog` package (dropping `maistro-` prefix) with `ProductTemplate` and `ProductFormat` protocols and manifest-contributed widgets.

### Deliverables
- `ProductTemplate` protocol — Typed required/optional variables with validation, wizard steps, compatible products, versioning, parent lineage
- `ProductFormat` protocol — Physical/digital spec (trim, bleed, binding, paper, page bounds), pricing inputs, active flag
- Widgets via manifest — Product form, wizard-step renderer, catalog picker
- Governed actions — Resolve canonical capability refs; no model-selected endpoints
- Seed data — BookMaker's `dragons-new-friend` template loads from YAML into package

### Acceptance Criteria
- [ ] `packages/catalog/src/catalog/` with protocols, implementations, widgets
- [ ] `ExtensionManifest.ui` declares: `product-form`, `wizard-step-renderer`, `catalog-picker`
- [ ] `ProductTemplate` YAML/JSON schema validates typed variables and wizard steps
- [ ] `ProductFormat` encodes physical specs (trim, bleed, binding, paper) and digital specs
- [ ] BookMaker's `dragons-new-friend` template renders in shell from seed data
- [ ] Non-book pattern (e.g., plant shop) uses same package unchanged
- [ ] Governed actions use capability refs, not direct endpoints

### Definition of Done
BookMaker template loads and renders in shell; a second pattern uses catalog without modification.

---

## Slice 4: Commerce Package (`commerce-package`)

**Priority:** P0 | **Sub-Issue:** #2864 | **Depends On:** `core-protocols`, `host-shell-split`

### Scope
Implement `commerce` package with `Order`, `FulfillmentProvider`, `Preflight` protocols and widgets.

### Deliverables
- `Order` protocol — Status lifecycle, variables, artifact refs, price/cost; no payment processing (settlement follows #2723)
- `FulfillmentProvider` protocol — Print-on-demand implementation with cost estimate, preflight, submission; sandbox by default; secrets via secret backend
- `Preflight` protocol — Validates interior/cover artifacts against ProductFormat; refuses honestly
- Widgets — Order table, fulfillment status
- Governed actions — Reauthorized server-side

### Acceptance Criteria
- [ ] `packages/commerce/src/commerce/` with protocols, implementations, widgets
- [ ] `ExtensionManifest.ui` declares: `order-table`, `fulfillment-status`
- [ ] Order lifecycle: draft → validated → submitted → fulfilled → completed/cancelled
- [ ] Fulfillment provider: sandbox POD with cost estimate, preflight check, submission
- [ ] Preflight validates artifacts against `ProductFormat` (trim, bleed, DPI, color space)
- [ ] Secrets (API keys) loaded from secret backend, never in config literals
- [ ] BookMaker finalized artifact passes preflight → sandbox fulfillment order from shell
- [ ] Non-canvas pattern (e.g., plant shop) can take orders without canvas package

### Definition of Done
BookMaker artifact reaches sandbox fulfillment from shell; commerce works without canvas.

---

## Slice 5: Canvas Protocols (`canvas-protocols`)

**Priority:** P0 | **Sub-Issue:** #2865 | **Depends On:** `core-protocols`

### Scope
Extend `canvas` package with `LayeredPage`, `CharacterRig`, `AssetSheet` protocols and layer widgets.

### Deliverables
- `LayeredPage` protocol — Z-ordered layers with slot, pose, IP-adapter refs, LoRA stack, per-layer history; composite on demand; only flat composite exports
- `CharacterRig` protocol — Geometry, pose library, skeleton binding, head region, face mask for identity protection
- `AssetSheet` protocol — Reference sheet per named asset, generated once, reused for conditioning
- Layer widgets via manifest — Layer panel, storyboard, composite viewport, refine panel
- Generation on governed model egress path with Invocation accounting; no direct provider calls

### Acceptance Criteria
- [ ] `packages/canvas/src/canvas/` protocols implemented with durable stores
- [ ] `ExtensionManifest.ui` declares: `layer-panel`, `storyboard`, `composite-viewport`, `refine-panel`
- [ ] `LayeredPage` composites layers on demand; per-layer history preserved
- [ ] `CharacterRig` stores geometry, poses, skeleton, face mask; identity protection enforced
- [ ] `AssetSheet` generates once, conditions multiple layers
- [ ] Generation requests route through governed egress with Invocation accounting
- [ ] BookMaker pattern renders layered page in shell from canonical stores
- [ ] Single layer regenerates in isolation with history intact

### Definition of Done
BookMaker renders layered page from canonical stores; isolated layer regeneration works.

---

## Slice 6: Pattern Schema & BookMaker Pattern (`pattern-schema-bookmaker`)

**Priority:** P0 | **Sub-Issue:** #2866 | **Depends On:** `core-protocols`, `catalog-package`, `commerce-package`, `canvas-protocols`, #2859

### Scope
Define versioned pattern JSON schema; implement BookMaker as first importable pattern (data only, no shell changes).

### Deliverables
- Pattern JSON schema (versioned) — Identity, required packages with version ranges, worksurfaces (fixed representations, adaptive slot count), Run graph with HITL gates, seed data, layout defaults
- Schema validation — Rejects unknown packages, incompatible host versions, unknown widget IDs
- Import/export — Import validates packages present, registers widgets, persists Workspace with layout; export round-trips byte-stable for layout, graph, seed
- BookMaker pattern — 5-step approval graph (Story → Style → Character → Storyboard → Pages) over canvas, catalog, commerce widgets; POC's `StoryTemplate` YAML as seed data
- Shell CSS tokens & geometry from #2859 — Home matrix, worksurface tabs, fixed panels, adaptive slots, composer with consent-gated dictation
- Visual regression — Against real canonical state, not fixture data

### Acceptance Criteria
- [ ] `packages/core/schemas/pattern-v1.json` (or similar) with full schema
- [ ] Import validates: required packages installed, host version compatible, widget IDs known
- [ ] Export of imported pattern round-trips byte-stable (layout, graph, seed identical)
- [ ] BookMaker pattern JSON includes: 5-step HITL graph, worksurface definitions, seed data from POC YAML
- [ ] Shell tokens/geometry match #2859 reference (visual regression passes)
- [ ] User imports BookMaker → works book to finalized PDF → exports → re-imports losslessly
- [ ] Zero BookMaker-specific code in shell

### Definition of Done
BookMaker imports, runs end-to-end to PDF, exports and re-imports losslessly; shell unchanged.

---

## Slice 7: Further Workspace Patterns (`further-patterns`)

**Priority:** P1 | **Sub-Issue:** #2867 | **Depends On:** `pattern-schema-bookmaker`

### Scope
Four additional patterns as data-only; each names required packages and version ranges; zero shell changes.

### Deliverables
- **Plant Shop** — Catalog + Commerce; no canvas
- **Dog Training** — Catalog (courses) + Commerce; no canvas
- **Social-Media Workshop** — Light canvas (image generation) + Catalog + Commerce
- **Write a Novel** — Text-only canvas or no canvas; no commerce

### Acceptance Criteria
- [ ] Each pattern JSON validates against pattern schema
- [ ] Each declares required packages + version ranges in manifest
- [ ] Each imports on fresh host, instantiates working Workspace
- [ ] Each exports and re-imports cleanly
- [ ] Zero shell code changes for any pattern
- [ ] Plant Shop: product catalog + orders work without canvas
- [ ] Dog Training: course catalog + orders work without canvas
- [ ] Social-Media: image generation worksurface + catalog + commerce
- [ ] Novel: text worksurface (or none) without commerce

### Definition of Done
Four patterns instantiate working Workspaces with zero shell changes.

---

## Dependency Graph

```
#2551 #2552 #2554 (external)
       │
       ▼
┌──────────────────┐
│  core-protocols  │  (#2861)  ◄─── P0
└────────┬─────────┘
         │
         ▼
┌──────────────────┐     ┌──────────────────┐
│ host-shell-split │     │ canvas-protocols │  (#2862, #2865) ◄─── P0
└────────┬─────────┘     └────────┬─────────┘
         │                        │
         ▼                        │
┌──────────────────┐     ┌──────────────────┐
│ catalog-package  │     │ commerce-package │  (#2863, #2864) ◄─── P0
└────────┬─────────┘     └────────┬─────────┘
         │                        │
         └───────────┬────────────┘
                     ▼
         ┌───────────────────────┐
         │ pattern-schema-bookmaker │  (#2866) ◄─── P0
         └───────────┬───────────┘
                     ▼
         ┌───────────────────────┐
         │   further-patterns    │  (#2867) ◄─── P1
         └───────────────────────┘
```

---

## Cross-Cutting Concerns

### Naming & Branding (All Slices)
- Product: **mAIstro's Workshop**
- Agent: **Workshop Agent**
- Python identifiers: `Workspace` unchanged (per owner decision)
- Retired: bee, hive, Conductor branding (#2671)

### Testing Strategy
- Each slice: unit tests for protocols, integration tests for store implementations
- Conformance suite for all `runtime_checkable` protocols
- Visual regression for shell (Slice 2, 6) against #2859 reference
- End-to-end: BookMaker import → PDF → export → re-import (Slice 6)

### Documentation
- `docs/architecture/WORKSPACE-CUTOVER-PLAN.md` updated per slice
- `docs/specs/` updated for new protocols (SPEC-177, SPEC-178, etc.)
- Pattern schema documented with examples

### Rollout
- Feature flags for shell boundary enforcement (Slice 2)
- Progressive package mounting (Slice 2 → 3,4,5)
- Pattern registry seeded with BookMaker first (Slice 6)

---

## Risk Mitigation

| Risk | Mitigation |
|------|------------|
| Schema instability | Version pattern schema from v1; migration tooling in `WorkspaceImporter` |
| Shell boundary leaks | Build rule + CI gate; automated scan for forbidden imports |
| Package version conflicts | Pattern declares version ranges; import validates at load time |
| Canvas/commerce circular deps | Strict protocol separation; commerce has no canvas dependency |
| Visual regression flakiness | Test against canonical state snapshots, not live renders |

---

## Success Metrics (Epic Level)

- [ ] All 7 slices merged with green CI
- [ ] BookMaker pattern runs end-to-end on canonical stores
- [ ] Four additional patterns import/export cleanly on fresh host
- [ ] Shell boundary build error catches 100% of forbidden imports in CI
- [ ] Zero shell code changes for patterns 2–5
- [ ] Visual regression passes against #2859 reference
- [ ] Retirement ledger complete; no duplicate authority
