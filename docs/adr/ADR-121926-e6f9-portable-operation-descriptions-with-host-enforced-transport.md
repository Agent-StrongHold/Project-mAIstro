---
id: ADR-121926-e6f9
title: "Portable operation descriptions with host enforced transport"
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
substrate: ["maistro-engine#ADR-104","maistro-engine#ADR-100526-9c55"]
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: [boundary]
tests:
  - tests/test_provider_operation_profile.py
layer: Tools
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121926-e6f9 | Portable operation descriptions with host enforced transport

## Context

The cited tests cover descriptor shape only. Host behavior remains proposed.

A data-only operation must be portable across deployments. Copying an environment URL, token or grant would also copy authority that belongs to the target site.

## Decision

Package the operation file as a versioned artifact referenced by the existing signed extension envelope. Keep the envelope closed. Negotiate the artifact version before parsing. Accept JSON or a constrained YAML representation of the same data model. Reject duplicate keys, custom tags, anchors, aliases, unsupported scalar types and oversized input before schema validation. Use deterministic serialization for content identity under the existing verified package contract. A repacked file requires a newly verified package even if its normalized operation semantics match.

An operation declares a stable capability, method, relative route, typed slots, response projection and bounds. Only read operations enter the first profile. The host owns the effect floor. Treat a network read as outbound even if the package declares a local function. Validate the instance and resource from an authorized binding. Reject absolute URLs, authority overrides, path traversal, arbitrary headers, executable expressions and unapproved redirects. Encode every variable segment exactly once and build the query from validated fields. Validate response shape before handing data to another node. A packaging error cannot select another provider.

## Alternatives and consequences

An unrestricted template language would turn a vendor mapping into a programming environment without code review. Keep transformations to a small closed set. Move nontrivial authentication, signed requests, custom pagination and ambiguous write semantics to an adapter. Extend the data profile only with negative tests and version negotiation.

## Migration

The example artifacts under [the integration plan](../architecture/provider-independence/README.md) are design fixtures. They confer no authority. Preserve existing adapters until the host proves parity against their real consumer contracts. See #3117.
