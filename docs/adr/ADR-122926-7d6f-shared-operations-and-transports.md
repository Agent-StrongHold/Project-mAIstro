---
id: ADR-122926-7d6f
title: "Shared operations served over the transport that fits"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
    reason: owner decisions recorded ahead of implementation in #3378 and #1036; the registry status moves to Accepted with the implementing work
substrate: []
implements: []
related:
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-082426-2192
  - maistro-engine#ADR-121926-d5af
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-7d6f: Shared operations served over the transport that fits

The owner made these decisions on 2026-12-29 while reviewing M1. This record keeps the registry's initial status until implementation lands, because accepting a decision with no proven criteria lowers the floored design-coverage measure. Implementation is tracked in #3378 and #1036.

## Context

`maistro-server` grew as separate HTTP routes. Its chat endpoint serves Open WebUI clients, and it can neither list Runs nor stream their progress. #3204 proposed copying Hive Conductor's separate graph-run routes.

## Decision

### Operations and transports

- Each operation is defined once in `maistro-core` with its validation, authorization, idempotency and version. The Agent calls the same operation in process.
- RPC carries frequent interactive calls and commands, such as listing or cancelling Runs. In the browser it uses the WebSocket channel. gRPC is for traffic between backend services once measurements justify it. tRPC is ruled out because the server is Python.
- REST is used for resource-style settings such as budgets, public integrations, webhooks, health checks and file transfers.
- WebSocket streams chat, voice and live Run updates. Contracts allow binary audio frames from the start.
- Parallel WebSocket connections are available when appropriate and necessary, with authorization and ordering preserved.
- Typed clients are generated. Existing routes retire as replacements land.
- Product clients, including the Builders CLI, reach models and Runs through `maistro-server`. Core stays the library beneath it.

### Run inspection and control

- One set of operations, such as `runs.list`, `runs.get`, `runs.cancel` and `runs.subscribe`, covers every kind of Run. Graph definitions have their own operations, and there is no separate graph-run family.
- Lists are paged and filtered by project, graph, goal and status. Detail reaches each step and attempt.
- Live updates resume from a cursor and end when access is lost.
- Cancellation also stops work running on another server instance (#3348).
- Inspection reads canonical data only. Missing or foreign Runs are not found, and unavailable storage reports unavailability. There is no separate API for Hive Conductor history.
- Each call inside a Run has a summary: operation, model, authorizing and acting principals, status, timing and cost. Full prompts and responses need a separate permission.
- The Agent uses the same operations within its delegation. Richer goal-centered UI is M3.

## Relationship to earlier decisions

- [ADR-082426-2192](ADR-082426-2192-maistro-server-builds-a-container.md): its OpenAI-compatible door retires once the conversation path works.
- [ADR-081226-a66b](ADR-081226-a66b-run-noderun-attempt-lifecycle.md): unchanged. Inspection is a read of that lifecycle.

Earlier records change when the implementing work lands.

## Acceptance Criteria

- [ ] **AC-1**: One operation contract behaves identically across transports and in process. (#3378)
<!-- ac-state: unproven AC-1 - implementation tracked in #3378 -->
- [ ] **AC-2**: Streams resume after reconnect and support parallel connections safely. (#3378)
<!-- ac-state: unproven AC-2 - implementation tracked in #3378 -->
- [ ] **AC-3**: Every kind of Run can be listed, inspected, watched and cancelled through one set of operations. (#1036)
<!-- ac-state: unproven AC-3 - implementation tracked in #1036 -->
- [ ] **AC-4**: Call summaries omit payloads unless the caller holds a separate permission. (#1036)
<!-- ac-state: unproven AC-4 - implementation tracked in #1036 -->

## Alternatives considered

- **RPC for everything.** A poor fit for files, webhooks and integrations.
- **gRPC from the start.** Browsers need an adapter, and model and database time dominate today.

## Consequences

### Positive

- The UI, API callers and the Agent share one authorization path.

### Negative / Trade-offs

- Three transports must stay behaviorally aligned.
