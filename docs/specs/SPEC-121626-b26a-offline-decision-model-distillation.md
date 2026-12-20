---
id: SPEC-121626-b26a
title: "Offline Apache-2.0 decision model distillation (optional)"
repo: maistro-engine
kind: spec
status: Deferred
created: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: Deferred
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-121626-ebe5
implements:
  - maistro-engine#ADR-121626-ebe5
related:
  - maistro-engine#SPEC-121626-6522
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Evolve
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121626-b26a: Offline Apache-2.0 decision model distillation (optional)

## Context

After propensity-logged replay volume accumulates, Maistro may ship tighter CPU/GPU decision
checkpoints distilled from Apache-2.0 teacher models without per-user training.

## Goals

- Document distillation recipe: `UltraBERT-150M` CPU INT8 ONNX (dual readout), optional
  `Qwen3-0.6B-Base` GPU `OptionMixer` head; teachers include Apache-2.0 `Strands Decider v2`
  and compatible public recipes.
- Acceptance: folded temperature calibration target `ECE < 0.02`, 3-seed weight averaging.

## Non-goals

- Shipping Meteor or other CC BY-NC weights in product binaries.
- Blocking v1.1 on custom distilled checkpoints (deterministic + gateway sidecar suffice initially).

## Decision

Deferred until replay logs and promotion gate infrastructure from `SPEC-121626-6522` are stable.
Implementation lives outside hot-path request handling (batch pipeline + artifact registry).

## Acceptance criteria

<!-- ac-state: unproven AC-1 - deferred: no distilled artifact exists -->
- [ ] **AC-1** Distilled artifact passes ONNX/sidecar contract tests in
  `test_decision_scorer_contract.py`.
<!-- ac-state: unproven AC-2 - deferred: no replay slice or evaluation exists -->
- [ ] **AC-2** Calibration evaluation on held-out replay slice meets ECE cap.

## Testing

- Fixture-backed scorer conformance; offline eval notebook/script (not CI-blocking until artifacts exist).

## Open questions

- Artifact hosting and version pinning in bootstrap installer.

## References

- Jev Decision Index Apache-2.0 leaders; `SPEC-121626-6522`