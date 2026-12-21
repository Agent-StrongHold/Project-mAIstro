---
id: ADR-002
title: Spec-first engineering and evidence-driven delivery
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-04-26
substrate:
  - maistro-engine#ADR-095
implements: []
related:
  - maistro-engine#ADR-097
  - maistro-engine#ADR-082226-ff3c
  - maistro-engine#ADR-082526-ef55
supersedes: []
blocks: []
blocked-by: []
contracts: [behavioral]
tests: []
layer: Foundation
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-04-26
  - status: Accepted
    date: 2026-04-26
---

# ADR-002: Spec-first engineering and evidence-driven delivery

## Context

Originally accepted 2026-04-26 for porting legacy systems. Amended 2026-12-20 to reflect repository-wide automated governance and maintainer approval of combined ADR and implementation PRs. The original decision remains available in Git history.

## Decision

Architectural decisions and measurable specifications precede dependent implementation; they may be reviewed and merged in the same PR. Write failing happy-path and edge-case behavioral tests before implementing new behavior. Implement against the specification, verify meaningful assertions, and run applicable coverage, mutation, code quality, formatting, typing and security gates before promotion. Implementation changes must trace to their governing specification and acceptance criteria. Trivial nonbehavioral typo or rename changes are exempt from the full design workflow, not applicable CI gates. Exceptions must be scoped and justified.

ADR-095 owns branch policy; ADR-097 owns lifecycle status. AGENTS.md, CONTRIBUTING.md and docs/quality-gates.md own current operational procedures and thresholds. ADRs and specifications are separate linked documents where appropriate. Do not claim implementation or acceptance based solely on a checked box.

## Verification

The executable acceptance contract is [SPEC-122026-a002](../specs/SPEC-122026-a002-spec-first-delivery.md). Existing behavioral evidence is reused rather than duplicated. Unverified obligations remain explicit.

## Out of scope

Replacing existing governance infrastructure or weakening existing gates.
