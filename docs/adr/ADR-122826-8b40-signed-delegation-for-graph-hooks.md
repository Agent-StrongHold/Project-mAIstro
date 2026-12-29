---
id: ADR-122826-8b40
title: "Delegated graph hook operations require signed, capability-scoped proofs"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-28
accepted: 2026-12-28
history:
  - status: Proposed
    date: 2026-12-28
    reason: follow-up to ADR-121426-c8e1, which left delegated graph hook callers refused
  - status: Accepted
    date: 2026-12-28
    reason: the owner asked for signed-proof support for delegated hooks after refusing grant-only access in PR #3331
substrate:
  - maistro-engine#ADR-121426-c8e1
implements: []
related: []
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/graph/test_hooks.py
  - packages/maistro-core/tests/workspaces/test_workshop_agent_capability.py
ac-modules:
  AC-1: maistro.graph.hooks
  AC-2: maistro.graph.hooks
  AC-3: maistro.runs.store_boundary
  AC-4: maistro.runs.store_boundary
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122826-8b40: Delegated graph hook operations require signed, capability-scoped proofs

## Context

Graph hooks (#94) run a Workspace's versioned graph for a named job such as `canvas.export`. The
owner's decision on #94 is that the persistent agent can trigger that hook and improve its graph.
[ADR-121426-c8e1](ADR-121426-c8e1-signed-workshop-agent-capability-chain.md) requires a single-use
proof over the exact Graph and admission parameters, and `GraphHooks.trigger` builds those inside
the call with fresh identifiers. Until this decision, hooks refused every delegated caller.

## Decision

1. **A proof provider.** A delegated caller passes a `HookDelegate` holding the agent's id and an
   async `prove` callback. `GraphHooks` gives the callback a `HookProofRequest` with the action,
   scope, grant, digest and a copy of the content being signed. The callback may decline by
   raising. `GraphHooks` holds no agent key.
2. **A trigger is signed twice.** A `prepare-hook` proof covers the hook name and validated
   inputs and is spent before the hook's `prepare` step runs or a template is stored. An ordinary
   `admit-run` proof then covers the exact Graph and admission parameters, so admission through
   `RunStoreBoundary.create_run` is unchanged. Both proofs must be under the same grant.
3. **Separate capabilities.** Triggering needs `run`, reading needs the new `hook.inspect`, and
   proposing a candidate needs the new `hook.propose`. The terminal link must hold the capability
   for the operation, including on ordinary Run admission and continuation. A chain that carries
   only `run` therefore gains nothing beyond triggering. Only a human administrator promotes.
4. **One verifier.** `RunStoreBoundary.authorize_hook_operation` verifies and spends `prepare-hook`,
   `inspect-hook` and `propose-hook` proofs with the same checks as admission. It fixes the
   required capability from the action and refuses admission and resumption actions. Reading binds
   the hook name. Proposing binds the hook name, nodes, edges and rationale. Both use the
   Workspace's root Project as scope.
5. **Attribution.** A delegated candidate records the grant id and the public identity of the
   chain that proposed it.

## Acceptance Criteria

- [x] **AC-1**: A delegated trigger needs a proof for its inputs before preparation and a proof
  for the exact admission, and the Run acts as the agent for the grantor.
- [x] **AC-2**: A delegate can inspect and propose with request-bound, single-use proofs, and
  cannot promote.
- [x] **AC-3**: Each operation requires its own capability, and the hook proof path cannot admit
  or resume a Run.
- [x] **AC-4**: A delegated trigger is refused and creates no Run when the grant is replaced
  between its steps.

## Alternatives considered

- **One proof over the hook name, template version and inputs.** Easier to sign in advance, but
  the agent would not be signing what `prepare` derives or the Graph that runs, and admission
  would accept a second, looser kind of proof.
- **A separate prepare step that returns a Graph to sign later.** Works for remote callers, but
  needs server-held or re-verified prepared state. It can be added over the same proofs when a
  remote delegate exists.

## Consequences

### Positive

- The persistent agent can trigger, read and propose hook graphs under the same guarantees as any
  other delegated Run.
- Existing `run`-only chains keep their meaning.

### Negative / Trade-offs

- The provider runs in-process. A provider that signs every request without reading `subject`
  relies on `GraphHooks` to have built what the agent intended.
- A trigger spends two proofs. If the second is declined, the first stays spent and the hook's
  default template may already have been seeded.
- If a grant is revoked while an already authorized proposal is being written, that candidate may
  still be stored. It cannot run without a human promotion.

### Neutral

- A deployment with trusted user-root keys configured verifies delegated hook
  proofs. Missing key material still refuses them. Chains issued before hook
  capabilities were added keep only `run` until they renew. HTTP routes
  continue to serve only the signed-in user.
- This replaces the interim refusal of delegated hook callers in ADR-121426-c8e1.
