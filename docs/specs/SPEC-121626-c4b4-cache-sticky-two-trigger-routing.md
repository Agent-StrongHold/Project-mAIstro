---
id: SPEC-121626-c4b4
title: "Cache-sticky two-trigger coordinator routing"
repo: maistro-engine
kind: spec
status: AC Defined
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: AC Defined
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-038
  - maistro-engine#ADR-085
  - maistro-engine#ADR-089
  - maistro-engine#ADR-092326-7ed7
implements:
  - maistro-engine#ADR-121626-ebe5
related:
  - maistro-engine#SPEC-121626-6522
  - maistro-engine#SPEC-070226-cb8d
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/decisions/test_speculative_routing.py
  - packages/maistro-core/tests/classifier/test_complexity_helpers.py
ac-modules:
  AC-4: maistro.classifier.complexity
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121626-c4b4: Cache-sticky two-trigger coordinator routing

## Context

Workspace Agent threads should keep a warm coordinator model unless escalation gain exceeds
hysteresis or mounted tool packs require a higher tier. Send should not block on decision latency.

## Goals

- `DecisionRoutingCoordinator` with Trigger 1 (context/tool fingerprint) and Trigger 2 (Send).
- Integrate bounded preference multiplier from `SPEC-121626-6522` into `router/scorer.py`.
- Remove `<15 words ⇒ "simple"` hard clamp in `classifier/complexity.py`.

## Non-goals

- Mid-thread model swap on every turn without cache invalidation policy.
- Speculative execution from frontier/expensive tiers.

## Decision

### Trigger 1

On workspace/tool/widget/context fingerprint change: run policy gate → scorer → staged tier badge
(Workshop consumes via `SPEC-121626-d7f3`).

### Trigger 2

On Send: start cheap-tier speculative stream; parallel `DecisionScorer` + personalization;
buffer tokens/tool calls ≤50 ms; abort speculative stream before token 1 if escalate.

### Complexity feature

Word count feeds features only; short prompts may still escalate when tools/scorer demand it.

### Shadow mode

`DECISION_ROUTING_MODE=shadow` logs counterfactual without changing live model selection.

## Acceptance criteria

Ticked criteria are proven by a passing test on a module something running
imports. The rest are not yet true of the product, and each says what is
missing.

<!-- ac-state: unproven AC-1 - Trigger 1 holds the staged coordinator and restages on a tool-pack mount (tested), but Trigger 2 in live mode takes the scorer's choice without applying the hysteresis margin, and no request path calls it -->
- [ ] **AC-1** (Cache hysteresis): Sticky coordinator unless hysteresis gain or high-precision
  tool pack mount forces restage.
<!-- ac-state: unproven AC-2 - the buffer releases nothing once aborted (tested), but no speculative stream exists to feed it, so there is no emission path to observe -->
- [ ] **AC-2** (Zero duplicate side effects): Aborted speculation emits no UI tokens and no
  tool calls.
<!-- ac-state: unproven AC-3 - nothing starts a speculative prefill on Send, from any tier -->
- [ ] **AC-3** (Asymmetric speculation): Parallel prefill only from cheap coordinator tiers.
- [x] **AC-4** (Short prompts): Under-15-word prompts are not hard-forced to `"simple"` label.

## Testing

- `test_speculative_routing.py`, complexity unit tests, formal state machine side-effect invariants.

## Open questions

- Exact hysteresis constants ship as config with safe defaults.

## References

- `ADR-121626-ebe5`, `classifier/complexity.py`, `hive-conductor` chat completion seam