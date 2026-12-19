---
id: SPEC-121926-ebb1
title: "Extract configuration and operation resolution boundaries"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-081226-6b46","maistro-engine#ADR-104","maistro-engine#ADR-105"]
implements: ["maistro-engine#ADR-121926-d5af"]
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Foundation
owners: []
---

# SPEC-121926-ebb1 | Extract configuration and operation resolution boundaries

## Contract

Characterize current behavior around the changed seam. Keep one product entrypoint. Move URL redaction below the configuration and container import boundary. Derive eligible operation projection from existing registration and keep turn handling focused on sequencing. Preserve cancellation and exception ownership while moving helpers.

## Acceptance criteria

- [ ] **AC-1** In a fresh process import configuration and format an invalid DSN with a secret sentinel. Assert absence of the sentinel and no container import caused by formatting.

- [ ] **AC-2** Exercise empty configuration, explicit SQLite, composed PG and driver-qualified PG. Record migration and selected runtime backends separately. Canonical acceptance fails on an unintended runtime.

- [ ] **AC-3** Compare allow, deny, cancellation, expired grant and unavailable paths through the same chat route before and after extraction. Preserve a single Run, identical approval identity and no extra credential read.

- [ ] **AC-4** Report function complexity delta and eager, lazy and type-only import edges separately. Fail on a new runtime cycle or competing registration authority. Avoid a module split that just transfers a long dispatch table.

## Verification

<!-- ac-state: unproven AC-1 - pending an isolated import and product-route regression run (#3137) -->
<!-- ac-state: unproven AC-2 - pending an isolated import and product-route regression run (#3137) -->
<!-- ac-state: unproven AC-3 - pending an isolated import and product-route regression run (#3137) -->
<!-- ac-state: unproven AC-4 - pending an isolated import and product-route regression run (#3137) -->

Exercise the actual supported entrypoint under [#3120](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3120). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3137](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3137) | Remove configuration back-import and isolate bootstrap composition |
| [#3138](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3138) | Extract chat tool projection and resolution from the product orchestrator |

## Rollback and compatibility

Retain the old public import as a forwarding alias only while callers exist. Never add a parallel owner to simplify the extraction.
