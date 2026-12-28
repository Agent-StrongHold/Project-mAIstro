---
id: ADR-121926-3807
title: "Revision bound convergence and retirement evidence"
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
substrate: ["maistro-engine#ADR-081226-a66b","maistro-engine#ADR-081226-6b46"]
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Reliability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121926-3807 | Revision bound convergence and retirement evidence

## Context

This proposal has no executable contract evidence yet. Its implementation issues own the required behavioral tests.

A Python import graph cannot see every Express proxy. A green job can also contain no executed cases for a required provider. Subjective closure permits exported contracts and mock adapters to stand in for product behavior.

## Decision

Require the supported surface, exact SHA, launch configuration, selected backend, provider identity, scenario, expected and observed physical calls, and executed, failed and skipped counts in closure evidence. Record anonymized correlation handles rather than payloads or keys. Document what an environment could not exercise. A missing required case leaves the claim open.

Keep M1 evidence for #446 separate from downstream provider certification. Preserve the narrow Jira and Airtable deferral under #55. A new bypass is never covered by that exception. A downstream-only service needs verifiable packaging and support evidence before exclusion. Component tests, assembled process tests and independent deployment evidence are separate claims.

## Alternatives and consequences

A single global test-count threshold can hide a lost route. An exhaustive matrix on every commit wastes resources. Run focused contract tests for changed boundaries, and require complete supported profiles before the corresponding closure. Detect stale inventories using operation identity and source symbols. Use line numbers for navigation only.

## Retirement

Record all callers including dynamic launchers, historical snapshots and installed extensions. Migrate writes through one path, compare reads offline, drain pinned Runs, disable the alias and test negative startup and dispatch. Retain read-only recovery and archive paths subject to retention. Require rollback rehearsal before deletion. See #3122.
