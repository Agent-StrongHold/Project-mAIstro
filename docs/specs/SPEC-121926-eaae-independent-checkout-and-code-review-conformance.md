---
id: SPEC-121926-eaae
title: "Independent checkout and code review conformance"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-104","maistro-engine#ADR-105","maistro-engine#ADR-121626-c306"]
implements: ["maistro-engine#ADR-121926-e83d"]
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Connectivity
owners: []
---

# SPEC-121926-eaae | Independent checkout and code review conformance

## Contract

Use one saved graph with source.status, source.diff, source.record, source.publish, review.open, review.checks and an explicitly approved review.merge. Track immutable published revision, native change identity, repository instance, namespace and reviewer separately. The project resolves resource aliases. The graph receives no credentials or vendor-specific URLs.

## Acceptance criteria

- [ ] **AC-1** Run Git and Jujutsu against GitHub, an approved internal Gitea, GitLab and no forge. Keep the graph identical in all eight cells. In the two local-only cells verify local diff and record, plus explicit unavailability for remote operations.

- [ ] **AC-2** Exercise colocated and non-colocated jj, a rewritten change, a moved bookmark, nested namespaces and two servers with identical repository names. A resource cannot resolve to a different instance by accident.

- [ ] **AC-3** Simulate a lost create acknowledgement. Reconcile the review by durable intent and repository identity before retry. One remote review exists. Attach checks to the exact head. Reject a stale-head or denied merge.

- [ ] **AC-4** Bind a separate issue tracker. Render review and tracker URLs from provider results. Unsupported checks remain distinguishable from passed, pending and failed. No network call to an unbound forge is allowed.

## Verification

<!-- ac-state: unproven AC-1 - pending the VCS and forge fixture matrix (#3136) -->
<!-- ac-state: unproven AC-2 - pending the VCS and forge fixture matrix (#3136) -->
<!-- ac-state: unproven AC-3 - pending the VCS and forge fixture matrix (#3136) -->
<!-- ac-state: unproven AC-4 - pending the VCS and forge fixture matrix (#3136) -->

Exercise the actual supported entrypoint under [#3119](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3119). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3134](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3134) | Resolve VCS, forge and tracker independently for each Project |
| [#3135](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3135) | Implement Git and Jujutsu source operations behind a shared contract |
| [#3136](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3136) | Prove review parity across GitHub, internal Gitea and GitLab |

## Rollback and compatibility

Preserve historical references. Migrate old host hints only when the Project has one verified match. Local-only work stays available while ambiguous resources await binding.
