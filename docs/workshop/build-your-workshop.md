# Build Your Workshop

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. References to Hive Conductor code below are checklist input.

Workshop is Maistro's composable 4-layer user interface over the single canonical execution spine (`Goal -> Graph -> Run -> NodeRun -> Attempt`). Every persona, layout, and domain workflow is an opt-in arrangement of shared modules over the same governed APIs and SSE run stream — never a forked runtime or a second store.

---

## 1. The 4-Layer Architecture

| Layer | Scope | What it controls | Hard guardrails |
| --- | --- | --- | --- |
| **1. Look** | User / Workspace | Strictly 5 colour tokens (`--bg`, `--surface`, `--bloom`, `--accent`, `--accent-on`) + `light` / `dark` scheme (`ADR-091626-ba4f` §3) | Never overrides font family/size, spacing, touch targets, or the 4 canonical actor colours (`You`, `Agent`, `Gate`, `System`). |
| **2. Frame** | Per device | Navigation chrome (`chrome-tabs` default with zero global left rail, optional `calm-sidebar`, phone-first `bottom-tabs`) | Zero horizontal overflow or overlapping panels across wide, laptop, tablet, and phone viewports. |
| **3. View** | Per Space | Declarative View templates & optional composable capability modules over allowlisted canonical bindings | Soft dependencies only: removing any optional module never blocks execution or canonical HITL gate settlement. |
| **4. Assist** | User overlay | Enlarged comfortable reading scale, stronger borders, plain-language labels, guided walkthrough tips, inline step confirmation | Layers cleanly over any Look + Frame + View without weakening Policy Gate enforcement. |

Seeded starter spaces (`Home`, `Know`, `Do`, `Make`) appear **inside Home only** and are editable, reorderable, and deletable. Projects never receive a forced starter bundle.

---

## 2. Composable Workshop Module Catalog

Every module binds strictly to `ALLOWLISTED_BINDINGS`, renders all four required Workshop trust fields (`actor`, `tier`, `wait_age`, `origin`), and works completely standalone (`standaloneSafe: true`).

| Module ID | Phase | Canonical Bindings | Purpose |
| --- | --- | --- | --- |
| `fleet-board` | 1 | `workspace`, `run_stream` (opt: `quota_pace`, `verification_verdict`) | Active specialist lanes, phase & repair-cycle pills, heartbeat freshness, `ModelPack` trust badges, honest `UNKNOWN` cost, grouped Trunk Incident banners, and advisory Quota Pacing / Shadow-Price strip. |
| `lane-panel` | 1 | `workspace`, `run_stream`, `attempt_retro` (opt: `verification_verdict`) | Focused single-Attempt log, lease heartbeat status, Attempt Retrospective timeline (`Agent` vs `System (Mined)`) + cross-attempt consensus, steer composer, and lock-free Evidence Bundle export (JSON + Markdown). |
| `diff-review` | 1 | `workspace`, `verification_verdict` (opt: `run_stream`, `attempt_retro`) | Independent Read-Only Verification Card (`MERGE-READY` / `NEEDS-REPAIR` / `NEEDS-DEEP-REVIEW` / `BLOCKED`), re-derived `@AC-n` refs, `tree_digest` immutability tamper check, secondary verify lanes, local `ci-check-map` rows (including explicit `blocked` reasons), and interactive per-hunk review (`accept` / `reject` / `edit`). |
| `gate-queue` | 1 | `workspace`, `attention_item`, `hitl_pause` (opt: `run_stream`, `capability_approval`) | *Needs you* queue for canonical HITL pauses, mandatory `APPROVAL_REQUIRED_EFFECTS` gates (no `"Always"` bypass), Builders repair-budget exhaustion (`Grant +1 cycle` / `Take over` / `Cancel`), and `#2828` stacked dependent-Run decisions. |
| `attention-inbox` | 1 | `workspace`, `attention_item` (opt: `run_stream`, `hitl_pause`, `capability_approval`) | Standalone cross-cutting fallback projecting urgent gates, grouped Trunk Incidents, real approaching deadlines, stale/unreconciled worker heartbeats, advisory quota pacing, and active run summaries. |
| `kanban` | 2 | `workspace`, `backlog_item` (opt: `goal`, `run_stream`) | Canonical status columns (`todo`, `in_progress`, `blocked`, `done`), configurable WIP limits, opt-in Event Bus auto-action badges, `WorkCampaign` narrowing bar (`SPEC-092626-1831`), dashed reversible Discovery Proposals (`Pin` / `Not this`), explicit Hold badges (`Dependency Hold`, `External PR Overlap`, `Surface Overlap`), undated-on-siding rail (real dates only), and honest 7-day velocity/ETA. |
| `command-thread` | 2 | `workspace` (opt: `run_stream`, `attempt_retro`, `quota_pace`) | Workspace Agent routing transparency (selected `ModelPack` + trust tier, shadow-priced provider choice, spawned graph template) and live context-weight meter (base prompt + injected retro budget). |
| `graph-canvas` | 2 | `workspace`, `run_stream` (opt: `verification_verdict`) | Zoomable plain-SVG overview of arbitrary `BuildersDAG` or ADR-062 `GraphConfig` runs updated live from the shared SSE run stream (`subscribe_runs`). |
| `library` | 2 | `workspace` (opt: `quota_pace`) | Opt-in Persona Starter Pack catalog/installer, read-only `ModelPack` trust tiers (`verified` vs `inferred`), `PackRefinery` shadow-agreement % (`ShadowRecorder`), and post-promotion activation-proof status (`criteria-pending` / `activated-unproven` / `verified`). |

