---
id: SPEC-121926-8713
title: "Evidence matrix and retirement gate"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-081226-a66b","maistro-engine#ADR-081226-6b46"]
implements: ["maistro-engine#ADR-121926-3807"]
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: Governance
owners: []
---

# SPEC-121926-8713 | Evidence matrix and retirement gate

## Contract

Track claims by supported product entrypoint, canonical owner, provider profile, backend and revision. Keep each fixture isolated. Compare expected external calls with recording providers and durable Invocation rows. Record whether the evidence was static, component-level, assembled or independently reproduced.

## Acceptance criteria

- [ ] **AC-1** Seed a direct Express proxy, a Python widget request, a stale locator and a legitimate provider implementation. Detect each unauthorized dispatch and avoid flagging the governed provider as an escape.

- [ ] **AC-2** Use the same PG instance across producer and observer. Admit a Run, interrupt execution, reconnect and cancel through an authorized alternate surface. Verify correlation from Workspace through Attempt and audit. A competing principal must not mutate it.

- [ ] **AC-3** Fail the corresponding closure claim when the revision differs, the backend is wrong, a required scenario was skipped, a route was omitted or only mock evidence is present. Report optional exclusions independently.

- [ ] **AC-4** Reject premature retirement with a saved reference, pinned Run or supported launcher. After migration and drain demonstrate negative dispatch, prior history readability and a rehearsal of the rollback path.

## Verification

<!-- ac-state: unproven AC-1 - pending the revision-bound acceptance job (#3142) -->
<!-- ac-state: unproven AC-2 - pending the revision-bound acceptance job (#3142) -->
<!-- ac-state: unproven AC-3 - pending the revision-bound acceptance job (#3142) -->
<!-- ac-state: unproven AC-4 - pending the revision-bound acceptance job (#3142) -->

Exercise the actual supported entrypoint under [#3122](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3122). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3141](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3141) | Extend effect inventory across launchers and detect new provider coupling |
| [#3142](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3142) | Run revision-bound portability and canonical acceptance suites |

## Rollback and compatibility

Keep a failing claim open. Narrow the supported matrix only through its owning product decision, with an explicit reason visible to reviewers.
