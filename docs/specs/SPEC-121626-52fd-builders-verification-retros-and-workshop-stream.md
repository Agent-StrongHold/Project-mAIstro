---
id: SPEC-121626-52fd
title: "Builders verification, retrospectives, lock-free evidence export, and Workshop run stream"
repo: maistro-engine
kind: spec
status: Tests Passing
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
    reason: specification drafted for Fleet and Factory integration slices
  - status: Accepted
    date: 2026-12-16
    reason: accepted alongside ADR-121626-c306 for Phase 1 and Phase 2 delivery
  - status: AC Defined
    date: 2026-12-16
    reason: falsifiable Gherkin acceptance criteria AC-1 through AC-16 defined
  - status: In Progress
    date: 2026-12-16
    reason: Wave 1 (Slices 1A, 1B, 1C) implementation started on isolated worktree
  - status: Tests Passing
    date: 2026-12-16
    reason: Slices 1A through 2G implemented and verified across core, backend, and frontend suites (AC-1 through AC-16 proven)
substrate:
  - maistro-engine#ADR-121626-c306
  - maistro-engine#ADR-121326-2861
  - maistro-engine#ADR-120326-b51e
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081626-f383
  - maistro-engine#ADR-081226-6e34
  - maistro-engine#ADR-083026-a91e
  - maistro-engine#ADR-091626-ba4f
  - maistro-engine#ADR-100126-a9c4
implements:
  - maistro-engine#ADR-121626-c306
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
  - packages/maistro-core/tests/builders/test_delegation_grants.py
  - packages/maistro-core/tests/builders/test_worktree_resume.py
  - packages/maistro-core/tests/builders/test_dispatch_context.py
  - packages/maistro-core/tests/builders/test_local_ci.py
  - packages/maistro-core/tests/builders/test_ci_triage.py
  - packages/maistro-core/tests/router/test_shadow_pricing.py
  - packages/maistro-core/tests/quota/test_pacing.py
  - packages/maistro-core/tests/governance/test_shadow_and_activation.py
  - packages/hive-conductor/backend/tests/test_workshop_stream_and_evidence.py
  - packages/hive-conductor/backend/tests/test_workshop_phase2_integration.py
  - packages/hive-conductor/frontend/tests/workshopStream.test.ts
  - packages/hive-conductor/frontend/tests/workshopModules.test.ts
  - packages/hive-conductor/frontend/tests/workshopPhase2.test.ts
ac-modules:
  AC-1: maistro.builders.verifier
  AC-2: maistro.builders.verifier
  AC-3: maistro.builders.verifier
  AC-4: maistro.builders.dag
  AC-5: maistro.builders.retro
  AC-6: maistro.builders.retro
  AC-7: maistro.runs.lineage
  AC-8: maistro.runs.lineage
  AC-9: '@flat/hive-conductor/services.workshop_stream'
  AC-10: maistro.builders.grants
  AC-11: maistro.builders.worktree_resume
  AC-12: maistro.builders.context
  AC-13: maistro.builders.ci_triage
  AC-14: maistro.quota.pacing
  AC-15: maistro.governance.shadow
  AC-16: '@flat/hive-conductor/services.workshop_events'
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121626-52fd: Builders verification, retrospectives, lock-free evidence export, and Workshop run stream

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Read `core.host` as `maistro-server` and `core.shell` as `packages/maistro-workshop`.

## Context

`ADR-121626-c306` defines how Fleet and Factory capabilities integrate into Maistro Builders (`packages/maistro-core/src/maistro/`) and the Composable Workshop (`packages/hive-conductor/`). This specification defines the concrete behavioral contracts, module boundaries, API/SSE schemas, coverage floors (`>=95%` on new/extended SPEC modules), and acceptance criteria (`@AC-1` through `@AC-16`) covering Phase 1 (v1.0 `M1`/`M3`) and Phase 2 (v1.1 `M2`).

## Goals

