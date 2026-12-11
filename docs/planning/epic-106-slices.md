# EPIC M4-I (#106): verification-aware execution slices

This is a **decomposition and handoff**, not an implementation, epic closeout,
or claim that existing tests prove production readiness. Parent: #450; milestone
tracker: #8. The matching JSON lists the same seven slices in dependency order.

## Frozen evidence and ownership

Revalidated 2026-12-11 from assigned starting head
`1203259a66278bd257ac938187fd6fd05407e63e`, using `dispatch-context.json`
captured at `2026-12-11T15:02:55.533836+00:00` for job
`4b12ce8d20c5469eb9db05d0c1bce2f6`. Its #106 body supplies the scope and five
exit-evidence requirements. Its native `issues/106/sub_issues` response is empty:
there are **no captured child issues to implement or declare closed**. The slices
below are proposals for supervisor seeding, not invented existing issue IDs.
Historical comments claiming completion are not current acceptance evidence.
Related #55/#57 and parent #450 were reviewed from that same snapshot; linked
unrelated PRs are not implementation dependencies. #56 is referenced by the epic,
but its body is not supplied; do not infer its completion from that reference.
The existing seven-slice decomposition is retained. Source seams and adjacent
tests were inspected again, rather than relying on prior verification claims;
99 focused tests passed. This establishes the current seams, not completion of
the future slices' acceptance criteria. No driver `check-*.log` files were supplied.

Architectural constraints (accepted decisions override historical/proposed text):

- [Graph/Node model](../adr/ADR-081226-69ee-graph-node-execution-model.md):
  `Goal -> Graph -> Run -> NodeRun -> Attempt` is the only execution spine;
  immutable Run snapshots own admitted policy/scope. No replacement GraphRun,
  Goal store, scheduler, result-status authority, or delegation mechanism.
- [ExecutionRuntime](../adr/ADR-081426-1f7c-execution-runtime-contract.md) owns
  physical Attempt mechanics, not traversal, retries, authorization or routing.
- [Capability/Provider/Binding/Invocation](../adr/ADR-081226-6b46-capability-provider-binding-invocation.md)
  owns physical effects, permission ceilings and usage lineage. #55/#56 own the
  shared effect cutover; #57 owns expected-effect **security** policy. This epic
  consumes those contracts for execution quality, without new admission paths.
- [ADR-037](../adr/ADR-037-observability-taxonomy.md) defines observability, not
  the actionable/transitional/terminal lifecycle mapping or a new event bus.
  [ADR-062](../adr/ADR-062-graph-execution-protocol.md) is historical executor
  context; its GraphRun design cannot override the newer canonical decisions.
- [ADR-101726-e4bb](../adr/ADR-101726-e4bb-verification-aware-execution-contracts.md)
  already describes verification contracts but is **Proposed**, not Accepted.
  S1 reviews and records the outstanding owner decisions; current code, heuristic
  weights, model aliases and test thresholds are not automatic ratification.
  Optional RSI/Turing must not become prerequisites.

## Existing seams to extend, not rebuild

All source paths below are under `packages/maistro-core/src/maistro/`:

| Seam | Existing behavior observed in source | Slice owner |
| --- | --- | --- |
| `graph/verification/{expectations,taxonomy,escalation,routing,quality}.py` | Prediction queue, successful-result classification, bounded ladder decisions, modality encoding, structural summary score | S1–S5 |
| `graph/durable_runs/authoritative_fold.py` (`fold_authoritative_frontier`) | Escalates quality shortfalls before checking accepted/paused visits; mismatch calls `_mark_failed` with `PlanPostStateMismatch` | S2/S4 |
| `graph/durable_runs/executor.py` (`_supervision_context`) | Supplies per-visit supervision context to the durable path | S2/S4 |
| `graph/nodes/llm_summarize.py` | Already reports quality and routes observations through governed completion with rung/input-scoped effect keys | S4/S5 |
| `graph/nodes/agent_delegate_remote.py` | Existing delegation, pause/resume, taxonomy reporting and canonical Invocation/child-Run integration | S3/S6 |
| `runs/model.py`, `runs/reconciliation.py` | Existing Run/Attempt statuses and human/system parking reconciliation | S2/S3/S6 |

A completed physical Attempt is not necessarily an accepted logical effect or a
satisfied Goal. A taxonomy label is not itself a lifecycle transition. In
particular, do not add `MISMATCH_HALT` or `DELEGATED` statuses, auto-complete a Run
because one result is TERMINAL, or auto-pause it because metadata says ACTIONABLE.
Current mismatch behavior is `RunStatus.FAILED` with preserved completed physical
evidence; any changed behavior requires S1's explicit canonical mapping.

## Slice plan

Each implementation slice first reproduces its gap against reachable production
behavior, preserves passing behavior, then makes only evidence-supported changes.
The named adjacent tests are starting points, not proof of unexecuted criteria.
Future test additions require an `inventory-delta:` note under
`docs/testing/inventory-notes/`; this documentation-only lane adds no tests.

### S1 — `verification-contract-and-policy` (P1)

