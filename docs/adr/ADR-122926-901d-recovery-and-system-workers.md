---
id: ADR-122926-901d
title: "Interrupted Runs recover when safe, and System workers do maintenance"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #3335, #3336, #3381 and #62; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-082826-08f0
  - maistro-engine#ADR-083026-6c72
  - maistro-engine#ADR-113026-8c41
  - maistro-engine#ADR-121426-c8e1
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Reliability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-901d: Interrupted Runs recover when safe, and System workers do maintenance

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #3335, #3336, #3381 and #62.

## Context

Recovery parks an interrupted Run to wait for a retry decision, while #2279 made retry a v1.0 non-goal. Expired approval pauses stay paused because only a manual call settles them. Most background loops run only inside Hive Conductor.

## Decision

### Interrupted Runs

1. Work that is safe to repeat resumes automatically a limited number of times, after permission and budget are rechecked.
2. When an outside action may have happened, the system checks with the provider where possible. Otherwise the Run pauses and asks the user.
3. Unresolved pauses expire after a set time. Silence never approves repeating an action.
4. Users can retry an interrupted Run explicitly, as a new Attempt in the same Run.

Retrying a Run that has already finished as failed stays outside v1. #3341 provides the way to resolve unclear outcomes.

### System workers

Background execution and recovery run as System workers:

| Worker | Job |
|---|---|
| Cleanup | Expires overdue approvals and unanswered recovery questions, clears abandoned admissions, and later applies retention |
| Recovery | Reclaims work from dead workers and resumes it when safe |
| Dispatch | Starts queued and scheduled Runs and wakes Runs whose wait is over |
| Events | Delivers durable events |
| Budgets | Releases expired reservations and reconciles unclear usage |

- Each worker has a named identity and a fixed, built-in list of operations, sees only the records it needs, and cannot widen its access.
- Workers are deterministic, with no model calls and no memory. Judgment goes to the Agent or the user.
- They are provisioned automatically and kept outside user membership. An operator can pause one, which raises an alert.
- Every change records the worker and the reason.
- Work started or resumed for a user runs under that user's authority, rechecked at that moment.

### Expired approvals

The Cleanup worker marks a pause expired only after its stored deadline. It cannot answer, approve or act early. Expiry is announced as an event.

## Relationship to earlier decisions

- [ADR-082826-08f0](ADR-082826-08f0-interrupted-run-recovery-disposition.md): amended so a parked interrupted Run has a recovery path.
- [ADR-083026-6c72](ADR-083026-6c72-hitl-deadline-and-cancellation.md): deadlines and outcomes are unchanged. Settlement no longer needs a human principal.
- [ADR-113026-8c41](ADR-113026-8c41-evolution-background-actor-and-runtime-ownership.md): the same least-privilege idea, with charters provisioned by the system.
- [ADR-121426-c8e1](ADR-121426-c8e1-signed-workshop-agent-capability-chain.md): resuming delegated work needs a valid proof issued through the authority of #3373.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: Safe interrupted work resumes automatically, and ambiguous work waits for the user. (#3336)
<!-- ac-state: unproven AC-1 - implementation tracked in #3336; `packages/maistro-core/tests/runs/test_interrupted_retry.py` covers the retry, ask, chat, expiry and explicit-retry cases -->
- [ ] **AC-2**: Expired approvals are settled automatically by the Cleanup worker. (#3335)
<!-- ac-state: unproven AC-2 - implementation tracked in #3335 -->
- [ ] **AC-3**: All background loops run without Hive Conductor under narrow worker identities. (#3381)
<!-- ac-state: unproven AC-3 - implementation tracked in #3381 -->

## Alternatives considered

- **Always fail interrupted Runs.** Loses long-running work.
- **Always ask.** Interrupts users needlessly.
- **Expire approvals as the Workspace owner.** Breaks when the owner loses access.

## Consequences

### Positive

- Interrupted and expired work no longer accumulates.

### Negative / Trade-offs

- Safety classification of each effect now decides automatic recovery.
