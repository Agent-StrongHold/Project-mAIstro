---
id: ADR-122226-bc61
title: "Sequenced inputs — shared project state is a deterministic fold over one server-sequenced journal; the agent is an ordinary input source"
repo: maistro-engine
kind: adr
layer: Governance
status: Proposed
created: 2026-12-22
history:
  - status: Proposed
    date: 2026-12-22
    reason: "Design input for W8 (#3243) shared-project state; names the §10.7 reconciler projection as the collaboration substrate. Lands with W0 spike S-2 (#3229)."
substrate:
  - maistro-engine#ADR-120226-b0d9
  - maistro-engine#ADR-121426-1c9d
implements: []
related:
  - maistro-engine#ADR-122226-567f
  - maistro-engine#ADR-122226-e64f
  - maistro-engine#ADR-121926-3807
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests: []
---

# ADR-122226-bc61 — Sequenced inputs

**Status:** Proposed. Lands with W0 spike S-2 (#3229). Design input for W8 (#3243) and the
attention budget (#3300). Evidence and adopter's notes: `docs/architecture/reviews/2026-12-22-collaboration-primitives.md` §2.2.

## Context

Spec §13 decides: one agent per project; shared projects are post-v1; **nothing in v1 may
preclude them**. When shared projects arrive, the design question is "several members, one
agent, dozens of pods, one project state." The two familiar answers are CRDTs (merge without a
coordinator) and leader election (one coordinator). Both add a layer.

Spec §10.7 already describes a third thing: an **event-driven durable reconciler** with wake
events as the primary work source, lease ownership with fencing tokens, deduplication of wake
events and commands, durable checkpoints for restart recovery, and the invariant that dozens of
pods never produce duplicate decisions. That is a sequenced journal with a fold on top. The
question is not whether to build one — it is whether to *name* the reconciler's projection as the
collaboration substrate so that goals, proposals and member edits all ride it instead of each
growing a private path.

## Decision

Shared project state is a **deterministic fold over a single server-sequenced journal**.

1. Every state change is an **input** `{kind, args, editor, n, seq, from, at}`. The server
   stamps `seq` from one sequence per project and **never runs the model**.
2. `from` is the authenticated principal — a member, or `agent`. **The project agent is an
   ordinary input source**, never a privileged writer; its reads go through the same barrier a
   view's do (checkpoint + raw inputs since, labelled `seq`/`head`).
3. **Exactly-once by per-editor counter.** The server drops `n ≤ watermark[editor]`; clients
   resend unconfirmed inputs after reconnect. The editor id is stable across reconnects.
4. **Determinism is the model's contract.** `apply(state, input, meta)` uses only its arguments
   and `meta` (`seq`, `at`, a `rand` seeded by `seq`); no clock, I/O or network. Views publish
   `hash@seq`; a mismatch is a refold from checkpoint, never a merge.
5. **Checkpoints** `{modelVersion, epoch, seq, value}` let members and the agent join late and
   let the server trim. The reconciler's projection snapshots *are* the checkpoints.
6. **A model-version bump starts a new epoch.** Inputs from the old epoch are refused, not
   reinterpreted. This is the §11.4 rollback seam for the collaboration layer.
7. **Goal transitions, graph proposals and attention escalations are inputs.** They inherit
   ordering, dedup, replay and crash recovery; none grows a private eventing path.
8. **Presence, cursors and in-progress selection are peer state** — they bypass the sequence and
   are never persisted as project truth.

### Consequences

- No CRDT layer, no leader election. §10.7's lease + fencing is what guarantees one sequencer;
  the fold is deterministic, so every pod and every member computes the same state from the same
  prefix.
- The agent's authority is unchanged by being an input source: it submits inputs it holds a tick
  for (ADR-122226-567f). Being *in* the journal is not being *above* it.
- §12.4's transport obligations (replay, cursor, ordering, backpressure, dedup) become concrete:
  inputs + per-editor counters + checkpoints *are* those obligations.
- The attention budget's escalations are ordered and deduplicated for free — an interrupt
  cannot be delivered twice across pods because it is one input.
- §4.4 stays clean: peer state has no scope to carry because it is not stored.

## Status and obligations

- **Proposed** until spike S-2: express `Goal` transitions and `GraphProposal` lifecycle as
  `apply` functions over one journal, and prove two pods under §10.7 leases produce the same
  fold (AC-02 restated with a concrete artifact). A state that needs a CRDT or a leader is
  evidence against the shape and the spike must say so.
- On Acceptance, `tests` names the conformance suite that asserts: (a) fold determinism under
  input permutation *up to `seq`* and identity under replay; (b) exactly-once under per-editor
  counter; (c) an `agent` input is refused when the agent lacks the tick; (d) epoch refusal.

## Alternatives considered

- **CRDT per entity (goal, proposal, member list).** Merges without a coordinator, but the
  merge *is* the model — it cannot be deterministic-by-construction, and every entity type needs
  its own CRDT. Goals are state machines, not counters; a CRDT state machine is a research
  project.
- **Leader election per project.** One writer, simpler than CRDTs, but a frozen leader stalls the
  project and §10.7 already forbids that failure mode for decisions.
- **Per-service eventing (goals emit events, proposals emit events).** What each service would do
  in isolation. Three journals, three dedup rules, three replay semantics — the "competing budget
  system" anti-pattern from §10.6, applied to state.

## References

- Pi Roam `apps/p2/docs/rooms-v3-model.md` — "the server orders inputs and never runs the
  sketch's code"; independent verdicts from two model families recommending it over a leader view.
- Spec `docs/architecture/persistent-agent.md` §10.5, §10.7, §11.4, §12.4, §13, §13.3.2.
- #3229 (W0 spike), #3243 (W8), #3300 (attention), #3230 (AC-02).