**Depends on:** none. **Scope:** resolve the epic's decision gate using the
existing proposed ADR rather than inventing a competing contract. Record the
predicted/observed representation, evidence/version identity, halt versus replan
rules, lifecycle mapping (including unavailable/ambiguous results), trusted
quality inputs, model/modality precedence, retry eligibility, cost/visit limits,
and stop/exhaustion behavior. Explicitly distinguish node self-reporting from a
host-owned verdict and expected-effect security policy owned by #57.

**Acceptance:**

- Owner-reviewed decision names each unresolved choice and maps it to existing
  Run/NodeRun/Attempt, Invocation, pause/resume and event contracts. Record
  approval through normal ADR governance; do not relabel Proposed as Accepted
  merely because code exists.
- Decision specifies no-expectation/no-ladder compatibility, invalid/missing
  quality handling, non-retryable behavior, exhausted-budget outcomes and when
  an unsatisfied prediction still stops advancement.
- A contract-to-production/test matrix identifies which behavior already exists,
  each measured gap, and its S2–S7 owner. No guessed numerical thresholds,
  provider availability, new security authority or automatic replan loop.

### S2 — `expectation-supervision-and-halt` (P1)

**Depends on:** S1. **Scope:** validate and, where evidence demands it, repair
snapshot-derived prediction supervision in the authoritative fold. Preserve
completed Attempt evidence; use the declared failure/replan policy rather than
introducing lifecycle states. Cover mixed frontiers, prior-fold queue progress,
restart and paused state-only checks; compare outputs only when available.

**Acceptance:**

- A planted output/state mismatch through the selected durable execution path
  prevents contradicted downstream work and persists its reason with prediction,
  observed value, node and producing Run/NodeRun/Attempt/evidence identity.
  Reloading the selected store reproduces the explanation and stop decision.
- Matching and undeclared-expectation graphs continue normally; mixed failures
  do not waive supervision of completed siblings. A paused result defers output
  assertions until resumed completion, per S1.
- Replacing supervision with an always-match result makes the planted-mismatch
  behavioral test fail. Preserve the mutation command/result as exit evidence.

**Adjacent tests:** `tests/graph/verification/test_expectations.py` and
`tests/graph/durable_runs/test_verification_supervision.py` under maistro-core.

### S3 — `result-state-taxonomy` (P1)

**Depends on:** S1. **Scope:** reconcile existing `classify_result_state` and
node metadata with canonical result, Invocation and lifecycle semantics.
Successful silent results currently default to TRANSITIONAL; failed NodeResults
classify as `None`. Review explicit overrides, human versus system pauses,
terminal claims, unavailable/uncertain outcomes and conflicting metadata against
S1, without promoting those labels into independent execution authority.

**Acceptance:**

- A table-driven matrix proves the approved precedence and invalid-input behavior
  for failure, explicit override, pause, goal-satisfied and actor-action inputs.
  Cover unavailable/ambiguous effect outcomes at the production adapter boundary,
  not merely successful synthetic NodeResults.
- Transitional/unavailable/terminal reports cannot masquerade as a completed
  physical effect, bypass canonical reconciliation, or trigger unlimited retries.
  Terminal node metadata cannot skip required successor work or close the Goal.
- End-to-end tests assert both taxonomy evidence and actual persisted lifecycle
  disposition; forcing always-success classification breaks negative cases.

**Adjacent tests:** `tests/graph/verification/test_taxonomy.py`, the durable
supervision tests, and `tests/graph/nodes/test_agent_delegate_remote_verification.py`.

### S4 — `quality-escalation-ladder` (P2)

**Depends on:** S1, S2, S3. **Scope:** prove the already-wired quality ladder
through real `llm.summarize` and governed completion. Preserve fresh
NodeRun/Attempt visits, stable per-effect/rung keys, replay eligibility and
Invocation-owned admission/usage; no router-local quota checker or retry loop.
The current structural `summarize_quality` score is a heuristic, not task truth.

**Acceptance:**

- Approved cheap-first policy demonstrably selects the initial rung; a quality
  miss with eligible budget dispatches the next authorized rung. Persist each
  actual call's Binding/Provider/Invocation, producing Attempt and usage evidence.
- Exhausted ladder, visit budget, quota, non-retryable effects, unavailable
  provider and malformed/missing/nonfinite quality each obey S1's bounded stop
  policy; no unauthorized fallback or repeated ambiguous physical effect occurs.
- Only the accepted visit is checked against its predicted final output; a
  quality shortfall cannot waive an independent post-state mismatch. No ladder
  leaves existing configured-model behavior unchanged. Restart/replay does not
  re-bill or duplicate an already claimed effect.

**Adjacent tests:** `tests/graph/verification/test_escalation.py`,
`tests/graph/verification/test_quality.py`, durable supervision tests and
`tests/graph/nodes/test_llm_summarize_verification.py`.

### S5 — `observation-routing` (P2)

**Depends on:** S1, S3, S4 (shared model-selection precedence).
**Scope:** validate existing text/image classification, routing and encoding at
`llm.summarize` egress, not just helper return values. Preserve content references,
ordering and admitted model capability/Binding ceilings.

