---
id: ADR-122126-4e97
title: "Agent-actor self-write exposure mode — the same gate, no self actor"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-21
accepted: 2026-12-21
substrate:
  - maistro-engine#ADR-057
  - maistro-engine#ADR-070426-9f47
related:
  - maistro-engine#SPEC-249
  - maistro-engine#SPEC-062126-6a31
  - maistro-engine#ADR-072
  - maistro-engine#ADR-073
  - maistro-engine#ADR-013
implements: []
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-turing/tests/test_self_write_guardrails.py
  - packages/maistro-core/tests/memory/test_exposure_mode.py
layer: Memory
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-21
    reason: "Epic #908 slice `self-write-guardrail-invariants` (#2989) left the research note's leaf question open: which exposure mode is correct for a self-model store, and what an agent-actor self-write means under ADR-057 when the writer and the subject are the same agent."
  - status: Accepted
    date: 2026-12-21
    reason: "The decision is executed and regression-tested in the same change: the fail-closed authority tests, the bridge-end-to-end denial path, and the non-redesign pins land with this ADR; no new store, flag, or product surface ships with it."

---

# ADR-122126-4e97: Agent-actor self-write exposure mode — the same gate, no self actor

## Context

The M8-I research note ([908](../research/908-persistent-agent-self-models-and-learned-capability-awareness.md),
family G) names one open leaf question before any self-model persistence lands:

> which exposure mode is correct for a self-model store, and what does an agent-actor
> self-write even mean under ADR-057 when the writer and the subject are the same agent?

ADR-057 / SPEC-249 ship the write-authority gate (`maistro.memory.exposure`), and
SPEC-062126-6a31 wired it into every mutating memory store as the first statement:
an undeclared exposure mode refuses every mutation (`MemoryUndeclaredModeError`),
and an agent-actor write under `SYSTEM_MANAGED` raises `MemoryWriteDenied` — there
is no implicit default anywhere. ADR-070426-9f47 adopts the self-model guardrail
invariants G1–G18 as mandatory acceptance criteria. What does not exist yet is a
decision for the self-write case itself: `maistro_turing.self_model` ships value
types only — no repo, no activation graph, no store — so today's only self-write
surfaces are the Turing memory bridge, actor, and producers, all of which write
episodic memory through shipped stores.

## Decision

1. **There is no self actor.** Writer and subject being the same agent does not
   create a third authority. An agent-actor self-write *is* an agent-actor write
   (`Actor.AGENT`): it passes the same `require_write_authority` gate at the same
   store boundary as every other write, and the ADR-057 matrix decides. No
   exemption, no bypass, no new `Actor` member, and no authorization path that
   exists only because a write is about the writer.

2. **Fail-closed by default; no implicit mode.** A self-model store, when one
   lands, declares its `MemoryExposureMode` explicitly at construction, exactly
   like every other store. Undeclared mode fails closed with
   `MemoryUndeclaredModeError` before any state changes (SPEC-062126-6a31). Until
   a store exists and declares a mode, there is no self-model write authority at
   all — which is today's state, and this decision ratifies it rather than
   loosening it.

3. **The expected mode, when the store lands, is `agent_managed`** — per ADR-057's
   own consumer note (autonoetic agents write their own state) — with ADR-070426-9f47's
   G1 (Warden scan), G2 (per-request budget), and G17 (forensic tagging) landing in
   the *same PR* as the write path, and any load-bearing facet/passion edge held to
   G12's operator review. A curated-context deployment may declare `system_managed`
   or `hybrid` instead; the engine never branches on product identity to pick the
   mode (ADR-019 / ADR-030, and ADR-057's own CI-grep acceptance criterion).

4. **The scope rule is unchanged.** Self-facts are memory like any other: the
   canonical scope (`ADR-013`, compiled twice in `maistro.memory.scopes`) is selected
   by the caller, a self-write cannot widen who may read what it wrote, and evidence
   a self holds about *another* principal cannot be promoted into that principal's
   user model by the writer (`CrossUserPromotionError`; promotion into the user model
   stays the owner-only audited revision path).

5. **The non-redesign pins are executable and stay executable.** A self-write may
   not redefine Persona (no `persona_hints` writes outside the user-model's
   owner-only revision path), authorization (the decision reads only declared mode +
   actor + per-block tag, never block content), Goal truth (no self-model code writes
   Goals, Runs, or NodeRuns; canonical Goal writes ride the authorized
   `ScopedGoalStore` with delegated authority only), or memory ownership (scope rule
   and promotion authority unchanged). The executed checks live in
   `packages/maistro-turing/tests/test_self_write_guardrails.py` and run in CI
   against the shipped stores — not against a parallel harness.

## Consequences

- A future Phase 3 self-model store cannot arrive with its own authority story: the
  moment it persists anything, it is a memory store, and every rule in this ADR and
  in ADR-057 applies to it from the first write.
- The self_model persistence tripwire in the executed check set fails when
  `maistro_turing/self_model/` stops being value-types-only, so guardrail-bearing
  implementation cannot land silently ahead of its invariants.
- The Turing memory bridge is deliberately *not* an authority of its own: it is a
  validated seam over shipped stores, so a self-write that slipped past the Warden
  layer still meets the write-authority gate (defense in depth, tested end-to-end).

## Non-goals

- Choosing the G12 operator-review design (`self_contributor_pending` and friends) —
  that sign-off remains open per ADR-070426-9f47's own consequences, and this ADR
  does not pre-empt it.
- Specifying any schema, migration, or config surface for the (nonexistent) self-model
  store. No store, flag, or product surface ships with this decision.
- Multi-self reconciliation semantics — out of scope in ADR-070426-9f47 and unchanged here.