- Provide a fail-closed, read-only independent verifier with AC re-derivation, pre/post worktree `tree_digest` tamper detection, single-marker `MAISTRO_RESULT=` parsing, pluggable secondary verification lanes, and a typed `BuildersDAG` `verdict_gate`.
- Capture structured `AttemptRetro` records (agent-authored and deterministic post-mortem mined) on canonical `Attempt` evidence and inject budgeted, newest-first prior-attempt context with cross-attempt consensus into subsequent attempts.
- Provide lock-free read-only `export_run_evidence_bundle` over `RunStore` + `run_lineage` (reporting missing cost as explicit `"UNKNOWN"`, never `0.0`), workspace-scoped `GET /v1/dag-runs/{run_id}/evidence`, unified SSE `GET /v1/workspaces/{workspace_id}/stream`, and Attention projections for repair-exhausted and stale-heartbeat runs.
- Define the contract for Phase 1 composable Workshop UI modules (`fleet-board`, `lane-panel`, `diff-review`, `gate-queue`, `attention-inbox`) and Phase 2 security, resilience, triage, pricing, governance, and persona-pack slices.

## Non-goals

- Introducing any secondary run store, JSON runboard, standalone supervisor daemon, or static provider/model table.
- Duplicating or editing files authored on the parallel Builders harness branch (`named_ops.py`, `lane_permissions.py`, `sandbox.py`, `hunk_apply.py`, `packs/`).
- Placing any Builders runtime code inside `packages/maistro-bootstrap/`.

## Decision

### Phase 1 Contracts (Slices 1A–1D)

1. **Independent Verifier & Verdict Gate (`maistro.builders.verifier`, `maistro.builders.dag`):**
   - `VerificationVerdict(StrEnum)`: `MERGE-READY`, `NEEDS-REPAIR`, `NEEDS-DEEP-REVIEW`, `BLOCKED`.
   - `ReadOnlyVerificationGate` intersects parent permissions with `READ_ONLY_TOOLS` via a `PermissionIntersector` protocol seam and refuses mutating tools, `record_effect`, and `record_checkpoint` with `VerificationPermissionError`.
   - `derive_acceptance_criteria` parses `...@AC-...` references from approved sources and reports multi-owner conflicts and unsourced declared AC IDs.
   - `compute_tree_digest` hashes sorted relative paths and file bytes under a worktree (excluding `.git`), failing closed on symlinks or paths escaping the worktree root.
   - `parse_verification_result` accepts exactly one `MAISTRO_RESULT=<json>` marker line and fails closed on 0 or >1 occurrences, invalid JSON, or unknown verdicts.
   - `IndependentVerifier` computes pre/post `tree_digest`, forces `VerificationVerdict.BLOCKED` with an explicit tamper finding if the digest changes, executes optional registered secondary lanes (`fast_local`, `adversarial`, `refuter`), and returns a frozen `VerificationReport`.
   - `verdict_gate` in `maistro.builders.dag` passes only on `MERGE-READY`, loops back on `NEEDS-REPAIR` up to `max_iterations` (default `3`), and marks `awaiting_human_review` / fails closed on `BLOCKED`, `NEEDS-DEEP-REVIEW`, invalid/missing verdict, or iteration exhaustion.

2. **Attempt Retrospectives (`maistro.builders.retro`, `graph_executor.py`, `interactive.py`):**
   - `AttemptRetro` frozen dataclass stored under `ATTEMPT_RETRO_EVIDENCE_KEY = "builders_attempt_retro"`.
   - `parse_attempt_retro` extracts the 4 markdown sections (`What I tried`, `What worked`, `What didn't`, `What might work next`); `mine_attempt_retro` provides deterministic fallback from bounded `git diff --stat`, event tail, error, and verdict findings.
   - `render_prior_attempts_context(retros, max_chars=2500)` deduplicates by `(run_id, attempt_id)`, orders newest-first, includes cross-attempt consensus, and degrades line tiers (`8 -> 4 -> 2 -> 1`) before dropping oldest entries so output length never exceeds `max_chars`.
   - `retro_telemetry_counts` produces pure counts for downstream `PackRefinery` consumption.

