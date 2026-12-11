# EPIC M4-I (#106) Decomposition — Slice Plan

Epic: [#106](https://github.com/Agent-StrongHold/Project-mAIstro/issues/106) —
"Verification-aware executor and adaptive routing"
(milestone M4, priority P2, area executor, source: schema, parent initiative #450).

This plan decomposes the epic's contract and exit criteria into sequenced slices
the backlog can carry. Slices are ordered by dependency: S1's guardrails are a
prerequisite for everything above it; S2 and S3 are independently unblocked; S5
soft-depends on S2; S4 is independent; S6 reconciles all prior outcomes.

## State at decomposition base (evidence, not assumptions)

The codebase at `47fe63e702418cf271e00f80511f27ace619173c` already ships the
four verification primitives under `packages/maistro-core/src/maistro/graph/verification/`:

- **taxonomy.py** — `classify_result_state` classifies successful `NodeResult`s
  as `ACTIONABLE`/`TRANSITIONAL`/`TERMINAL`; failures return `None`; explicit
  `result_state` metadata override wins; human-pause gates `ACTIONABLE`.
- **expectations.py** — `PlanExpectationQueue` consumes post-state predictions
  in topological order; `supervise` compares actual output/result-state against
  `PostStateExpectation`; mismatch produces `ExpectationVerdict` with violations.
- **escalation.py** — `ModelLadder` (cheapest-first rungs), `QualityGate` (floor),
  `decide_escalation` (below-floor triggers next rung, exhausted stops ascent).
- **routing.py** — `classify_observation` (MIME/type-based text vs image), 
  `route_observation` (to text/model alias), `encode_observation` (chat-part shape).

No second execution authority has been introduced. Goal -> Graph -> Run -> NodeRun ->
Attempt remains the only lifecycle. The exit evidence from the epic body must each
hold: mismatches halt/replan, result states are properly classified, escalation/routing
baselines are recorded, permissions/budgets are preserved, and removing verification
causes focused behavioral tests to fail.

## Slices (dependency order)

### Slice 1 — `expectation-supervision-and-halt` (P0)

Wire the plan-queue supervision into the executor so that every node with a
declared `expect_post_state` policy is supervised on completion, and a mismatch
halts the Run and triggers replanning instead of routing the contradicted state
onward.

Scope:

- integrate `PlanExpectationQueue` from the graph snapshot into the executor's
  node-completion flow; expectations are declared per-node via
  `policies["expect_post_state"]` and are part of the immutable GraphSnapshot
  admitted with the Run;
- on each node finish, call `queue.supervise(node_id, output=..., result_state=...)`
  which returns an `ExpectationVerdict`; if `matched` is False, halt the Run
  transition to a `MISMATCH_HALT` state and populate the replanning trigger;
- the halt reason and `ExpectationVerdict` violations are durable evidence: they
  carry the node_id, each violation's kind/path/expected/actual, and the plan
  queue position so a downstream replanner can re-derive the contradicted claim;
- existing nodes without a declared expectation consume nothing and execute
  exactly as before (no supervision, no halt);
- the executor never raises on mismatch — it returns a `HyperagentOutput` with
  `success=False` and the `ExpectationViolation` evidence, matching the pattern
  where all errors are captured in the output, never raised.

Acceptance criteria:

- a node with a declared `expect_post_state` that mismatches its output/result-state
  causes the Run to halt with `success=False` and an `ExpectationViolation` in
  the output evidence — proven by a focused behavioral test;
- a node without a declared expectation suffers no supervision and proceeds
  normally — proven by a regression test on an existing DAG;
- the halt reason and violation details are reproducible and carry node_id,
  violation kind, and expected/actual values — proven by inspecting the
  `HyperagentOutput` evidence;
- removing the supervision code (or forcing an always-match contract) causes the
  focused behavioral tests to fail, confirming the contract is essential.

Depends on: nothing (all substrate seams are landed in the current head).

### Slice 2 — `result-state-taxonomy` (P0)

Ensure every successful `NodeResult` is classified exactly one of
`ACTIONABLE`/`TRANSITIONAL`/`TERMINAL` via `classify_result_state`, with proper
metadata override behavior and failure-returning None.

Scope:

- verify that `classify_result_state` returns `None` for failed results
  (success=False or status="failed") — no post-state exists to classify;
- verify that an explicit `result_state` metadata override on the NodeResult
  wins; an unknown value raises `ValueError` so a typo in node code is a bug
  to surface, not a silent degradation;
- verify the contract order for classifying from metadata (no override):
  human-gated pause (`paused_reason` in `HUMAN_PAUSE_REASONS`) → `ACTIONABLE`;
  `goal_satisfied` truthy → `TERMINAL`; `requires_actor_action` truthy →
  `ACTIONABLE`; everything else → `TRANSITIONAL`;
- failures (success=False) always return `None` regardless of metadata — proven
  by a unit test that a failed NodeResult never gets a state classification;
- the three states are mutually exclusive and exhaustive for successful results:
  every successful NodeResult maps to exactly one state — proven by a property-based
  test over random metadata configs.

Acceptance criteria:

- failed results never carry a `ResultState`; `classify_result_state` returns
  `None` — proven by unit test;
- an explicit override that is not one of the three enum values raises `ValueError`;
- the contract-order classification from metadata produces exactly one state for
  every combination of (pause, goal_satisfied, requires_actor_action);
- the three states are never conflated: a result that is both pause+goal_satisfied
  resolves to ACTIONABLE per the contract order — proven by test.

Depends on: nothing (all substrate seams are landed in the current head).

### Slice 3 — `quality-escalation-ladder` (P1)

Wire the model escalation ladder per-node so that a completed visit whose
self-reported quality misses the floor triggers escalation to the next rung,
and ladder exhaustion gracefully stops advancement within the visit budget.

Scope:

- integrate `ModelLadder` + `QualityGate` per-node via
  `policies["escalation_ladder"]`; the ladder is declared on the Graph node and
  rides the immutable GraphSnapshot, so every restart supervises the same ladder;
- on each supervised visit completion, call `decide_escalation(ladder, current_model,
  quality, gate)`; below-floor quality with a stronger rung available escalates
  to the next model alias; exhausted ladder (no stronger rung) stops advancement
  and the Run proceeds with the current model's output as-is;
- the executor creates a fresh `NodeRun` for the re-visit with
  `metadata["escalated_model"]` set to the next rung — the physical Attempt that
  already ran is never rewritten; escalation is a new visit under a new NodeRun,
  sharing the visit budget like a retry;
- nodes without a declared escalation ladder operate in ambient mode: the cheapest
  model from the node's config is used, and no quality gate blocks advancement;
- quality is self-reported by the node via `metadata["quality"]` in [0.0, 1.0];
  `summarize_quality` is the shipped deterministic heuristic for `llm.summarize`
  nodes, but any node may self-report quality.

Acceptance criteria:

- below-floor quality with a stronger rung available escalates to the next model;
  proven by a behavioral test that records the `escalated_model` change;
- exhausted ladder (best model already at floor) does NOT escalate; the Run
  proceeds with the current model's output — proven by a test that the run
  completes without error;
- nodes without a declared ladder use the ambient model with no quality gate;
  proven by a regression test on an existing graph;
- quality below 0.0 or above 1.0 is rejected at declaration — proven by a pydantic
  validation error.

Depends on: S1 (expectation-supervision-and-halt) — guardrails before persistence.

### Slice 4 — `observation-routing` (P1)

Ensure every tool result/observation is structurally classified as text or image
and routed to the appropriate model alias with deterministic encoding that
preserves content references.

Scope:

- use `classify_observation` to deterministically classify every payload as
  `ObservationModality.TEXT` or `ObservationModality.IMAGE`: IMAGE when the
  payload is a mapping with `type: "image_url"`/`"input_image"`, a MIME-typed
  key with `image/*`, an `inline_data` part, a `data:` URI starting
  `data:image/`, or a content-parts list containing an image-bearing item;
  everything else is TEXT — including payloads that say nothing about what they
  are, because TEXT is the only safe assumption;
- use `route_observation(payload, text_model=..., image_model=...)` to produce an
  `ObservationRoute` with the modality and the chosen model alias;
- use `encode_observation(payload, route)` to produce the chat-content part shape
  the model accepts: text observations become `{"type": "text", "text": ...}`;
  image observations become `{"type": "image_url", "image_url": {"url": ...}}` with
  the payload's own reference (data URI or URL) carried verbatim;
- encoding never invents content: a payload with neither text nor an image reference
  encodes as an empty-text part, which the caller can see rather than silently
  dropping the observation;
- the three functions work deterministically: same payload → same modality → same
  route → same encoding — proven by a property-based test suite.

Acceptance criteria:

- image payloads (MIME image, data: URI, inline_data, content-parts with image) are
  classified IMAGE and routed to the image model alias — proven by unit tests;
- text-only payloads (no MIME, no data: image, no image parts) are classified TEXT
  and routed to the text model alias — proven by unit tests;
- encoding preserves the original reference (data URI or URL) for image parts —
  proven by inspecting the encoded output;
- a payload with no image hint at all is TEXT, never silently dropped or assumed
  image — proven by a test that the encoded output has `"type": "text"`.

Depends on: nothing (all substrate seams are landed in the current head).

### Slice 5 — `delegation-taxonomy-integration` (P2)

Ensure ACTIONABLE results (human pauses, actor-requested delegation) halt the
run for actor response, while TRANSITIONAL/TERMINAL results allow graph
progression; all within existing permission and budget contracts.

Scope:

- wire the result taxonomy (Slice 2) into the run lifecycle: when a node's
  classified result state is `ACTIONABLE`, the Run transitions to a `DELEGATED`
  state and halts progress until the actor responds; `TRANSITIONAL` allows the
  graph to continue to subsequent nodes; `TERMINAL` marks the goal satisfied and
  completes the Run;
- ACTIONABLE results carry `requires_actor_action` metadata truthy or a human-
  pause with reason in `HUMAN_PAUSE_REASONS`; the run halts and an actor-
  delegation event is emitted per ADR-037 `agent.lifecycle` / `task.lifecycle`;
- the delegation remains within existing permissions/budgets: the actor is
  constrained to the node's declared authority, the Invocation is canonical
  (producing Run/Attempt/evidence lineage preserved), and no new authority is
  created — the delegation is a handoff, not a promotion;
- TRANSITIONAL and TERMINAL results allow normal graph progression; a run that
  always returns TERMINAL completes; a run that always returns ACTIONABLE stalls
  until actor response — proven by behavioral tests;
- removing the delegation integration (or forcing always-success/always-TERMINAL)
  causes the focused behavioral tests to fail, confirming the contract is essential.

Acceptance criteria:

- an ACTIONABLE result halts the Run and emits a delegation event; proven by
  behavioral test that the run stays in DELEGATED state until actor response;
- a TRANSITIONAL result allows the graph to proceed to subsequent nodes; proven
  by a test that subsequent nodes execute after an ACTIONABLE-preceding node;
- a TERMINAL result completes the Run with success=True; proven by a regression
  test on a goal-satisfied graph;
- every delegation stays within the node's declared authority and preserves the
  producing Run/Attempt/evidence lineage — proven by a negative test that an
  over-authority delegation is refused.

Depends on: S2 (result-state-taxonomy) — the taxonomy must be wired before
delegation decisions can be made; soft depends on S3 (quality-escalation-ladder)
for quality-coordinated delegation.

## Dependency graph

```
S1 expectation-supervision-and-halt ──→ S2 result-state-taxonomy ──────────┐
                                   └──→ S3 quality-escalation-ladder ─┬─→ S5 delegation-taxonomy-integration
                                                                │             └─→ (quality-coordinated delegation)
                                   └──→ S4 observation-routing ────────────┘
```

S1 is the hard prerequisite for S5 (guardrails before delegation decisions).
S2 and S4 are independent of each other and of S1/S3. S3 soft-depends on S1.
S5 depends on S2 (taxonomy must exist before delegation can be taxonomized) and
soft-depends on S3 (quality coordination enhances but does not require escalation).
S6 (epic closeout) reconciles all five slices' outcomes into the epic record.