---
id: ADR-121926-d5af
title: "Core owns execution and packages supply operations"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-19
accepted: 2026-12-21
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
  - status: Accepted
    date: 2026-12-21
    reason: "Accepted by the project owner on 2026-12-21: the Persistent Agent specification (docs/architecture/persistent-agent.md, PR #3196) applies this work against this ADR; the owner ratified every ADR that specification binds to."
substrate: ["maistro-engine#ADR-081226-6b46","maistro-engine#ADR-104","maistro-engine#ADR-105"]
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Tools
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121926-d5af | Core owns execution and packages supply operations

## Context

This proposal has no executable contract evidence yet. Its implementation issues own the required behavioral tests.

The Hive chat service exposes provider actions, product commands and aliases through one Python mapping. Extending that mapping also changes the product release. A graph that polls through an Invocation and a widget that calls HTTP directly will produce different histories for the same work.

## Decision

Keep discovery, policy, approval, quota, scope resolution, execution, cancellation and evidence in the existing host. A package contributes descriptions and implementations. A tool is a projection of a registered operation into an authorized caller's catalog. All callers revalidate at dispatch. Removing a memory search tool changes what a user can invoke without removing the memory service or changing its retention contract.

Use three contribution forms.

| Form | Suitable for | Execution owner |
| --- | --- | --- |
| Data artifact | A bounded request with typed input and response mapping | Host transport inside the selected provider |
| Graph or skill | A saved query followed by a transform, wait or decision | Canonical graph and Run authorities |
| Isolated adapter | Local VCS commands, streaming or protocol-specific negotiation | Signed provider under existing extension context |

First-party packages follow the same installation and permission checks as third-party packages. Keep unavoidable bootstrap primitives internal and document why each must ship with the host. A graph action resolves a stable capability. A deployment maps it to an authorized provider and binding. Every external effect crosses the existing Invocation boundary. No parallel package dispatcher, durable queue, graph lifecycle or policy ledger is introduced.

## Alternatives and consequences

A separate registry per UI makes an individual feature cheaper to wire but loses consistent revocation. A single universal HTTP tool given arbitrary URLs gives model arguments too much authority. A catalog projection can be cached, but changes in grants or package activation must invalidate it. Preserve approval and scanning even when a tool becomes invisible mid-turn.

## Migration

Start with a read-only package via #3128 and #3129. Demonstrate it on two surfaces before removing any code. Track retained effects against #3116 and inventory consumers under #3133. Existing scoped exceptions keep their original owner and end condition.
