---
id: ADR-121626-c306
title: "Fleet and Factory integration into Maistro Builders and Composable Workshop modules"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
    reason: architecture decision authored for Fleet and Factory integration onto Maistro Builders and Composable Workshop
  - status: Accepted
    date: 2026-12-16
    reason: accepted as the canonical architecture contract for Phase 1 (v1.0 M1/M3) and Phase 2 (v1.1 M2) integration
substrate:
  - maistro-engine#ADR-121326-2861
  - maistro-engine#ADR-120326-b51e
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081626-f383
  - maistro-engine#ADR-081226-6e34
  - maistro-engine#ADR-083026-a91e
  - maistro-engine#ADR-091626-ba4f
  - maistro-engine#ADR-100126-a9c4
implements: []
related:
  - maistro-engine#ADR-092626-c1e7
  - maistro-engine#SPEC-180
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/builders/test_independent_verifier.py
  - packages/maistro-core/tests/builders/test_attempt_retro.py
  - packages/maistro-core/tests/runs/test_evidence_export.py
  - packages/hive-conductor/backend/tests/test_workshop_stream_and_evidence.py
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121626-c306: Fleet and Factory integration into Maistro Builders and Composable Workshop modules

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Read `core.host` as `maistro-server` and `core.shell` as `packages/maistro-workshop`.

## Context

The Maistro ecosystem accumulated operational capabilities across experimental prototypes (`fleet-ops`, `maistro-fleet-tooling`, and `mAIstro-factory`) — including read-only independent verification with tree-immutability tamper checks, attempt retrospectives with budgeted cross-attempt prompt injection, lock-free run evidence export, CodeSaber-class live event streams, scoped delegation grants, mandatory approval effects, resumable worktree quarantine salvage, one-hop fail-closed dispatch context, cross-lane CI failure fingerprinting, shadow pricing, quota pacing, and shadow-mode promotion activation.

Bringing these capabilities into `maistro-engine` requires strict alignment with existing canonical invariants:

1. **Single execution authority (`ADR-081226-a66b`, `ADR-081626-f383`):** Every work item, execution attempt, lease, fence, verdict, retrospective, and evidence record belongs to `maistro.runs.store.RunStore` (`Goal -> Graph -> Run -> NodeRun -> Attempt`). No parallel supervisor, JSON runboard, or secondary durable store may be introduced.
2. **Composable Workshop (`ADR-121326-2861`, `ADR-120326-b51e`, `ADR-091626-ba4f`):** Workshop is a domain-neutral 4-layer View composer (`Look` / `Frame` / `View` / `Assist`) over canonical core protocols (`WorkspaceTemplateStore`, `WidgetRegistry`, `WorkspaceLayoutStore`, `CompositionRuntime`, `WorkspaceImporter`, `WorkspaceExporter`) and the `core.host` / `core.shell` boundary. Fleet and Factory surfaces must ship as optional composable modules and persona starter packs rather than hard-coded global pages or legacy `hive-conductor` views.
3. **Package ownership and parallel branch alignment:** All Builders runtime, verification, retrospective, worktree-resume, context, and CI triage modules belong under `packages/maistro-core/src/maistro/`. `packages/maistro-bootstrap/` remains installer-only (`SPEC-180`). To merge cleanly with the parallel Builders harness work (`named_ops.py`, `lane_permissions.py`, `sandbox.py`, `hunk_apply.py`, `packs/`), new capabilities live in additive modules behind narrow `Protocol` seams rather than duplicating those files.
4. **Honest unmeasured metrics (`ADR-083026-a91e`):** Missing cost, quota, or heartbeat telemetry is reported as explicit `UNKNOWN` / absent, never coerced to `0.0` or healthy.

## Decision

1. **Canonical spine ownership:**
   - Independent verification (`IndependentVerifier`, `ReadOnlyVerificationGate`, `VerificationVerdict`, `derive_acceptance_criteria`, `compute_tree_digest`, `parse_verification_result`, `SecondaryVerifyLane`) extends `maistro.builders.verifier` alongside `InvariantVerifier`, and `verdict_gate` extends `maistro.builders.dag`.
   - Attempt retrospectives (`AttemptRetro`, `parse_attempt_retro`, `mine_attempt_retro`, `render_prior_attempts_context`, `retro_telemetry_counts`) live in `maistro.builders.retro` and attach to canonical `Attempt` evidence (`builders_attempt_retro`).
   - Lock-free run evidence export (`export_run_evidence_bundle`, `RunEvidenceBundle`) extends `maistro.runs.lineage` as a read-only projection over `RunStore` + `run_lineage` with zero write locks.
   - Phase 2 capabilities live in additive `maistro-core` modules: `maistro.builders.grants` + `maistro.security.sentinel` (`APPROVAL_REQUIRED_EFFECTS`), `maistro.builders.worktree_resume`, `maistro.builders.context`, `maistro.builders.local_ci`, `maistro.builders.ci_triage`, `maistro.router.scarcity` (shadow pricing), `maistro.quota.pacing`, and `maistro.governance.shadow` / `promotion`.

