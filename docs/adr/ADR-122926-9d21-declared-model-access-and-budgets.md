---
id: ADR-122926-9d21
title: "Model access comes from user setup, and budgets are user-managed limits"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #3332, #3333 and #3339; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-085
  - maistro-engine#ADR-122826-b452
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-9d21: Model access comes from user setup, and budgets are user-managed limits

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #3332, #3333 and #3339.

## Context

On a default install, chat on `maistro-server` fails. The gateway key and the callers use different hard-coded projects, callers create a throwaway Binding per call, and startup creates another Binding on every boot. Core also has a budget authority that nothing populates. Its estimator accepts only request counts, a single registered budget blocks every uncovered call, and budgets cannot be edited or renewed.

## Decision

### Model access

- The user sets up their project on first run. A fresh install has no external model access until a user approves a provider.
- In M1 that setup is the API: the user connects a provider and grants access. A fresh install says a provider needs to be connected. Workshop setup screens come in M3.
<!-- ac-state: decision-unproven ADR-122926-9d21 - the M1 API setup amendment is recorded ahead of closing #3332; the existing criteria stay unproven until that issue's acceptance lands -->
- Approval creates a durable Binding. Access applies to the whole Workspace, with optional limits per Project.
- Every model call resolves the Binding that applies to its Run's Workspace and Project. The runtime no longer creates Bindings on its own, at boot or per call.
- Without access, the server starts normally and explains that a provider needs to be connected.
- Core's compatibility client, which rescopes a Binding and fills in missing execution IDs, is replaced by this resolution.

### Budgets

Budgets are user-managed settings, stored and enforced in `maistro-core` through the one existing reservation authority and controlled through an API on `maistro-server`.

| Budget | Limits |
|---|---|
| Per node | All spending by one node within a Run, including retries |
| Per graph | Total spending across every Run of that graph |
| Per Run | Spending by one Run, including child Runs |
| Per Goal | Total spending across every Run for that Goal |
| Per day, week or month | A recurring limit that resets on schedule in the user's time zone |

- A scope and a period can be combined. Every applicable limit is checked atomically, and the first exhausted limit stops spending.
- Budgets are expressed in money, tokens or requests, and units stay extensible.
- Before a call, the authority reserves the estimated cost of the input plus the output cap, then settles on actual usage. This relaxes the earlier rule (#1196) that required a guaranteed maximum.
- A model without a known price needs a user-supplied price or a token or request limit.
- The API creates, reads, changes and removes budgets and reports usage. Changes are audited and recorded spending still counts.
- A budget constrains only what it covers.
- Only the user, or someone they authorize, raises a limit. The Agent cannot raise its own. A child's budget draws from its parent's.
- An exhausted budget refuses new spending and names itself. Suspending and resuming autonomous work belongs to #3284.
- Limits are optional. Setup offers a suggested default.

## Relationship to earlier decisions

- [ADR-081226-6b46](ADR-081226-6b46-capability-provider-binding-invocation.md): unchanged. Declared Bindings and governed Invocation remain the only path.
- [ADR-085](ADR-085-cost-quota-rate-limiting.md): extended with the new scopes, recurring periods and estimate-based reservation.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: Every model call resolves user-approved access, and the runtime creates no Binding itself. (#3332)
<!-- ac-state: unproven AC-1 - implementation tracked in #3332 -->
- [ ] **AC-2**: Restarting keeps the same Binding, and a revocation survives restart. (#3333)
<!-- ac-state: unproven AC-2 - implementation tracked in #3333 -->
- [ ] **AC-3**: Budget settings persist, and the management API controls and reports them. (#3339)
<!-- ac-state: unproven AC-3 - implementation tracked in #3339 -->
- [ ] **AC-4**: Combined and concurrent spending stops at the first exhausted budget. (#3339)
<!-- ac-state: unproven AC-4 - implementation tracked in #3339 -->

## Alternatives considered

- **Automatic default Binding.** Turns a configured key into silent permission to spend.
- **Refuse startup without a Binding.** Locks users out of the setup that creates one.
- **Guaranteed cost ceilings.** Precise in theory, but in practice only request counts are enforceable.

## Consequences

### Positive

- Access and spending have an owner and can be revoked.

### Negative / Trade-offs

- An unexpectedly expensive call can exceed a limit slightly.
- Setup has to succeed before any model call works.
