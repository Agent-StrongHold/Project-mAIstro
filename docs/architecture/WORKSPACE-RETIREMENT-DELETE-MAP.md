# Workspace retirement delete map (#2274 / `conductor-408`)

> **Owner direction (2026-12-28):** [Core, server and Workshop](CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Hive Conductor is removed through the #3234 cutover.

**Status:** living map — shrink-only with `quality/workspace-retirement.json`  
**Plan:** [WORKSPACE-CUTOVER-PLAN.md](WORKSPACE-CUTOVER-PLAN.md) §5 / §9  
**Inventory:** [packages/hive-conductor/docs/route-inventory.md](../../packages/hive-conductor/docs/route-inventory.md)

This document owns **coordinated DELETE disposition** for superseded Conductor
pages. Replacement issues build surfaces; this map records which delete PR (or
ratified deferral) burns each §9 DELETE/HIDE row. Closing #2274 requires every
row below checked.

## v1.0 DELETE / HIDE rows

| Legacy page / route | Disposition | Replacement owner | Delete / hide owner | Status |
|---|---|---|---|---|
| `Dashboard.tsx` `/dashboard` | DELETE after Home ACs | #1048 | #2274 (PR #2460) | **done** — deleted; `/dashboard` → `/home` |
| Chat local-only (pre-#1822) | REPLACE path | #1822 | #2274 | **done** — durable chat UI landed (#1822 closed) |
| `Agents.tsx` `/agents` | DELETE after Capabilities | #2273 | #2274 (PR #2361) | **done** — deleted; `/agents` → `/capabilities` |
| `MCP.tsx` `/mcp` | DELETE after Capabilities | #2273 | #2274 (PR #2361) | **done** — deleted; `/mcp` → `/capabilities` |
| `Skills.tsx` `/skills` | DELETE after Capabilities | #2273 | #2274 (PR #2361) | **done** — deleted; `/skills` → `/capabilities` |
| `Topology.tsx` `/topology` | DELETE after Capabilities | #2273 | #2274 (PR #2361) | **done** — deleted; `/topology` → `/capabilities` |
| `Missions.tsx` `/missions` | MERGE → Backlog then DELETE | #82 | #2274 | **done** — deleted; `/missions` → `/backlog` |
| `WorkItems.tsx` `/work-items` | MERGE → Backlog then DELETE | #82 | #2274 | **done** — deleted (with `WorkItemDraftModal.tsx`, `pmCapabilities.ts`); `/work-items` → `/backlog` |
| `KnowledgeBase.tsx` `/knowledge` | DELETE after memory/profile surface | #776 / #1047 | #2274 | **done** — deleted; `/knowledge` → `/profile` (AC-6 preserved on `Profile.tsx`) |
| `Docs.tsx` `/docs` | RETIRE (SPA page) | — | #2274 | **done** — SPA page deleted; backend FastAPI `/docs` Swagger UI remains |
| `Memory.tsx` `/memory` | DELETE after memory widgets | #776 / #1047 / #2555 | #2274 | deferred — URL-only until memory CRUD widgets land (#2555) |
| `Evolution.tsx` `/evolution` | **HIDE v1.0** (restore v1.2) | #51 (Evolve impl) | #2275 (PR #2291) | **done (HIDE)** — route unregistered; module retained for v1.2 |
| `OptimizationInbox.tsx` `/optimizer` | MERGE → Attention | #1049 | #2274 (PR #2363) | **done** — deleted; `/optimizer` → `/attention` |
| `MessageBoard.tsx` `/messages` | MERGE → Attention | #1049 | #2274 (PR #2363) | **done** — deleted; `/messages` → `/attention` |

## Rules

1. **No delete before replacement ACs.** Coordinated with the replacement owner.
2. **Shrink-only ledger.** Removing an importer or marking `deleted: true` must
   match the tree; new importers of retiring modules fail CI.
3. **No permanent redirect facades** that revive deleted modules (`AC-5`).
4. **Hide ≠ delete.** Evolution is HIDE (#2275); file may remain for v1.2 restore.

## #2862 shell split — ledger reconciliation (2026-12-13)

The earlier, superseded hive-conductor split into `core.host` (API mounting, optional-router
reporting, degraded startup) and `core.shell` (workspace list, worksurface
tabs, composition runtime, Workshop Agent composer, pattern picker,
import/export, widget registry) moved package-contributed UI out of the shell:

- `DesignStudio.tsx`, `DeckBuilder.tsx`, `FixedPageEditor.tsx`,
  `FixedPageArtifactEditor.tsx` and the canvas lib modules
  (`deckSanitizer`, `visualArtifactRenderer`, `designLoop`, `designLoopHost`,
  `deckTemplates`) now live under
  `packages/hive-conductor/frontend/src/packages/canvas/`.
- The two `KEEP` ledger rows for those pages were repointed to their new
  paths (dispositions and owners unchanged); nothing was deleted and no row
  changed disposition, so no `untrack` grant was needed or used.
- No route, store or authorization authority was duplicated across the split:
  the shell has one route table (rendered from
  `src/packageRegistry.ts`, not shell-owned page imports), no new store, and
  no new authorization path — package-mount state is a projection of the
  host's single `optional_routers` report on `/health` (the same authority
  `DegradedBanner` and `test_degraded_mode_surface.py` pin), and page
  authorization still happens at the API. A shell import of package UI is a
  build error (`scripts/check-shell-boundary.mjs` + the
  `no-restricted-imports` ESLint rule), per the issue DoD.
- Product copy retires the Conductor name: the shell, login, setup, onboarding
  and docs now carry **mAIstro's Workshop** and **Workshop Agent**
  (#2671 bee/hive retirement extends to the Conductor name per #2862 AC-4);
  the `conductor_name` Python setting key stays (API contract).

## First safe deletes (when unblocked)

When #2273 Capabilities ACs land and e2e covers the primary surface:

1. Unregister `/agents`, `/mcp`, `/skills`, `/topology` from `App.tsx`
2. Prune retirement ledger importers → empty → later `deleted: true` + file removal
3. Update `route-inventory.md` + navigation-coverage in the same PR

When #2275 merges: Evolution row moves to **done (HIDE)**.
