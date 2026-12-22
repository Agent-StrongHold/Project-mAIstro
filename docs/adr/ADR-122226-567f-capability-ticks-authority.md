---
id: ADR-122226-567f
title: "Capability ticks — authority is computed per answer over a rung table, never read from a role; the agent's ticks are a strict subset of its delegating principal's"
repo: maistro-engine
kind: adr
layer: Governance
status: Proposed
created: 2026-12-22
history:
  - status: Proposed
    date: 2026-12-22
    reason: "Design input for W8 (#3243) and the attention budget (#3300); makes the §10.2 authority matrix structural. Lands with W0 spike S-1 (#3229)."
substrate:
  - maistro-engine#ADR-121426-1c9d
  - maistro-engine#ADR-100126-b118
implements: []
related:
  - maistro-engine#ADR-122226-bc61
  - maistro-engine#ADR-122226-e64f
  - maistro-engine#ADR-100126-b118
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests: []
---

# ADR-122226-567f — Capability ticks

**Status:** Proposed. Lands with W0 spike S-1 (#3229). Design input for W8 (#3243) and the
attention budget (#3300). Evidence and adopter's notes: `docs/architecture/reviews/2026-12-22-collaboration-primitives.md` §2.1.

## Context

Spec §10.2 states the authority matrix as prose: the persistent agent "MUST NOT independently
settle lifecycle state owned by a canonical service." Prose is enforced by per-service checks,
and a check can be omitted — which is the original form of the CUT-05 finding. §10.3 states
that delegation narrows authority, but with no single vocabulary that both the delegating and
the delegated side check against. §12.4 asks every typed operation to carry authorization; it
does not say what *shape* that authorization has.

The persistent agent is the first actor in this system whose authority is *derived* (from a
delegating user) rather than *owned*. That makes "what may this caller do" a computed fact, and
it needs a representation that can be computed the same way by every service.

## Decision

Authorization is expressed as **capability ticks**.

1. A **role** (Owner / Editor / Participant / None) on a thing in the project tree is a *fact*.
   It grants nothing by itself.
2. An **answer** is computed per `(caller, thing, workspace)` from the role rows, the thing's
   place in the tree, and the kind's **rung table**. It yields a set of **ticks** — a fixed
   vocabulary (`read`, `propose`, `submit`, `settle`, `interrupt`, …) — each naming the
   canonical methods it *gives* (e.g. `propose → [GoalProposer.submit, GraphProposal.create]`;
   `settle → [GoalService.transition]`).
3. Authorization code **consumes answers, never roles**. A method checks for a tick; it does not
   inspect a role. A role row with no rung-table entry grants nothing.
4. **`caller` comes from trusted admission** (spec §3.1 rule (e)), never from request input.
5. **An actor's ticks are a strict subset of its delegating principal's.** Delegation (§10.3)
   is tick narrowing. No operation widens ticks; any path that could is a defect.
6. **Every typed operation contract (§12.4) names its required tick**, so the transport adapter
   and the capability invocation runtime check the same thing.

### Consequences

- The §10.2 matrix becomes **structural**: an agent actor has no `settle` tick because no rung
  grants it one. "The agent submits, never settles" holds by construction.
- **The attention budget (#3300) is a tick.** A user's interrupt mode is a grant or refusal of
  the `interrupt` tick on their own attention thing. *Never disturb* is the *absence* of the
  tick — which is why AC-64 ("the model cannot override") is a theorem rather than a guard.
- A new canonical service adds a row to the vocabulary and a column to each kind's rung table;
  it does not add an authorization path.
- Roles remain a useful *administrative* surface (who is an Editor) and a poor *enforcement*
  surface. Tools may show roles; code must check ticks.

## Status and obligations

- **Proposed** until spike S-1 returns a verdict: can goal, graph-proposal and run services be
  expressed as rung tables over one vocabulary **without a second authorization path**? A
  service that needs its own check is evidence against the shape and the spike must say so.
- On Acceptance, the `tests` front-matter names the conformance suite that asserts: (a) an
  agent actor cannot reach a `settle`-gated method under any delegation; (b) narrowing is
  monotone (delegated ⊆ delegator) for every operation; (c) `caller` is never read from input.

## Alternatives considered

- **Keep the matrix as prose + per-service checks.** What exists today. A check can be omitted;
  the CUT-05 finding is that one was.
- **ACLs per resource.** Equivalent in power to rung tables but per-resource rather than
  per-kind; multiplies rows with the tree and gives no single vocabulary for operation contracts.
- **Capability tokens (macaroons, etc.).** Carries *what* was granted, not *why*; cannot answer
  "may this principal do X" without the token, which breaks admission for a principal who has
  not yet asked for anything. Ticks compute the answer; tokens would cache one.

## References

- Pi Roam `docs/things.md`, `docs/sessions.md` (`SessionAccess`, "the answer is computed, never
  read from a role"; `callerKey` never from input) — the shape, adopted; the single-owner
  deployment model around it, rejected.
- Spec `docs/architecture/persistent-agent.md` §3.1(e), §10.2, §10.3, §12.4, §13.3.1.
- #3229 (W0 spike), #3243 (W8), #3300 (attention), #3230 (AC-64).
