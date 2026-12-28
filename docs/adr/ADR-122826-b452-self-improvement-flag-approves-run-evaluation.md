---
id: ADR-122826-b452
title: "The Workspace self-improvement flag is the approval for run-scoped evaluation effects"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-28
accepted: 2026-12-28
history:
  - status: Proposed
    date: 2026-12-28
    reason: successor to ADR-121426-1c9d for issue #2886
  - status: Accepted
    date: 2026-12-28
    reason: owner decision on issue #2886 that turning the self-improvement feature flag on is the approval
substrate:
  - maistro-engine#ADR-081226-9944
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-081226-6b46
  - maistro-engine#ADR-083026-6c72
  - maistro-engine#ADR-090726-9a4e
implements: []
related:
  - maistro-engine#ADR-051
  - maistro-engine#ADR-113026-8c41
supersedes:
  - maistro-engine#ADR-121426-1c9d
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/workspaces/test_self_improvement.py
  - packages/maistro-core/tests/runs/test_self_improvement.py
  - packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py
  - packages/maistro-server/tests/api/test_self_improvement_api.py
ac-modules:
  AC-1: maistro.workspaces.self_improvement
  AC-2: maistro.runs.self_improvement
  AC-3: maistro.capabilities.governed_invocation
  AC-4: maistro_server.api.self_improvement
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# ADR-122826-b452: The Workspace self-improvement flag is the approval for run-scoped evaluation effects

## Context

A run-scoped capability effect acts on a whole Run and has no NodeRun or Attempt of its
own. Durable approvals are node-shaped, so until now every run-scoped effect whose policy
verdict was `REQUIRE_APPROVAL` was refused. [ADR-121426-1c9d](ADR-121426-1c9d-run-scoped-approval-decision.md)
recorded that interim behavior for
[#2886](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2886) while waiting for
a real approver principal.

The owner has now decided:

> if you have the self improvement feature on, the persistent agent needs to run
> evaluations on the graphs it creates in order to improve. Turning the feature flag on
> IS the approval

## Decision

1. **A per-Workspace self-improvement flag, off by default.** Only a Workspace owner can
   turn it on or off. Enabling records the enabling principal and the time. The grant is
   stored on the canonical `Workspace.metadata`, which no API lets a client write
   directly. Every use re-reads it, and a grant whose enabling principal is no longer an
   owner is treated as off. The Workspace stores revoke the grant in the same write that
   demotes or removes its enabler, so regaining ownership does not restore it.
2. **A core evaluator for finished Runs.** `maistro.runs.self_improvement.RunEvaluator`
   is the service the persistent Workspace Agent calls for a finished canonical Run of a
   graph it created. With the flag off it does nothing. With the flag on it sends the
   Run's graph, NodeRuns and outcomes through one governed run-scoped `ModelChatEgress`
   call on the evaluator Binding for that Run's Workspace and Project, and records a
   typed evaluation (score, rationale, optional improvement suggestion) as a canonical
   `EventEnvelope` on that Run. `RunEvalScore` does not fit because it requires a
   NodeRun, Attempt, Goal and Rubric. Evaluation creates no child Run and applies no
   graph change. Malformed judge output is an error and is recorded as a
   `run.self_improvement_malformed` event. A later request then uses the next of three
   distinct effect keys. A successful evaluation is never billed twice, and once all
   three attempts are malformed further requests are refused. Operators designate
   evaluators with `evaluator_binding` or by setting `evaluator: true` on
   `model_bindings` entries. The evaluator uses the single declared Binding for the
   Run's Workspace and Project and refuses when there are none or several.
3. **The flag is the standing approval for that evaluation effect.** When a run-scoped
   effect gets `REQUIRE_APPROVAL`, `GovernedInvocationExecutionService` asks a resolver
   installed at composition time. The resolver grants only when the effect is the next
   evaluation attempt on the evaluator Binding selected for that scope, for a finished
   Run in that Binding's Workspace and Project, and the durable flag is on. Policy is
   then asked again with `approved=True` and must allow the effect, and a
   `capability.invocation.standing_approval_satisfied` event names the flag and the
   principal who enabled it. No `DurableApproval` is minted.
4. **Everything else stays refused.** `DENY` verdicts, non-evaluation run-scoped
   effects, effects while the flag is off, and verdicts that require a distinct approver
   or any assurance level are refused. Callers cannot pass an approval to `invoke`.
   Node-bound approvals are unchanged.
5. **API.** `maistro-server` exposes the flag and Run evaluations under
   `/workspaces/{workspace_id}`: members read, owners set the flag, and contributors or
   owners trigger an evaluation.

## Acceptance criteria

- [x] **AC-1** The self-improvement flag is off by default, only an owner can change it,
  it durably records who enabled it and when, it reads as off once disabled or once
  its enabler is no longer an owner, and losing ownership revokes it for good.
- [x] **AC-2** The evaluator makes no model call while the flag is off; while on it scores
  a finished Run of that Workspace with one governed run-scoped call, records the typed
  result on the canonical event store, rejects malformed output with a bounded number
  of later attempts, and does not bill a successful evaluation twice.
- [x] **AC-3** Only the evaluation effect is approved by the flag, after policy
  re-evaluation and with an audit event; denials, other effects, a disabled flag,
  distinct-approver and assurance demands are refused, and node-bound approvals are
  unchanged.
- [x] **AC-4** The Workspace API enforces member reads, owner-only flag changes and
  contributor-or-owner evaluation triggers.

## Consequences

### Positive

- The persistent Workspace Agent can evaluate the graphs it creates without a per-Run
  approval prompt.
- The approval names a real owner and is revoked by turning the flag off.

### Negative / Trade-offs

- The grant is standing: it covers every evaluation in the Workspace until revoked, and
  a verdict's `approval_window_seconds` does not expire it.
- Each Workspace and Project that should be evaluated needs its own declared evaluator
  Binding.
- One Run can spend up to three judge calls when the judge keeps returning malformed
  output.
- The flag shares the Workspace record, so a concurrent rename that read the record
  before a flag change can overwrite that change.

### Neutral

- The persistent agent loop that calls the evaluator lands separately.
- The hive-conductor `eval_judge` is unchanged and is not covered by this approval.