---

## 3. Declarative View DSL (`schemaVersion: 1`)

Layouts are plain declarative JSON objects validated fail-closed by `validateViewLayout` (`src/lib/workshopModules.ts`) before rendering:

```json
{
  "schemaVersion": 1,
  "layoutId": "engineering-make",
  "title": "Engineering Workbench",
  "slots": [
    { "slotId": "board", "moduleId": "kanban", "region": "primary", "colSpan": 8 },
    { "slotId": "gates", "moduleId": "gate-queue", "region": "sidebar", "colSpan": 4 },
    { "slotId": "fleet", "moduleId": "fleet-board", "region": "secondary", "colSpan": 7 },
    { "slotId": "diff", "moduleId": "diff-review", "region": "secondary", "colSpan": 5 }
  ],
  "responsive": [
    { "breakpoint": "wide", "columns": 12 },
    { "breakpoint": "laptop", "columns": 12, "stackRegions": ["rail"] },
    { "breakpoint": "tablet", "columns": 6, "stackRegions": ["sidebar", "rail"] },
    {
      "breakpoint": "phone",
      "columns": 1,
      "stackRegions": ["primary", "secondary", "sidebar", "rail", "footer"]
    }
  ]
}
```

Validation guarantees:
- Only allowlisted `WorkshopModuleId` values and valid regions (`primary`, `secondary`, `sidebar`, `rail`, `drawer`, `footer`) are accepted.
- Duplicate `slotId`s or layouts exceeding `MAX_VIEW_LAYOUT_SLOTS` (48) are rejected.
- All four viewport breakpoints (`wide`, `laptop`, `tablet`, `phone`) must be declared, and `phone` MUST declare `columns: 1` to guarantee zero horizontal overflow.

---

## 4. Workshop Event Bus & Opt-In Automatic Actions

Automatic actions are **OFF by default** per Workspace and configured explicitly via `GET`/`PUT /v1/workspaces/{workspace_id}/workshop/auto-actions` (404 outside Workspace membership; 403 for `viewer` role on writes).

Supported triggers and actions:
- **Triggers:** `backlog_status_changed`, `gate_resolved`, `run_paused`
- **Actions:** `spawn_builders_dag`, `salvage_worktree`, `wake_workspace_agent`

Governed execution invariants:
1. **Sentinel Mandatory Approval Effects first:** Any event carrying an effect in `APPROVAL_REQUIRED_EFFECTS` (`privilege_expansion`, `spend_ceiling_raise`, `policy_change`, `adr_change`, `risk_exception`, `requirements_change`, `protected_merge`) is evaluated by `check_effect_approval_gate` even under `autonomy_mode="autonomous"`, returning `action_taken: "approval_required"` with a `gate.queued` payload instead of spawning.
2. **Pre-spawn Admission Holds before Run admission:** `spawn_builders_dag` evaluates `check_admission_holds` (`maistro.builders.context`) first. Any `dependency_blocked`, `external_pr_overlap`, or `surface_overlap` hold records an explicit bounded receipt (`action_taken: "held"`) without creating a Run.
3. **Single Run authority:** When unblocked, `spawn_builders_dag` admits a canonical `Run` strictly through `RunStore` bound to the Workspace's Root Project.
4. **Non-destructive quarantine salvage:** `salvage_worktree` hooks into `maistro.builders.worktree_resume` on pause/archive and surfaces `worktree.salvaged` on the Workspace SSE stream (`GET /v1/workspaces/{workspace_id}/stream`).

---

## 5. Forking or Trimming a Persona Starter Pack

All Persona Starter Packs live in `TEMPLATE_PACKS` (`packages/hive-conductor/frontend/src/lib/homeSpaces.ts`) and stay **OFF until installed** from the Library modal or `library` module:

- **Engineering (`Home · Do · Make`):** `Archi`, `Tessa`, `Mason`, `Verifier`, `Adversarial`, `Refuter`; `builders-verify-and-revise` & `builders-wide-scout` templates; `kanban`, `fleet-board`, `lane-panel`, `gate-queue`, `diff-review`; optional `in_progress -> spawn_builders_dag` and `run_paused -> salvage_worktree` rules; colour-only `studio-paper` Look hook.
- **Ops / Reliability (`Home · Do`):** `fleet-board`, `attention-inbox`, `graph-canvas`; Trunk Incident grouping; advisory quota pacing (`UNKNOWN != 0%`); pre-approved `read-only-wide-scout` pattern; colour-only `calm-slate` Look hook.
- **Minimal (`Home` only):** `agent-bar`, `chat-dock`, `goal-strip` with `modules: []` — zero hard dependency on `kanban`, `fleet-board`, or `diff-review`; colour-only `calm-daylight` Look hook.

### How to fork or trim a pack

1. Install a starter pack (e.g. `Engineering`) from the Library.
2. Rename, reorder, switch View templates, or delete any individual space tab — your Home edits persist independently of the pack definition.
3. Remove any optional module from a View layout (for example, drop `kanban` and `diff-review` while keeping `attention-inbox` only). Execution and canonical HITL gate settlement (`POST /v1/hitl/{run_id}/{node_id}/answer`) continue working identically.
4. To author a new pack, add a `TemplatePackDefinition` entry declaring `id`, `name`, `category`, `description`, `spaces`, optional `agents`, `graphTemplates`, `modules`, `optionalAutoActions`, and a colour-only `recommendedLookId` (from `BUILTIN_LOOK_PACKS` or a validated custom colour-only Look).
