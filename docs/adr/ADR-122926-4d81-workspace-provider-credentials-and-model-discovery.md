---
id: ADR-122926-4d81
title: "A Workspace connects its own provider key and lists that provider's models"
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
    reason: owner asked to let users bring a provider key and list models from the connected gateway
substrate:
  - maistro-engine#ADR-122926-d90d
  - maistro-engine#ADR-081226-6b46
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/capabilities/test_gateway_model_discovery.py
  - packages/maistro-core/tests/capabilities/test_provider_connection.py
  - packages/maistro-server/tests/api/test_provider_connection_api.py
ac-modules:
  AC-1: maistro.capabilities.provider_connection
  AC-2: maistro.capabilities.provider_connection
  AC-3: maistro.capabilities.provider_connection
  AC-4: maistro.capabilities.model_access
  AC-5: maistro.capabilities.model_access
  AC-6: maistro_server.api.model_access
layer: Ability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122926-4d81: A Workspace connects its own provider key and lists that provider's models

## Context

Workspace model access ([ADR-122926-d90d](ADR-122926-d90d-workspace-wide-model-access.md))
could spend only the deployment gateway credential, and `GET /v1/models` still
advertised four fixed tier names. A fresh installation with no operator key
had no way to connect a provider, and a caller could not see the models that
provider actually serves. Setup cards already tell users to keep API keys out
of chat.

## Decision

1. **Bring your own key.** A Workspace owner, or a deployment administrator,
   connects one OpenAI-compatible provider for that Workspace: a base URL and
   an API key. The key is stored in the encrypted `UserCredentialStore` under
   `MAISTRO_DATA_DIR` (default `~/.maistro`). Connection metadata is stored
   beside it. Neither list nor discovery responses include the key.
2. **Prove the key before saving.** Connect and the test route call the
   provider's `/models` catalog through the approved gateway HTTP seam. The
   destination is checked by outbound policy and is not added to the
   process-wide allowlist. A private or loopback provider is reachable only
   when the deployment has already allowed that origin. A failed probe stores
   nothing. Error messages name the failure class and never echo the key, the
   URL, or the upstream body.
3. **Live discovery.** `GET /v1/workspaces/{workspace_id}/model-access/models`
   returns the connected provider's catalog. If the Workspace has no
   connection, it lists the deployment gateway instead. A failed fetch is
   reported as undiscovered, with a classified error, rather than as a
   substitute catalog.
4. **Spend the connected key.** When a Workspace has a connection, grants and
   chat use that key and that provider address. A Workspace owner may create
   such a grant. Without a connection, grants still require a deployment
   administrator and the deployment gateway credential. A change to the
   provider address, organization, project, or credential reference creates a
   new derived Binding, because an existing Binding cannot be rewritten.
5. **Durability.** The encrypted store and the connection record survive a
   process restart. Grants still follow the Binding store's durability. The
   shipped image stores them under `/var/lib/maistro/provider`, which the
   image creates for uid 65532 and Compose mounts on a named volume. A local
   process still defaults to `~/.maistro` when `MAISTRO_DATA_DIR` is unset.
6. **Rate limits stay with the provider.** A 429 is recorded for that
   provider's address. It does not block another Workspace provider or the
   deployment gateway.

## Acceptance criteria

- [x] **AC-1** A connected key is stored and never returned by the public view.
- [x] **AC-2** A rejected key is not stored.
- [x] **AC-3** Reopening the store recovers the same connection and key.
- [x] **AC-4** Chat uses the connected provider address and key when the
  deployment has no gateway credential.
- [x] **AC-5** Discovery returns the connected provider's live model ids.
- [x] **AC-6** Owners connect a provider and members can list its models;
  members cannot connect a provider or grant access.

## Consequences

### Positive

- A Workspace can reach models without an operator editing environment
  variables.
- Model pickers can show the catalog the provider actually serves.

### Negative / Trade-offs

- One provider connection per Workspace. Replacing it overwrites the previous
  key.
- Direct provider chat uses the connected OpenAI-compatible address. A
  provider that is not OpenAI-compatible still needs a gateway in front of it.

### Neutral

- hive-conductor is unchanged. Workshop setup cards can call these routes
  later.