3. **Lock-Free Evidence Export, Workshop Stream & Attention (`maistro.runs.lineage`, `hive-conductor`):**
   - `export_run_evidence_bundle(store, run_id)` reads `Run`, `NodeRun`, `Attempt`, and lineage without write locks, extracts verdicts, retros, and cost records (missing cost -> `"UNKNOWN"`), reports `complete`/`missing`, and renders deterministic `summary_md`.
   - `GET /v1/dag-runs/{run_id}/evidence` authorizes via `visible_run_detail(uid, run_id)` (404 outside workspace boundary; 503 if canonical `RunStore` unavailable).
   - `GET /v1/workspaces/{workspace_id}/stream` authorizes strictly by Workspace membership (404 for missing or non-member workspace), streams allowlisted typed SSE events (`snapshot`, `attempt.started`, `attempt.heartbeat`, `attempt.op`, `attempt.retro`, `verification.verdict`, `gate.queued`, `gate.resolved`, `run.stale`) with zero raw prompts/secrets and zero outbound network calls, and supports `?once=true` deterministic snapshot delivery.
   - `services/attention.py` projects repair-budget exhausted Builders runs and stale/unreconciled worker heartbeats into Attention items.

4. **Phase 1 Composable Workshop Modules (Slice 1D):**
   - Canonical bindings (`run_stream`, `verification_verdict`, `attempt_retro`, `quota_pace`) registered in `ALLOWLISTED_BINDINGS` and `WidgetRegistry`, consumed by `fleet-board`, `lane-panel`, `diff-review`, `gate-queue`, and `attention-inbox` respecting the `core.host` / `core.shell` split and the four required trust fields.

### Phase 2 Contracts (Slices 2A–2G)

- Scoped `DelegationGrant` validation, Sentinel `APPROVAL_REQUIRED_EFFECTS`, and async `lease_heartbeat`.
- Worktree quarantine salvage (`changes.patch` + untracked archive) and deterministic `git apply --3way` resume.
- One-hop fail-closed `DispatchContext` with Warden framing and pre-spawn overlap holds.
- Local `ci-check-map` parity runner and job-header-segmented cross-lane CI failure fingerprinting (`ci.trunk_incident`).
- Window-aware shadow pricing (`maistro.router.scarcity`) and advisory hourly quota pacing (`maistro.quota.pacing`, `UNKNOWN != 0%`).
- Swallow-exceptions `ShadowRecorder` and post-promotion `activation_criteria` receipts (`maistro.governance`).
- Workshop Event Bus, kanban auto-actions, Discovery Proposals, Hold badges, `WorkCampaign` narrowing, and Persona Starter Packs (`Engineering`, `Ops / Reliability`, `Minimal`).

## Acceptance Criteria

