---
id: ADR-122926-89d3
title: "Admission checks access itself, and legacy egress leaves M1"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #56, #3343 and #3344; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-081226-9944
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-099
  - maistro-engine#ADR-121926-3807
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-89d3: Admission checks access itself, and legacy egress leaves M1

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #56, #3343 and #3344.

## Context

`maistro-server` trusts Hive Conductor's signed claim about caller and Workspace. Schedules can run another Workspace's template. Most remaining direct egress lives in Hive Conductor.

## Decision

### Admission

- Users authenticate to `maistro-server` directly.
- Core checks membership and role in the transaction that creates a Run.
- The shared-key trust built for Hive Conductor (`WORKSPACE_SCOPE_KEY`, `TASK_DELEGATION_KEY`) is removed. Anything else that exists only to support Hive Conductor is deleted.

### Schedules and templates

- A schedule owned by the Agent runs under the Agent's delegation.
- A schedule the user creates directly runs for that user and is limited to one graph.
- Every firing rechecks membership, role, project access and budget. Lost access pauses the schedule with a reason.
- Built-in templates are shared and read-only. Every other template stays in its owning Workspace, checked at every admission.

### Egress left outside M1

- Direct model and tool calls in Hive Conductor are recorded as retired at cutover and are not patched. Capabilities that survive are rebuilt on governed egress. CI keeps blocking new direct callers.
- Builders moves out of M1. Its direct model calls are disabled until its client goes through `maistro-server` (#3385).
- RSI and Evolve keep their earlier deferrals.

## Relationship to earlier decisions

- [ADR-081226-9944](ADR-081226-9944-canonical-product-hierarchy-and-ownership.md): template ownership follows the canonical hierarchy.
- [ADR-081226-6b46](ADR-081226-6b46-capability-provider-binding-invocation.md): unchanged for everything in M1.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: Run creation refuses a caller without current membership and role. (#3343)
<!-- ac-state: unproven AC-1 - implementation tracked in #3343 -->
- [ ] **AC-2**: Schedules recheck authority on each firing, and templates are isolated by Workspace. (#3344)
<!-- ac-state: unproven AC-2 - implementation tracked in #3344 -->
- [ ] **AC-3**: No reachable direct egress remains in M1 scope. (#56)
<!-- ac-state: unproven AC-3 - implementation tracked in #56 -->

## Alternatives considered

- **Repair Hive Conductor egress in place.** Spends effort on code being removed.
- **Keep standalone Builders.** Its private Run store bypasses the user's setup.

## Consequences

### Positive

- Authorization lives in one place.

### Negative / Trade-offs

- Hive Conductor bypasses remain until cutover, and the Builders terminal UI is unusable until v1.1.
