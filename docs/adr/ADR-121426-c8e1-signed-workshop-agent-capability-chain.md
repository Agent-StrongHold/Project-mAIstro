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
  - maistro-engine#ADR-121426-1c9d
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/workspaces/test_workshop_agent_delegation.py
  - packages/maistro-core/tests/workspaces/test_workshop_agent_capability.py
  - packages/maistro-server/tests/api/test_workshop_agent_grants_api.py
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

ADR-121426-1c9d establishes that unattended effects are not approvable until a real approver
principal exists. This decision supplies the missing half: the authenticated proof that an
autonomous actor acts under the owner's authority, bounded in what, where, and for how long.

## Decision

Delegated admission and resumption **MUST** require a signed capability chain bound to the live
durable grant, in addition to the grant itself. Without a chain resolver or without a proof, the
delegated path **MUST** fail closed (`no agent authority`). Manual actors are unchanged.

The chain (`maistro/workspaces/agent_delegation/capability.py`):

- **Links** are signed `{iss}.{sub}.{cap}.{exp}` tuples: issuer, subject, capability set, expiry.
  Each link **MAY** only attenuate — narrow the capability set, shorten the expiry — relative to
  the link above it. A link that widens is invalid.
- **Keys** are Ed25519, carried as hex. There is deliberately no DID, no Lightning identity, no
  prefix guard: the chain authenticates a key lineage, not an external naming system.
- **Trust** is a user root, resolved through an injected `TrustedUserRoots` protocol. Trust is
  never caller-supplied; the production boundary ships fail-closed (`trusted_user_roots=None`) and
  names the custody gap rather than silently accepting roots.
- **Possession proofs** are bound to the concrete action, Workspace, Project, agent and Run, with
  a freshness window. A proof for one Run never authorizes another; a stale proof never authorizes
  anything.
- **Per-link checks** cover signature, expiry and attenuation at every verification.
- **Provenance is public-identity-only.** No signatures and no private keys are persisted; what is
  recorded is who delegated to whom, for what, until when.
- **Revocation rides the existing durable grant store.** Revoking the grant invalidates every chain
  rooted in it; there is no second revocation surface to keep in sync.

The proof is threaded through `RunStoreBoundary.create_run` and `require_run_resumption`
(`capability_proof`), and through `durable_runs.run_durable_graph`, `resume_durable_graph` and
`_enforce_resumption_authority`, so the proofless scheduler due-resume fails closed for delegated
Runs.

## Alternatives considered

- **Grant row alone (status quo of PR #2900).** Authority without authentication of the presenter;
  no attenuation; no expiry shorter than revocation. Rejected — it cannot satisfy §10.3 and makes
  unattended admission indistinguishable from a stolen identifier.
- **DID / Lightning-based identity with prefix guards.** Couples delegation to an external naming
  and payment system and adds a trust surface the chain does not need. Rejected for this
  primitive; nothing here prevents a later resolver from mapping roots into such a system.
- **Persisting signatures or private material for audit.** Rejected — provenance needs the public
  identity lineage, not the secrets; persisting them would make the audit trail a liability.
- **A separate revocation table for chains.** Rejected — two revocation surfaces drift; the grant
  store already re-decides at every admission and resumption.

## Consequences

- Delegated Runs carry an authenticated, attenuated, expiry-bound proof of the owner's intent;
  the grant row becomes the durable root of that proof rather than the proof itself.
- Effect-boundary re-evaluation, approval-to-payload-digest binding, and `expires_at` /
  `capabilities` columns on the grant row remain open and are tracked on the W1 lane (#3231);
  this decision covers the signed chain only.
- Trusted-user-root custody is an explicit production gap until a custody mechanism is wired; the
  boundary fails closed in the meantime, which is the correct default.
- The conformance suite runs across three backends with conductor-seed roots on
  `m/44'/9000'/<index>'`, plus a pure verifier suite and an HTTP round trip that proves a live
  grant without a chain refuses.

## Ratification

Accepted by the project owner on 2026-12-21 under the ratification of every ADR the Persistent
Agent specification binds to. Lands with the code in PR #3244 (`workshop/signed-delegation-rebased`,
rebased onto the #2900 seam with no source changes).