```gherkin
Feature: Fleet and Factory integration across Maistro Builders and Composable Workshop

  @AC-1
  Scenario: ReadOnlyVerificationGate denies mutating tools, effects, and checkpoints
    Given a ReadOnlyVerificationGate configured with READ_ONLY_TOOLS and a PermissionIntersector
    When a verifier invokes a mutating tool, record_effect, or record_checkpoint
    Then VerificationPermissionError is raised and no side effect is authorized

  @AC-2
  Scenario: IndependentVerifier detects worktree tampering via tree_digest
    Given a candidate worktree checked by IndependentVerifier
    When any file under the worktree is modified, added, or deleted during verification
    Then tree_digest_after differs from tree_digest_before
    And the VerificationReport fails closed with verdict BLOCKED and an explicit tamper finding

  @AC-3
  Scenario: Verification result parser and AC derivation fail closed on ambiguity
    Given verifier text output and approved AC source references
    When output contains zero or more than one MAISTRO_RESULT= marker or unknown verdict
    Then parse_verification_result raises a validation error
    And derive_acceptance_criteria flags multi-owner ACs and unsourced declared AC IDs

  @AC-4
  Scenario: BuildersDAG verdict_gate passes only MERGE-READY and bounds repair loops
    Given a BuildersDAG stage guarded by verdict_gate with max_iterations=3
    When verification emits NEEDS-REPAIR within budget it loops back for repair
    And when verification emits MERGE-READY it passes
    And when verification emits BLOCKED, NEEDS-DEEP-REVIEW, invalid data, or exhausts iterations it fails closed awaiting human review

  @AC-5
  Scenario: Attempt retrospectives capture agent output or deterministically mine crashes
    Given a completed, crashed, or timed-out Builders attempt
    When the agent emits a 4-section retrospective parse_attempt_retro stores source="agent"
    And when no agent retrospective is present mine_attempt_retro produces a bounded source="mined" retrospective

  @AC-6
  Scenario: Prior-attempt context injection strictly respects max_chars budget
    Given any sequence of AttemptRetro records including duplicates
    When render_prior_attempts_context is invoked with max_chars
    Then duplicates are collapsed newest-first with a cross-attempt consensus block
    And the rendered string length is always less than or equal to max_chars

  @AC-7
  Scenario: Lock-free evidence export preserves lineage completeness and explicit UNKNOWN cost
    Given a Run with NodeRuns, Attempts, verification reports, and retrospectives in RunStore
    When export_run_evidence_bundle runs without acquiring write locks
    Then it returns lineage completeness, extracted verdicts and retros, and deterministic summary_md
    And missing cost telemetry is recorded as explicit "UNKNOWN" rather than 0.0

  @AC-8
  Scenario: Evidence endpoint, workspace stream, and Attention enforce workspace isolation and allowlists
    Given authenticated users inside and outside a Workspace
    When a non-member requests GET /v1/dag-runs/{run_id}/evidence or GET /v1/workspaces/{workspace_id}/stream
    Then the server responds 404 without leaking existence
    And authorized stream payloads contain only allowlisted typed events with no raw prompts, secrets, or outbound network calls
    And Attention projects repair-budget exhausted runs and stale worker heartbeats

  @AC-9
  Scenario: Phase 1 Composable Workshop modules bind softly through canonical contracts
    Given Workshop views hosting fleet-board, lane-panel, diff-review, gate-queue, or attention-inbox
    When any subset of optional modules is mounted or removed
    Then mounted cards render actor, tier, wait_age, and origin from the shared stream
    And removing optional modules never blocks execution or canonical HITL gate settlement

  @AC-10
  Scenario: DelegationGrant and Sentinel enforce mandatory approval effects and heartbeats
    Given a scoped DelegationGrant and an autonomous Builders action targeting an APPROVAL_REQUIRED_EFFECT
    When Sentinel evaluates the action
    Then execution pauses at canonical HITL emitting gate.queued
    And long turns renew leases via async lease_heartbeat

  @AC-11
  Scenario: Worktree quarantine salvage and deterministic checkpoint-first resume preserve work
    Given a dirty Builders worktree that pauses, times out, or fails
    When salvage_worktree runs and a later attempt restores via restore_worktree_with_salvage
    Then changes.patch and untracked artifacts are preserved and re-applied with git apply --3way
    And resume provenance is recorded on the canonical Attempt without destructive branch resets

  @AC-12
  Scenario: One-hop DispatchContext fails closed and enforces pre-spawn overlap holds
    Given a backlog item ready for Builders dispatch
    When DispatchContext collects one-hop evidence and check_admission_holds runs
    Then pagination loops or truncations fail closed, untrusted evidence carries Warden framing, retros are never cached
    And dependency, external PR, or surface overlaps emit explicit admission holds

  @AC-13
  Scenario: Local CI check-map and cross-lane fingerprinting isolate trunk incidents
    Given ci-check-map rules and failing logs across multiple active Builders lanes
    When local CI executes and classify_cross_lane_failure analyzes job-header-segmented signatures
    Then shared signatures across two or more lanes emit ci.trunk_incident rather than misattributing trunk breakage to one PR

  @AC-14
  Scenario: Shadow pricing and quota pacing respect dynamic discovery and UNKNOWN honesty
    Given dynamically discovered gateway models and window/quota telemetry
    When compute_shadow_price and quota pacing evaluate capacity
    Then shadow prices scale clamped between 0.25x and 8.0x of paygo anchor
    And absent quota telemetry is reported as UNKNOWN rather than 0%

  @AC-15
  Scenario: ShadowRecorder and promotion activation criteria govern post-promotion proof
    Given a shadowed candidate policy or pack and a promoted record with activation_criteria
    When ShadowRecorder records comparisons and promotion tracks activation receipts
    Then shadow observer exceptions are swallowed safely
    And promotion status advances honestly through criteria-pending, activated-unproven, and verified

  @AC-16
  Scenario: Workshop Event Bus, kanban auto-actions, and persona packs stay domain-neutral
    Given Engineering, Ops / Reliability, and Minimal persona starter packs installed via TemplateLibraryModal
    When kanban transitions fire Event Bus actions or optional modules are removed
    Then transitions admit canonical Runs or trigger salvage through governed services
    And Minimal persona deployments operate cleanly with zero engineering modules installed
```

