---
id: ADR-121926-b398
title: "Version pinned operations and portable project configuration"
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
contracts: []
tests: []
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121926-b398 | Version pinned operations and portable project configuration

## Context

This proposal has no executable contract evidence yet. Its implementation issues own the required behavioral tests.

Independent package updates must coexist with long-running workflows and operator revocation. An export that carries live credentials or an existing approval would give a new installation authority it has not granted.

## Decision

Before first use, bind an operation to a verified package digest, contract version and scoped binding identity within canonical execution evidence. Preserve that selection on resume. A fresh security check is mandatory before each effect. Revocation wins over a pin. Never silently upgrade a paused Run or mint a new idempotency key to bypass an unknown outcome.

Stage a candidate in a Workspace, preview schema and permission deltas, require approval for broader rights and activate atomically for new work. Rollback switches subsequent admissions to a compatible installed digest. Reject uninstall with an actionable dependency list while saved definitions or active Runs require it. Keep historical evidence readable after eventual removal.

Exports carry logical resource aliases, approved package references, nonsecret defaults and permitted display overrides. Import as inactive, reconcile dependencies and prompt for local binding decisions. Use the existing Workspace importer and exporter. No credentials, absolute host paths, active principal grants, live IDs or approval receipts cross installations.

## Alternatives and consequences

Always selecting latest simplifies packaging but breaks deterministic resume. Keeping all historical packages executable forever undermines revocation. Retain only the executable versions needed for authorized work, and preserve audit records separately. See #3139 and #3140.