**Acceptance:**

- Text, MIME/image mappings, data URIs, inline data, mixed content-parts and
  unknown/empty payloads follow S1's explicit rules. Inspect the actual governed
  completion request to prove encoding and the selected alias, including nested
  image references and text-model overrides.
- Missing or unauthorized vision routes refuse without physical dispatch;
  images are neither silently dropped nor sent to a text-only model. Ladder
  versus modality precedence respects both model capability and authorization.
- Deterministic repeat/replay produces equivalent content and selection evidence;
  forcing text-only routing makes image-path negative tests fail. No image
  reference is invented, and protected content is not exposed in diagnostics.

**Adjacent tests:** `tests/graph/verification/test_routing.py` and
`tests/graph/nodes/test_llm_summarize_verification.py`.

### S6 — `delegation-taxonomy-integration` (P2)

**Depends on:** S1, S2, S3. **Scope:** consume the existing
`agent.delegate_remote` handoff and shared human/system pause table. Reconcile
actor-requested outcomes with S1 rather than treating every ACTIONABLE label as
a new delegation, or a remote transport receipt as completion of a child Run.
Security, tenancy, child-Run creation and external Invocation stay with their
current owners. Do not rebuild A2A or bypass their admission contracts.

**Acceptance:**

- Approved actor-requested delegation uses the canonical Invocation/child-Run
  path and preserves principal, Workspace/Project, parent Run/NodeRun/Attempt,
  remote receipt and evidence lineage. Rejected, timed-out, failed and uncertain
  outcomes retain their distinct approved dispositions.
- Actual pause/answer/restart behavior follows existing reconciler semantics;
  taxonomy evidence alone neither completes pending remote work nor strands
  answered work. Repeated settlement does not double-dispatch or consume twice.
- Over-authority, cross-Workspace, denied Binding and exhausted-budget attempts
  refuse before dispatch. Removing verification or forcing success breaks the
  corresponding behavioral tests. Domain evidence uses the existing event
  authority and ADR-037 conventions, not a parallel delegation event bus.

**Adjacent tests:** `tests/graph/nodes/test_agent_delegate_remote_verification.py`
and existing delegation/reconciliation suites selected after reproducing a gap.

### S7 — `adaptive-routing-exit-evidence` (P2)

**Depends on:** S2, S3, S4, S5, S6. **Scope:** reproduce and qualify the existing
benchmark rather than counting it as completed proof. Use
`scripts/bench_m4i_adaptive_vs_fixed.py` and
`docs/benchmarks/m4i-adaptive-vs-fixed-baseline.json` (present in the tree) as
starting evidence. The recorded table the
`tests/graph/verification/test_adaptive_vs_fixed_baseline.py` docstring names at
`docs/benchmarks/m4i-adaptive-vs-fixed-baseline.md` does **not** exist — git
history contains no such file — so S7 must either publish that human-readable
table or fix the stale docstring reference before claiming exit evidence.

**Acceptance:**

- Adaptive escalation and text/image routing are compared with fixed routing on
  identical versioned workloads and task-success criteria independent of the
  heuristic being optimized. Record per-arm task success, total cost, latency
  and failure cases, including every billed escalation visit and refusal.
- Evidence names revision, workload/seed, declared models/thresholds, provider or
  stub, measurement method and invocation lineage. Existing stub-derived costs
  and modeled latency are labeled offline/modelled, not live-provider telemetry;
  no unmeasured universal performance claim is made.
- Include planted mismatch, unavailable/transitional/terminal outcomes, bounded
  escalation, denied delegation and image failures. Persist mutation evidence:
  disabling verification or forcing always-success makes focused tests fail.
- Publish a five-row epic exit-evidence matrix with executed commands/artifacts
  or explicit UNVERIFIED entries and owners. Any outstanding upstream #55/#56/
  #57 dependency remains visible; benchmark helper success cannot close it.

## Dependency and exit-evidence summary

Dependency order: S1 -> {S2, S3}; {S2, S3} -> S4 -> S5;
{S2, S3} -> S6; {S2, S3, S4, S5, S6} -> S7. S1 is also a direct
prerequisite of S4–S6. S2/S3 may proceed in parallel after the contract decision;
S6 need not wait for routing work. There is no unnamed or optional closeout slice.

| Epic exit evidence | Accountable slices |
| --- | --- |
| Durable planted mismatch stops/replans under declared policy | S1, S2; S7 evidence |
| No result/effect conflation or unbounded retry/escalation | S1, S3, S4, S6 |
| Adaptive vs fixed success/cost/latency/failures, same workload | S4, S5, S7 |
| Permission/budget/Invocation and Run/Attempt/evidence lineage | S4, S5, S6; upstream #55/#56/#57 |
| Removing verification or forcing success fails behavioral tests | S2, S3, S5, S6, S7 |

Seeding these slices does not grant their implementation readiness, satisfy the
owner decision gate, or authorize epic/issue closure. This lane changes no product
code, tests, ledgers, grants, ADR statuses or backlog ownership.
