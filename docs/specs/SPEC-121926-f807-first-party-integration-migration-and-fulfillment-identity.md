---
id: SPEC-121926-f807
title: "First party integration migration and fulfillment identity"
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

# SPEC-121926-f807 | First party integration migration and fulfillment identity

## Contract

Inventory each name, alias, display schema, handler, effect class, credential owner and consumer. Select a package, saved query, graph, signed adapter or host service wrapper for each. Replace operations one family at a time. Consumer-facing IDs remain stable during compatibility. Use a common durable wait around subtask reads. Fulfillment remains under the commerce owner with its own order intent.

## Acceptance criteria

- [ ] **AC-1** Demonstrate equal field mapping, pagination and error handling for Jira search, subtask reads, Airtable records, bases and tables through each retained surface. Cache keys include authorized resource and binding scope. Revoke and repeat without serving stale data.

- [ ] **AC-2** Load an old daily-status graph. Resume a prior subtask pause without duplicating the previous effect. Empty, partial, complete, timeout and cancellation paths preserve existing historical behavior.

- [ ] **AC-3** Compare registered aliases, policy metadata and exposed tools to the candidate census. Account for all changes from the audit baseline of 44 names. Remove a provider package without disrupting unrelated operations.

- [ ] **AC-4** Create two different fake print orders within one second. Distinguish their external IDs. Restart after an unknown response and reconcile the original ID before retry. Reject changed content under the same intent. Never place a paid order in a fixture.

## Verification

<!-- ac-state: unproven AC-1 - pending a verified migration against saved consumers (#3118) -->
<!-- ac-state: unproven AC-2 - pending a verified migration against saved consumers (#3118) -->
<!-- ac-state: unproven AC-3 - pending a verified migration against saved consumers (#3118) -->
<!-- ac-state: unproven AC-4 - pending a verified migration against saved consumers (#3118) -->

Exercise the actual supported entrypoint under [#3118](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3118). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3131](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3131) | Move Jira and Airtable reads and saved queries into packages |
| [#3132](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3132) | Migrate saved vendor nodes to generic actions and durable waits |
| [#3133](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3133) | Classify and migrate remaining chat tool families without vendor dispatch |
| [#3143](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3143) | Carry stable order intent through print submission and recovery |

## Rollback and compatibility

Migrate saved definitions with a reversible mapping. Keep aliases for pinned work. Never shadow a live write against both old and new providers.
