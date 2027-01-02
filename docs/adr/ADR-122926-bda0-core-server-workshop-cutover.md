---
id: ADR-122926-bda0
title: "Workshop is rebuilt in core, server and a new UI, with Hive Conductor as the checklist"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner direction of 2026-12-28 and 2026-12-29; the registry status moves to Accepted when the implementing work proves SPEC-122926-caf2
substrate: []
implements: []
related:
  - maistro-engine#ADR-019
  - maistro-engine#ADR-122926-d99a
  - maistro-engine#ADR-122926-9d21
  - maistro-engine#ADR-122926-901d
  - maistro-engine#SPEC-100126-c041
supersedes: []
blocks: []
blocked-by: []
contracts: []        # kinds declared here once the cutover checks land their marked tests
tests: []
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-bda0: Workshop is rebuilt in core, server and a new UI, with Hive Conductor as the checklist

The owner set this direction on 2026-12-28 and recorded the cutover decisions on
2026-12-29. This record stays Proposed until the acceptance criteria in
[SPEC-122926-caf2](../specs/SPEC-122926-caf2-workshop-cutover-acceptance.md) are
proven. The narrative direction remains
[CORE-SERVER-WORKSHOP.md](../architecture/CORE-SERVER-WORKSHOP.md).

## Context

Earlier plans treated the product split as `core.host` and `core.shell`, then
carried that split out as a rename or a port of Hive Conductor. The owner
rejected that path. Hive Conductor is the checklist of capabilities. The product
is rebuilt in three layers, and Workshop starts with no data migration from
Hive Conductor.

The measurable cutover criteria that do exist, SPEC-100126-c041, still name
Hive Conductor routes and a Workspace Home inside that product. They do not
say how the new stack is accepted. Issue #3230 lists certification scenarios,
and the persistent-agent specification that those scenarios cite is not on
`develop`. A builder cannot close the cutover against a direction note alone.

## Decision

1. `maistro-core` holds functionality a CLI or an API can use, including the
   persistent Agent, stores, execution and policy.
2. `maistro-server` holds the full API surface and the support a UI needs:
   routes, sessions, transport, and starting background work. It does not keep
   a second copy of core behavior.
3. `packages/maistro-workshop` is the UI. It is built new. Hive Conductor
   frontend and backend code is not moved or renamed into it.
4. Hive Conductor stays the capability checklist. A capability is either
   reimplemented in its layer or given an explicit disposition before Hive
   Conductor is removed.
5. Workshop starts fresh. Active Runs, approvals, sessions, identities and
   layouts are not migrated from a Hive Conductor installation.
6. Graph execution, goal reconciliation and admitted-Run execution get a home
   in the new stack before Hive Conductor is removed.
7. v1.0 includes the persistent Agent, its memory, and only the M2 security
   work the Agent depends on.

## Consequences

### Positive

- Build work has one package boundary and a numbered acceptance contract.
- Cutover can be certified with Hive Conductor absent.

### Negative / Trade-offs

- Hive Conductor remains the runnable UI until the new stack meets the
  acceptance criteria. Documents that describe today's shipped UI still
  describe Hive Conductor.

### Neutral

- SPEC-100126-c041 remains the Phase 0 seam contract. SPEC-122926-caf2 is the
  contract for the rebuilt stack.

## Acceptance criteria

<!-- ac-state: decision-unproven ADR-122926-bda0 - owner direction is recorded ahead of proof; SPEC-122926-caf2 holds the unproven cutover criteria -->
The measurable criteria live in SPEC-122926-caf2, AC-1 through AC-16. This ADR
is accepted only when those criteria are proven.
