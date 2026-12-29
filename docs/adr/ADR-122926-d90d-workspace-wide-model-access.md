---
id: ADR-122926-d90d
title: "Model access is granted per Workspace with optional Project limits"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-29
accepted: 2026-12-29
history:
  - status: Proposed
    date: 2026-12-29
  - status: Accepted
    date: 2026-12-29
    reason: owner decision on #3332 that model access applies Workspace-wide with optional per-Project limits
substrate:
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-081226-a66b
implements: []
related:
  - maistro-engine#ADR-122826-b452
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/capabilities/test_model_access.py
  - packages/maistro-server/tests/api/test_model_access_api.py
ac-modules:
  AC-1: maistro.capabilities.model_access
  AC-2: maistro.capabilities.model_access
  AC-3: maistro.capabilities.binding_store
  AC-4: maistro.container
  AC-5: maistro_server.main
  AC-6: maistro_server.api.model_access
layer: Ability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-d90d: Model access is granted per Workspace with optional Project limits

## Context

On a default installation `maistro-server` could not complete a chat turn or a task
([#3332](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3332)). The conductor
invented a `model.chat` Binding scoped to project `agent-runtime` on every call, while the
Container registered the gateway credential under project `default`. Separately, every
Container boot minted a compatibility Binding with a random id, so revoking it lasted only
until restart ([#3333](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3333)).

## Decision

1. **Workspace grants.** A model access grant covers every Project in one Workspace,
   including Projects created later. It may be limited to named Projects and named models,
   and may narrow the models further for a single Project. An empty model list allows the
   models the configured gateway serves.
2. **No implicit access.** A fresh installation grants nothing. `maistro-server` does not
   create the compatibility Binding.
3. **Canonical storage.** Grants are stored in the canonical Binding store under the Root
   Project with capability `model.access`, so no new table or field is needed. Use in a
   Project derives an ordinary per-Project `model.chat` Binding with a stable id. Binding
   resolution and `ModelChatEgress` refuse a derived Binding unless its grant is live, and
   the gateway credential is registered only in the scope a grant covers.
4. **Resolution.** `maistro-server` chat and tasks call models through
   `AdmittedModelCalls`, using the Run's own Workspace, Project and actor. A Project-specific
   Binding declared in `model_bindings` (other than evaluators and disabled entries) takes
   precedence. Otherwise the oldest covering grant that allows the requested model is used.
   The conductor's model choice is a preference, and a grant substitutes its first allowed
   model when needed. Without access, chat answers 403 `model_access_required`.
5. **Who decides.** Grants spend the deployment's gateway credential, so only a deployment
   administrator creates them. Workspace members can read them, and a Workspace owner or an
   administrator can revoke them, under `/v1/workspaces/{workspace_id}/model-access`.
6. **Compatibility Binding.** Compositions that still use it get one stable id, and a
   revocation survives restart.

## Acceptance criteria

- [x] **AC-1** No model call succeeds before a grant exists, and one grant then serves every
  Project in the Workspace.
- [x] **AC-2** Project and model limits hold, and the egress refuses an ungranted model.
- [x] **AC-3** Revoking a grant invalidates every Binding derived from it.
- [x] **AC-4** The compatibility Binding keeps its id across restarts, grants persist, and
  revocations of either survive restart.
- [x] **AC-5** A default server refuses chat until access is granted, then completes chat
  and tasks with no test-registered credential, and refuses again after revocation.
- [x] **AC-6** Only administrators grant, members read, and owners can revoke.

## Consequences

### Positive

- Chat and tasks work on a configured deployment without editing configuration files.
- Each model call is attributed to the real Run, scope and actor.

### Negative / Trade-offs

- An existing deployment that relied on the invented Binding must create a grant.
- Changing a grant's terms means creating a new grant and revoking the old one.
- Without a database, grants do not survive restart.

### Neutral

- Users connecting their own provider credentials, and live model discovery, are later
  work. hive-conductor is unchanged.