<!-- ac-state: proven AC-1 - verified in packages/maistro-core/tests/builders/test_independent_verifier.py -->
<!-- ac-state: proven AC-2 - verified in packages/maistro-core/tests/builders/test_independent_verifier.py -->
<!-- ac-state: proven AC-3 - verified in packages/maistro-core/tests/builders/test_independent_verifier.py -->
<!-- ac-state: proven AC-4 - verified in packages/maistro-core/tests/builders/test_independent_verifier.py -->
<!-- ac-state: proven AC-5 - verified in packages/maistro-core/tests/builders/test_attempt_retro.py -->
<!-- ac-state: proven AC-6 - verified in packages/maistro-core/tests/builders/test_attempt_retro.py -->
<!-- ac-state: proven AC-7 - verified in packages/maistro-core/tests/runs/test_evidence_export.py -->
<!-- ac-state: proven AC-8 - verified in packages/hive-conductor/backend/tests/test_workshop_stream_and_evidence.py -->
<!-- ac-state: proven AC-9 - verified in packages/hive-conductor/frontend/tests/workshopModules.test.ts and workshopStream.test.ts -->
<!-- ac-state: proven AC-10 - verified in packages/maistro-core/tests/builders/test_delegation_grants.py and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-11 - verified in packages/maistro-core/tests/builders/test_worktree_resume.py and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-12 - verified in packages/maistro-core/tests/builders/test_dispatch_context.py and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-13 - verified in packages/maistro-core/tests/builders/test_local_ci.py, test_ci_triage.py, and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-14 - verified in packages/maistro-core/tests/router/test_shadow_pricing.py, packages/maistro-core/tests/quota/test_pacing.py, and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-15 - verified in packages/maistro-core/tests/governance/test_shadow_and_activation.py and test_workshop_phase2_integration.py -->
<!-- ac-state: proven AC-16 - verified in packages/hive-conductor/backend/tests/test_workshop_phase2_integration.py and packages/hive-conductor/frontend/tests/workshopPhase2.test.ts -->

## Testing

- **Coverage target:** `>=95%` line/branch coverage on all new and extended SPEC modules (`maistro.builders.verifier`, `maistro.builders.retro`, `maistro.runs.lineage` additions, and new `hive-conductor` evidence/stream/attention paths).
- **Property-based testing:** Hypothesis tests for `parse_verification_result`, `derive_acceptance_criteria`, and `render_prior_attempts_context` (`len(rendered) <= max_chars` invariant).
- **Security and isolation tests:** Worktree path-escape rejection, read-only gate denial, workspace membership 404 isolation (no existence oracle), and SSE allowlist redaction.
- **Static & registry gates:** `ruff check`, `ruff format --check`, `mypy --strict`, `maistro_registry.cli validate`, `maistro_registry.cli lint .`, `scripts/check-adr-index.py`, `scripts/check-route-permissions.py`, and `scripts/check-shipped-surface-truth.py`.

## Open questions

- Adapter hookup commit for `lane_permissions.intersect_permissions`, `PackRefinery`, `NamedOp`, and `hunk_apply` will land immediately after the parallel Builders harness branch merges into `develop`.

## References

- `maistro-engine#ADR-121626-c306`
- `maistro-engine#ADR-121326-2861`
- `maistro-engine#ADR-081226-a66b`
- `maistro-engine#ADR-083026-a91e`
