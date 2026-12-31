---
id: ADR-121426-c8e1
title: "Signed Workshop Agent capability chain for delegated admission — possession of an attenuated, expiry-bound chain tied to the live grant, never the grant alone"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-15
accepted: 2026-12-21
history:
  - status: Proposed
    date: 2026-12-15
    reason: "Signed capability chain implemented on branch workshop/signed-delegation (935ac1416e) for #2882; ADR file deferred to the merge that carries the code"
  - status: Accepted
    date: 2026-12-21
    reason: "Accepted by the project owner on 2026-12-21: the Persistent Agent specification (docs/architecture/persistent-agent.md, PR #3196) applies this work against this ADR; the owner ratified every ADR that specification binds to. Lands with PR #3244."
substrate:
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-104
implements: []
related:
  - maistro-engine#ADR-121426-1c9d
  - maistro-engine#ADR-092326-7ed7
  - maistro-engine#ADR-122826-b452
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/workspaces/test_workshop_agent_delegation.py
  - packages/maistro-core/tests/workspaces/test_workshop_agent_capability.py
  - packages/maistro-server/tests/api/test_workshop_agent_grants_api.py
  - packages/maistro-core/tests/workspaces/test_delegated_agents.py
  - packages/maistro-core/tests/workspaces/test_delegation_custody.py
  - packages/maistro-server/tests/api/test_agent_custody_api.py
ac-modules:
  AC-1: maistro.runs.store_boundary
  AC-2: maistro.workspaces.agent_delegation.capability
  AC-3: maistro.workspaces.agent_delegation.capability
  AC-4: maistro.runs.store_boundary
  AC-5: maistro.runs.store_boundary
  AC-6: maistro_server.api.workshop_agent_grants
  AC-7: maistro.graph.hooks
  AC-8: maistro.runs.store_boundary
  AC-9: maistro.workspaces.agent_delegation.custody
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121426-c8e1 — Signed Workshop Agent capability chain for delegated admission

## Context

