---
id: ADR-122926-3062
title: "M1 closes on a seven-part proof suite and an invariant audit"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #459 and #3111; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081226-6b46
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

# ADR-122926-3062: M1 closes on a seven-part proof suite and an invariant audit

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #459 and #3111.

## Context

The parity suite observes Builders and schedules through Hive Conductor on SQLite. The retrospective audit asks for every historical criterion, many of which are obsolete.

## Decision

### Proof suite

Scenarios drive the real `maistro-server` against PostgreSQL and observe through Run inspection:

1. **Conversation.** A turn reaches the Agent, which starts a graph containing a Subagent.
2. **Delegation.** Revoking the Agent's grant stops further actions in a running graph.
3. **Schedules.** A due schedule starts a Run, and one whose owner lost access pauses.
4. **Hooks.** A Canvas hook stores an asset only authorized callers can read.
5. **Cancellation and recovery.** Cancel reaches another instance, and a killed instance's work resumes without repeating an outside action.
6. **Budgets.** Competing Runs cannot overspend a shared budget.
7. **Lineage and restart.** IDs, costs and events agree and survive restart.

Missing or skipped scenarios fail the strict run, self-tests show tampering is caught, and expectations are written from agreed behavior. The suite runs strictly on every pull request once it passes.

### Invariant audit

- One list of required invariants comes from the M1 exit conditions, accepted ADRs and these decisions. Historical criteria map to an invariant or are marked superseded with a reason.
- A first pass now finds invariants without assigned work, sweeps leftover `maistro-server` entry points, and scans closed issues for unmapped core guarantees.
- At closeout each invariant has executed evidence, including a negative test, and an independent review.
- Sampling and unit tests alone do not prove a production path. Missing evidence blocks closeout.

## Relationship to earlier decisions

- [ADR-121926-3807](ADR-121926-3807-revision-bound-convergence-and-retirement-evidence.md): retirement evidence continues to apply.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: All seven scenarios pass strictly on PostgreSQL. (#459)
<!-- ac-state: unproven AC-1 - implementation tracked in #459 -->
- [ ] **AC-2**: Every M1 invariant has executed evidence and independent review. (#3111)
<!-- ac-state: unproven AC-2 - implementation tracked in #3111 -->

## Alternatives considered

- **Full historical census.** Mostly re-examines obsolete requirements.
- **Proof suite only.** Misses invariants the scenarios do not touch.

## Consequences

### Positive

- Closeout evidence matches the product being shipped.

### Negative / Trade-offs

- Coverage depends on deriving a complete invariant list.
