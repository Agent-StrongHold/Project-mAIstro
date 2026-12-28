---
id: ADR-120826-b7f4
title: "One asynchronous interaction contract over canonical durable pauses; the pause tables stay the single classification authority"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-08
accepted: 2026-12-21
substrate:
  - maistro-engine#ADR-082926-d0dc
  - maistro-engine#ADR-081226-bb3a
implements: []
related:
  - maistro-engine#ADR-100526-9c55
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/graph/durable_runs/test_interaction_contract.py
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-08
    reason: >-
      records the contract #2705 (M3-A1) implements, including the reconciliation
      the implementation required in the pause-classification tables; proposed for
      owner ratification, not self-accepted.
  - status: Accepted
    date: 2026-12-21
    reason: "Accepted by the project owner on 2026-12-21: the Persistent Agent specification (docs/architecture/persistent-agent.md, PR #3196) applies this work against this ADR; the owner ratified every ADR that specification binds to."
---

# ADR-120826-b7f4: The canonical asynchronous interaction contract

Implements #2705 (M3-A1) under epic #2703. Depends on the durable HITL pause
contract (#48, #244, #737, #2405, #60) and the governed capability-approval
pause (#1192, #1898). Product-facing obligations it serves: a person inside a
Workspace, a person with no account at all, and a non-human callback seam are
the *same* interaction shape to the runtime.

## Context

Graph execution already owns the durable fact this needs: a NodeRun parks
`PAUSED` on a human pause checkpointed in
`Run.graph_state.metadata["pauses"][node_id]`, with an absolute persisted
deadline, and it resumes only through the canonical store verbs. Every
asynchronous question a run asks is already one of those pauses.

What was missing was a *typed* description of one: who is being asked, what
answer shape settles it, what assurance the answer must carry, and which waiting
NodeRun it settles. Without that, each product surface (the HITL door, external
delivery, identity federation) would re-derive the same facts from raw pause
metadata, and each re-derivation is a place to disagree.

Two defects surfaced while wiring the contract to real executions, and both are
decisions worth recording rather than fixing quietly.

1. **The extension seam was unread.** The contract's callback seam says a node
   kind classifies a new pause reason in `nodes.base`'s tables and then binds it.
   The tables were mutable, but the sets derived from them
   (`HUMAN_PAUSE_REASONS`, `TIMER_RESUMABLE_PAUSE_REASONS`) were `frozenset`
   snapshots taken at import, and the readers from-imported those names. A reason
   registered by any later import was therefore invisible to the executor: the
   pause it described was stamped `kind: "wait"`, the Run parked `WAITING`, and no
   settlement path could answer it. Registration succeeded and did nothing, which
   is the way a second copy of an answer fails.
2. **A node could relabel its own pause.** `BaseNode.run` built pause metadata as
   `{"paused_reason": exc.reason, **exc.metadata}`, so a node that carried its own
   `paused_reason` — including one re-emitting the `resumed_pause` dict it was
   handed — overrode the runtime's classification, and with it the choice between
   `PAUSED` and `WAITING`, the waker, and which settlement verb applies. The
   capability adapter already refused those keys for exactly this reason; the
   refusal was working around the wrapper instead of the wrapper being correct.

## Decision

**One contract, projected from canonical state.** `InteractionRequest`
(`maistro.graph.durable_runs.interaction`) is a frozen Pydantic value carrying
kind, payload, recipient, assurance floor, resolution schema, deadline, and a
read-only continuation reference (`run_id`, `node_id`). It has no status field, no
store, and no deadline of its own. An interaction exists exactly while its
NodeRun is durably paused; settlement, timeout, and cancellation remain
`DurableRunStore.submit_hitl_answer` / `timeout_hitl` / `cancel_hitl` and the
fence settlement verbs. `settle_interaction` is the contract's entire write path:
validate, then one call.

**The pause tables stay the single classification authority, and the derived sets
are views over them, not copies.** `nodes.base.register_pause_reason` is the only
supported way for an extension to classify a reason; it refuses blanks, refuses
reclassifying an existing reason (that is a migration over persisted records), and
refuses a human-owned poll. `HUMAN_PAUSE_REASONS` and
`TIMER_RESUMABLE_PAUSE_REASONS` read the tables at membership-test time, so the
executor's `PAUSED`/`WAITING` decision, the schedule consumer's yield
disposition, and `register_callback_reason`'s gate cannot disagree about what a
human pause is — including for a reason registered after import.

**The runtime owns the pause classification.** `BaseNode.run` stamps
`paused_reason` *after* spreading the node's metadata. A node chooses its pause
metadata; it does not choose which of the runtime's pause classes it belongs to.

**Derivation refuses what the runtime would not answer.**
`interaction_request_from_pause` reads only a live `kind: "hitl"` pause and
derives kind, payload, and deadline from that entry alone. An unclassified reason,
a machine-wait pause, and a consumed pause all raise
:class:`InteractionStateError`/`InteractionSchemaError`. `register_callback_reason`
binds derivation only — it grants no lifecycle authority — refuses canonical
shadowing, refuses human kinds, refuses a reason the runtime does not treat as a
human pause, and refuses to re-point a kind that already has a bound reason.

**Resolution is typed and its declaration is immutable.** Each kind carries the
answer shape its canonical node actually reads back
(`CANONICAL_RESOLUTIONS`). A declared payload is frozen in depth with the model,
so the schema validated against a payload is the payload the pause carries.

**Where a pause has a stricter canonical settlement, the contract refuses
rather than routing around it.** Two pauses are refused
:class:`InteractionSettlementRoutingError`:

- the design-loop fence decision, which settles through
  `accept_fence`/`park_fence`/`redirect_fence` — the plain answer path only
  records it for audit and leaves the pause live;
- a governed capability approval, recognized exactly as the shipped door
  recognizes it (an `awaiting_human_approval` pause stamped with a
  server-authored `approval_request_id`). Its canonical order is
  `ApprovalStore.resolve` *then* `submit_hitl_answer`; the approval store is
  composed by the product, not by durable Graph state, so a contract that
  settled such a pause would be a second approval authority and would queue a
  Run whose governed effect has no decision recorded (#55, #1192).

**Audiences, not identities.** `InteractionRecipient` discriminates
`internal_human`, `external_human`, `agent_callback`, `system_callback`, and
assurance floors are closed and monotonic with no anonymous floor and no
default for a non-member. This ADR types the slot only: federation (A2),
enforcement (A3), invitations (A4), and delivery (A7) consume these fields and
get no second contract.

## Interface

```python
interaction_request_from_pause(
    record: DurableRunRecord, node_id: str, *,
    recipient: InteractionRecipient,
    assurance: InteractionAssurance | None = None,
) -> InteractionRequest

await settle_interaction(
    store: DurableRunStore, request: InteractionRequest,
    resolution: Mapping[str, Any], *,
    authorization: HitlAuthorization, at: datetime | None = None,
    workspace_id: str | None = None,
) -> DurableRunRecord

pause_reason_for_kind(kind: InteractionKind) -> str
pause_metadata(request: InteractionRequest) -> dict[str, Any]
declare_interaction(**fields: Any) -> InteractionRequest
register_callback_reason(reason: str, *, kind: InteractionKind,
                         resolution: InteractionResolutionSchema) -> None
maistro.graph.nodes.base.register_pause_reason(
    reason: str, *, owner: Literal["human", "system"],
    resume_condition: Literal["answer", "elapsed"],
) -> None
```

Refusal semantics: `InteractionSchemaError` (bad declaration),
`InteractionResolutionError` (payload does not satisfy the schema),
`InteractionStateError` (no live waiting interaction),
`InteractionSettlementRoutingError` (canonical verb owns this pause). All four
derive from `InteractionContractError`, a `ValueError`, so existing callers that
catch the store's refusals keep working.

## Acceptance criteria

- **Behavioral** — the contract is a projection, not a lifecycle: settling
  through it produces a byte-identical record to settling through the store
  (both durable backends); the only `store.<verb>` the module touches is
  `submit_hitl_answer`; the shipped export surface equals `__all__`; existing
  human node kinds round-trip through the real executor; the callback seam
  round-trips through the real executor; an unclassified or system-owned
  pause is not an interaction; a node cannot relabel its pause; a governed
  approval and a fence decision refuse the plain answer path and leave the
  pause live.
- **Boundary** — recipient/assurance/resolution/payload construction refusals,
  including the runtime-owned payload keys and naive deadlines, and the
  in-depth freeze of a declared payload.

## Consequences

- Extensions get one documented path (classify, then bind) and one honest
  failure mode when they skip it: derivation refuses instead of describing a
  pause nothing can answer.
- Anything that imported `HUMAN_PAUSE_REASONS` for membership now sees the live
  table. Code that needed a *snapshot* of the canonical nine must take one
  explicitly; nothing in the tree did.
- `settle_interaction` is deliberately unable to settle every human pause. That
  is the point: the contract's coverage is "pauses the plain answer path owns",
  and it says so with a typed error rather than half-settling.
- No product caller is switched over by this decision. A1 ships the contract and
  its evidence at the library boundary; A2/A3/A4/A7 adopt it, and the HITL door
  keeps its existing (stricter) settlement order until that adoption happens.

## Contract evidence boundary

`status: Proposed`: owner ratification is pending. The listed test module carries
`pytest.mark.contract("behavioral")`, and its cases are the executed evidence for
the criteria above — including the two defects in *Context*, each of which was
reproduced against the pre-amendment tree (`WAITING` where `PAUSED` was claimed,
`awaiting_human_approval` where the node declared `awaiting_human_answer`) and
fails there now.
