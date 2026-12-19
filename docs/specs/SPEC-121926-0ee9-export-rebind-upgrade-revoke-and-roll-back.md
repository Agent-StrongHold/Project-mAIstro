---
id: SPEC-121926-0ee9
title: "Export rebind upgrade revoke and roll back"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-104","maistro-engine#ADR-100526-9c55"]
implements: ["maistro-engine#ADR-121926-b398"]
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners: []
---

# SPEC-121926-0ee9 | Export rebind upgrade revoke and roll back

## Contract

The portable representation contains logical aliases, operation contract versions, package digests and user-approved defaults. An import creates an inactive plan through the Workspace importer. Resolve dependencies on the receiving node. Activation checks compatibility and current grants. Existing Runs retain the selected digest subject to revocation.

## Acceptance criteria

- [ ] **AC-1** Export a project using a credential sentinel. Inspect the archive, preview, logs and errors. Verify no secret, principal grant, absolute local path or execution ID is exported.

- [ ] **AC-2** Import to another node with a different provider. No calls occur until local approval. Repeated import is idempotent. A failed import leaves the previous installation intact.

- [ ] **AC-3** Pause under v1. Stage v2 with a broader permission. Refuse activation without authorization. With approval, direct new work to v2 and resume v1 under current policy. Revoke v1 and reject a stale handle.

- [ ] **AC-4** Roll back new admissions to a compatible version. Completed effects remain completed. An uninstall lists exactly the saved and active dependencies that prevent removal.

## Verification

<!-- ac-state: unproven AC-1 - pending a two-node import and version-switch fixture (#3139) -->
<!-- ac-state: unproven AC-2 - pending a two-node import and version-switch fixture (#3139) -->
<!-- ac-state: unproven AC-3 - pending a two-node import and version-switch fixture (#3139) -->
<!-- ac-state: unproven AC-4 - pending a two-node import and version-switch fixture (#3139) -->

Exercise the actual supported entrypoint under [#3121](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3121). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3139](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3139) | Export portable tool configuration and rebind safely on import |
| [#3140](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3140) | Stage plugin upgrades, rollback and emergency revocation for pinned Runs |

## Rollback and compatibility

A digest change requires verified provenance. A rollback never restores a revoked credential or replays a completed invocation.