2. **Narrow protocol seams for parallel Builders harness alignment:**
   - `ReadOnlyVerificationGate` accepts a `PermissionIntersector` callable protocol so `lane_permissions.intersect_permissions` drops in directly once merged.
   - `retro_telemetry_counts` returns a pure count mapping ready to feed `PackRefinery` / `PackTelemetryBatch` without importing unmerged pack types.
   - Worktree resume and diff approval expose additive module seams rather than modifying or cloning `sandbox.py`, `named_ops.py`, or `hunk_apply.py`.

3. **Shared Workshop data plane and soft-dependency modules:**
   - `hive-conductor` exposes workspace-scoped `GET /v1/workspaces/{workspace_id}/stream` (`subscribe_runs` SSE over allowlisted typed events) and `GET /v1/dag-runs/{run_id}/evidence` (behind `visible_run_detail`), both strictly authorized at the Workspace boundary (404 outside membership, zero outbound network/GitHub calls on request paths, no raw prompts or secrets in streamed payloads).
   - `hive-conductor` `services/attention.py` adds read-time Attention projections for repair-budget exhausted Builders runs and stale/unreconciled worker heartbeats.
   - Optional Workshop UI modules (`fleet-board`, `lane-panel`, `diff-review`, `gate-queue`, `attention-inbox`, `kanban`, `command-thread`, `graph-canvas`, `library`) bind exclusively through canonical APIs, `ALLOWLISTED_BINDINGS`, and `WidgetRegistry`, carry the four required trust fields (`actor`, `tier`, `wait_age`, `origin`), and have soft dependencies only — removing any optional module never blocks execution or HITL gate settlement.

4. **Explicit non-ports:**
   - Do not port `supervisor.py`, `runboard.json`, `backlog-plan.json`, Factory's JSON `DurableStore`, systemd host plumbing, `maistro_hub.py`'s standalone HTTP server, static provider/model tables (`FREE_POOL` / `GPU_MODELS`), or `auth.json.backup*`.
   - Do not build new fleet UX into legacy `DagRuns.tsx`.

5. **Phased rollout:**
   - **Phase 1 (v1.0 `M1` / `M3`):** Independent verifier + `verdict_gate` (Slice 1A), attempt retrospectives + budgeted injection (Slice 1B), lock-free evidence export + unified workspace stream + Attention projections (Slice 1C), and Phase 1 Workshop module contracts & components (Slice 1D).
   - **Phase 2 (v1.1 `M2`):** Scoped delegation grants + mandatory approval effects + lease heartbeats (Slice 2A), worktree quarantine salvage & deterministic resume (Slice 2B), one-hop fail-closed dispatch context & overlap holds (Slice 2C), local CI check-map & cross-lane CI fingerprinting (Slice 2D), shadow pricing & quota pacing (Slice 2E), shadow-mode recorder & activation-gated promotion (Slice 2F), and Workshop Event Bus, kanban auto-actions, and persona starter packs (Slice 2G).

## Consequences

### Positive
- Preserves one canonical execution store (`RunStore`) and one governance/authorization boundary across Builders and Workshop.
- Allows users to compose or remove engineering/ops Workshop views via starter persona packs without forking the runtime or forcing engineering UI on non-engineering users.
- Prevents merge conflicts with the parallel Builders harness branch via additive modules and narrow `Protocol` seams.

### Negative / Trade-offs
- Adapter wiring for `lane_permissions.intersect_permissions`, `PackRefinery`, `NamedOp`, and `hunk_apply` requires a follow-up integration commit after the parallel Builders branch merges.
- Projecting live stream events strictly from local canonical stores limits per-event latency to store poll/notification cadence until a dedicated push pub/sub channel is attached.

### Neutral
- Implemented and verified via `SPEC-121626-52fd` across focused per-slice commits.
