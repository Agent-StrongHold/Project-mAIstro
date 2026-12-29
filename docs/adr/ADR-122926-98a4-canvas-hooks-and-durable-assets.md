---
id: ADR-122926-98a4
title: "Canvas generation runs only through hooks and Runs on durable scoped assets"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #2311, #857 and #93; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-042
  - maistro-engine#ADR-044
  - maistro-engine#ADR-045
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Ability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-98a4: Canvas generation runs only through hooks and Runs on durable scoped assets

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #2311, #857 and #93.

## Context

`maistro-server` carries three Canvas paths: synchronous hooks, an older job queue with its own worker, and an in-memory asset API under a shared default scope.

## Decision

- Hooks and Runs are the only Canvas execution path. Generation runs in the background, returns a Run immediately and is followed through Run inspection.
- The old generation queue and its worker are retired. Shared Run execution meets the durability and fencing needs of #93.
- Assets are durable, versioned, scoped to a Workspace and project, and record the Run that produced them. A durable backend other than PostgreSQL is acceptable if it meets the same guarantees.
- Only authorized callers can fetch an asset. Deleting the in-memory asset API happens in M1, and the tenant isolation of #857 ships with the store.
- Image generation uses access the user set up. The hook no longer grants itself the deployment key.
- M1 delivers this foundation and proves it through the API. M3 adds generating variants, accepting one, finding it after reload and exporting from Workshop. Character rigs, reference sheets and advanced conditioning stay in #2865 (M2).

## Relationship to earlier decisions

- [ADR-042](ADR-042-canvas-asset-routes.md): its asset routes are withdrawn until backed by the scoped store.
- [ADR-044](ADR-044-layerrecord-to-assetinstance-migration.md): the asset model carries forward on durable scoped storage.
- [ADR-045](ADR-045-canvas-studio-engine-cutover.md): execution moves onto hooks and canonical Runs.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: Generation is a background Run and leaves a durable, versioned asset. (#2311)
<!-- ac-state: unproven AC-1 - implementation tracked in #2311 -->
- [ ] **AC-2**: Foreign, revoked and guessed access to assets is refused. (#857)
<!-- ac-state: unproven AC-2 - implementation tracked in #857 -->
- [ ] **AC-3**: The separate generation queue and worker are gone. (#93)
<!-- ac-state: unproven AC-3 - implementation tracked in #93 -->

## Alternatives considered

- **Finish the separate queue.** Keeps a second execution lifecycle.

## Consequences

### Positive

- Canvas inherits recovery, cancellation and budgets from Runs.

### Negative / Trade-offs

- Advanced asset features wait for M2.
