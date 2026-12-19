---
id: ADR-121926-e83d
title: "Independent checkout forge and tracker bindings"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-104","maistro-engine#ADR-105","maistro-engine#ADR-121626-c306"]
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Connectivity
owners: []
---

# ADR-121926-e83d | Independent checkout forge and tracker bindings

## Context

This proposal has no executable contract evidence yet. Its implementation issues own the required behavioral tests.

A checkout identifies local work. A forge identifies a remote collaboration service. A tracker identifies an issue or work item. A single repository string cannot express a Jujutsu checkout, an internal Gitea review, and a different tracker.

## Decision

Bind these roles independently using the existing Project and capability authorities. The Project owns logical aliases and resource identity. A local binding supplies provider instance, authorized resource and scoped credential references. A source adapter owns native checkout mechanics. A forge adapter reports native review identifiers, immutable published revision, canonical URL, check evidence and support flags. A tracker adapter owns work-item links. Prompts receive verified URLs from resolved resources.

Treat provider instance, repository ID, object kind and native ID as the external reference. Keep jj change ID distinct from current commit ID and bookmark. Compare against the exact published head before an approved merge. Never infer a remote check from local success. An unavailable operation yields a typed unsupported result, with no automatic provider substitution. Local work remains available without a forge.

## Alternatives and consequences

Changing only the GitHub base URL cannot model GitLab merge requests, namespaces or permissions. Emulating a forge in the local adapter would make a local success indistinguishable from a published review. Retain the original native state alongside normalized values. Prefer an explicit unsupported result over a lossy conversion.

## Migration

Resolve existing host hints only when unambiguous. Preserve clone-host restrictions and historical links. Require explicit instance binding and approval for an internal endpoint. #3134 through #3136 cover the transition.