The Workshop Agent delegable principal (PR #2900, `WorkshopAgentGrant`) makes delegated admission
possible: a human owner grants a workspace-scoped agent the right to have Runs admitted on their
behalf, and the production `RunStoreBoundary` re-decides every admission and resumption against the
durable grant so a revocation is effective immediately. The grant row is **authority only**. It is
an unsigned durable record; nothing a caller presents proves that the party presenting it holds the
owner's intent, and nothing in it is scoped to an action, attenuated along a chain, or bounded by an
expiry shorter than "until revoked".

The Persistent Agent specification (`docs/architecture/persistent-agent.md` §10.3) requires
delegation to be signed, expiry-bound, capability-scoped, and re-checked at effect boundaries.
Unattended execution — a Run admitted, scheduled, and resumed with no human in the loop — is exactly
the setting in which "the grant exists in the database" is not sufficient evidence of authority.

ADR-121426-1c9d held that unattended effects were not approvable until a real approver
principal exists. ADR-122826-b452 has since superseded it for run evaluation, where a
Workspace owner's self-improvement flag is the approval. This decision covers a separate need: the authenticated proof that an
autonomous actor acts under the owner's authority, bounded in what, where, and for how long.

## Decision

Delegated admission **MUST** require a signed capability chain bound to the live durable grant,
in addition to the grant itself. Without a chain resolver or without a proof, delegated admission
**MUST** fail closed (`no agent authority`). Manual actors are unchanged.

The chain (`maistro/workspaces/agent_delegation/capability.py`):

- **Links** are signed tuples of issuer, subject, capability set, expiry, grant id, Workspace and
  agent principal, encoded as canonical JSON. Each link **MAY** only attenuate — narrow the
  capability set, shorten the expiry — relative to the link above it. A link that widens either is
  invalid.
- **Grant binding.** Every link names the `grant_id` of the durable grant it was issued for, and
  verification requires that id to be the live grant's. A chain issued for a revoked grant never
  authorizes a later grant to the same agent.
- **Keys** are Ed25519, carried as hex. There is deliberately no DID, no Lightning identity, no
  prefix guard: the chain authenticates a key lineage, not an external naming system.
- **Trust** is a user root, resolved through an injected `TrustedUserRoots` protocol. Trust is
  never caller-supplied. When deployment key material is configured, `maistro-server` resolves
  roots from server-held user keys (#3373). Without that material the boundary stays fail-closed
  and names the custody gap rather than silently accepting roots.
- **Possession proofs** are bound to the concrete action, grant, Workspace, Project and agent, and
  to either the digest of the admission request (the whole Graph and every admission parameter) or
  the exact Run being resumed. Each proof carries a nonce and a freshness window, and the grant
  store records a digest of it on first use, so the same proof is accepted once across replicas.
- **Per-link checks** cover signature, expiry and attenuation at every verification.
- **Provenance is public-identity-only.** The Run records who delegated to whom, for what, until
  when. It stores no signature and no private key. The custody store keeps the current signed
  chain so the runtime can renew it; that store is not Run provenance and is never returned by
  the API.
- **Revocation rides the existing durable grant store.** Revoking the grant invalidates every chain
  bound to it; there is no second revocation surface to keep in sync.

**Continuation.** Once a delegated Run is admitted, the runtime continues it — initial launch,
timer wake-ups, recovery and human approvals — without a new agent signature. Each continuation
re-checks that the same grant is live and that the chain recorded at admission still walks to a
trusted root, is bound to that grant and Workspace, and has not expired. When that recorded chain
has expired, continuation may use the current renewed chain of the same grant (#3373). A caller
may instead supply a fresh `capability_proof` for the same grant, which is verified and spent like
an admission proof. Without a `RunStoreBoundary` or a trusted-root resolver, continuation fails
closed.

**Graph hooks.** `maistro.graph.hooks.GraphHooks` builds the Graph and admission parameters
inside a trigger call, so a caller cannot sign an admission proof for them in advance.
ADR-122826-8b40 defines how a delegate signs them. A hooks instance configured without
trusted user roots still refuses every delegated operation, even when a live grant exists.

**Grant API.** `POST /{workspace_id}/workshop-agent-grants` takes no agent id. The server issues
the caller's persistent agent in that Workspace (#3372), identified as
`maistro-agent:{user}:{workspace}:{type}:{uuid}`, and the caller cannot claim another agent's id.
A grant in that namespace comes only from the record's owner and only in its
own Workspace, and admission and continuation require the record to be live and permit `run`.
Grants issued earlier under `workspace-agent:{workspace_id}` are revoked when the grant store is
wired and stay readable as history. That identifier remains the roster identity described in
ADR-092326-7ed7, which this amendment leaves in place.

## Acceptance Criteria

- [x] **AC-1**: Delegated admission without a proof, or without a trusted-root resolver, is
  refused and creates no Run.
- [x] **AC-2**: A chain link whose capability set or expiry exceeds its parent's is refused.
- [x] **AC-3**: A chain issued for a revoked grant is refused after the same agent is granted again.
- [x] **AC-4**: An admission proof is refused for a different request and is accepted only once.
- [x] **AC-5**: Runtime recovery continues a delegated Run under its recorded chain, or under the
  current renewed chain of the same grant, while the grant is live, and refuses once the grant is not.
- [x] **AC-6**: The grant API derives the agent from the Workspace and rejects a caller-chosen id.
- [x] **AC-7**: Graph hooks configured without trusted user roots refuse every delegated
  operation even when a live grant exists.
- [x] **AC-8**: Admission under a stable agent ID requires the stored record behind it to be
  live and permit running.
- [x] **AC-9**: A configured deployment resolves trusted user roots from server-held keys, renews
  an expired chain of the same grant, and leaves delegation refused when deployment key material
  is missing.

## Alternatives considered

- **Grant row alone (status quo of PR #2900).** Authority without authentication of the presenter;
  no attenuation; no expiry shorter than revocation. Rejected — it cannot satisfy §10.3 and makes
  unattended admission indistinguishable from a stolen identifier.
- **DID / Lightning-based identity with prefix guards.** Couples delegation to an external naming
  and payment system and adds a trust surface the chain does not need. Rejected for this
  primitive; nothing here prevents a later resolver from mapping roots into such a system.
- **Persisting signatures or private material for audit.** Rejected — provenance needs the public
  identity lineage, not the secrets; persisting them would make the audit trail a liability.
- **A fresh agent signature on every continuation.** Rejected — timers, recovery and human
  approvals hold no agent key, so every paused delegated Run would stall. Continuing the Run the
  agent already authorized, under a re-checked grant and chain, keeps revocation and expiry in
  force.
- **A separate revocation table for chains.** Rejected — two revocation surfaces drift; the grant
  store already re-decides at every admission and resumption.

## Consequences

- Delegated Runs carry an authenticated, attenuated, expiry-bound proof of the owner's intent;
  the grant row becomes the durable root of that proof rather than the proof itself.
- Effect-boundary re-evaluation, approval-to-payload-digest binding, and `expires_at` /
  `capabilities` columns on the grant row remain open and are tracked on the W1 lane (#3231);
  this decision covers the signed chain only.
- Trusted-user-root custody is server-held when deployment key material is configured (#3373).
  Without that material the boundary still fails closed.
- The conformance suite runs across three backends with conductor-seed roots on
  `m/44'/9000'/<index>'`, plus a pure verifier suite and an HTTP round trip that proves a live
  grant without a chain refuses.

## Ratification

Accepted by the project owner on 2026-12-21 under the ratification of every ADR the Persistent
Agent specification binds to. Lands with the code in PR #3244 (`workshop/signed-delegation-rebased`,
rebased onto the #2900 seam with no source changes).
