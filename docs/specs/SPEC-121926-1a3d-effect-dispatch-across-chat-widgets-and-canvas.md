---
id: SPEC-121926-1a3d
title: "Effect dispatch across chat widgets and Canvas"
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
layer: Tools
owners: []
---

# SPEC-121926-1a3d | Effect dispatch across chat widgets and Canvas

## Contract

Start at the actual API registration and record the transport reached. Apply existing caller policy first. Resolve exactly one registered operation, obtain only its binding and pass credential references to the provider boundary. A missing operation returns unavailable. Never infer an operation from name similarity. Preserve workflow approval, response scanning and audit.

## Acceptance criteria

- [ ] **AC-1** Invoke a policy-known name after removal. Observe an unavailable result and zero secret resolution, network calls or fallback handlers. Repeat with memory-only and denied calls.

- [ ] **AC-2** For a retained Canvas launcher, exercise chat, image, pipeline-image and edit with a recording provider. Verify denial without authority and correlate each successful effect to a canonical invocation. For retirement demonstrate removal of the launcher and consumer references.

- [ ] **AC-3** Compare graph, chat and widget request mappings against the same authorized fixture. Record the explicit #1195 exception separately until migration. Fail a newly introduced unowned call even if its vendor is already inventoried.

- [ ] **AC-4** Cancel during transport and simulate lost responses. Reconcile unknown results before retry. A response that was delivered but not durably recorded must never be reissued solely for bookkeeping.

## Verification

<!-- ac-state: unproven AC-1 - pending a recorded cross-surface provider trace (#3126) -->
<!-- ac-state: unproven AC-2 - pending a recorded cross-surface provider trace (#3126) -->
<!-- ac-state: unproven AC-3 - pending a recorded cross-surface provider trace (#3126) -->
<!-- ac-state: unproven AC-4 - pending a recorded cross-surface provider trace (#3126) -->

Exercise the actual supported entrypoint under [#3116](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3116). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3126](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3126) | Reject missing chat tools before resolving credentials |
| [#3127](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3127) | Account for standalone Canvas chat and image routes in effect convergence |

## Rollback and compatibility

Keep the gate in front of all handlers. A defective package is disabled for new calls. No fallback to direct HTTP or an unrelated credential.
