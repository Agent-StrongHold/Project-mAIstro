---
id: ADR-121426-1c9d
title: "Run-scoped (unattended) effects are not approvable yet — durable approvals stay node-shaped until a real approver principal exists"
repo: maistro-engine
kind: adr
status: Superseded
created: 2026-12-14
substrate:
  - maistro-engine#ADR-081226-a66b
  - maistro-engine#ADR-083026-6c72
  - maistro-engine#ADR-090726-9a4e
  - maistro-engine#ADR-113026-8c41
implements: []
related:
  - maistro-engine#ADR-051
  - maistro-engine#ADR-120826-2711
supersedes: []
superseded-by:
  - maistro-engine#ADR-122826-b452
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py
layer: Governance
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-14
    reason: Decision record for issue #2886 drafted against that issue's own recommendation and the supervisor's interim fail-closed call; ratification is the owner's, not the drafting lane's
  - status: Superseded
    date: 2026-12-28
    reason: owner decision on issue #2886 recorded in ADR-122826-b452
---

> **Superseded by ADR-122826-b452**, which makes the Workspace self-improvement flag
> the approval for run-scoped evaluation effects.

# ADR-121426-1c9d: Run-scoped (unattended) effects are not approvable yet — durable approvals stay node-shaped until a real approver principal exists

Decision record for [#2886](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2886)
(surfaced by the #56 evaluator-Invocation refactor, PR #2879, 2026-12-13). This record is
submitted for owner ratification; the fail-closed contract it records is already the enforced
behavior, so nothing is blocked on ratification and no expansion work is authorized by it.

## Context

`InvocationScope` (PR #2879) lets a model effect be **run-scoped**: an evaluator acting ON a
Run — `eval_judge` is the first caller — with no NodeRun/Attempt of its own. The approval
path is still node-shaped: `GovernedInvocationExecutionService.invoke` takes
`node_run_id`/`attempt_id` on `InvocationPolicyContext`, and a `REQUIRE_APPROVAL` verdict
mints a `DurableApproval` whose subject names the NodeRun/Attempt and whose `requester` is
the requesting NodeRun.

PR #2879 refuses a run-scoped effect under an approval-required binding with
`InvocationApprovalRequired`: the policy audit event records the decision and the requested
binding, but no `DurableApproval` is created and no Invocation is written. The question
[#2886](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2886) asks is whether
that is correct for the product, or whether unattended run-scoped effects should be
approvable (a second migration plus an approval-model change so a `DurableApproval` could
name a Run as its subject and a real requester).

Two facts make expansion premature today:

- **There is no one to approve.** A background evaluator is unattended. A durable approval
  with a fabricated requester is forbidden (the requester field would name a NodeRun that
  does not exist, or nobody at all), and one with no one to answer it is a dangling request
  that a later implementation would be tempted to auto-resolve. Honest refusal beats a
  request nobody will approve — the same principle as #1867 ("no Agent authority → no Run,
  honest status"), recorded in ADR-113026-8c41.
- **The natural approver does not exist yet.** #2882 (Workshop Agent delegable principal)
  is still open. When it lands, its delegation grant provides the one honest answer to "who
  approves an evaluator's model use": the granting principal. Until that principal and a
  decision surface exist (#2828, Needs-you), an expansion would have to invent an approver.

## Decision

**Keep fail-closed. Run-scoped (unattended) effects under an approval-required binding are
refused with `InvocationApprovalRequired`, and the durable approval record stays
node-shaped.** Concretely, on the reachable production path:

1. A governed capability invocation whose `REQUIRE_APPROVAL` verdict arrives without a
   NodeRun/Attempt identity is **refused, not parked**: no `DurableApproval` is minted (so
   no approval with a blank/fabricated `requester` can exist), no Invocation is written,
   and the policy decision event still records the verdict and the requested binding. The
   operator sees the refusal and either changes the binding's policy or dispatches the
   effect from canonical execution. This is enforced at the approval boundary in
   `GovernedInvocationExecutionService` (`packages/maistro-core/src/maistro/capabilities/governed_invocation.py`),
   which is the one seam through which an approval-gated effect can reach a durable record.
   Before this record, that shape already could not mint a row — `DurableApproval`'s
   identity validator refuses blank `node_run_id` — but the refusal surfaced as a raw
   pydantic `ValidationError` thrown across the governed contract, which none of its
   consumers (`tool_skill` execution, `agent_delegate_remote`) catch as an approval
   outcome. The boundary now raises the contract exception (`InvocationApprovalRequired`)
   with the operator remedy in the message; the model validator remains as the durable-row
   backstop.
2. A node-bound caller is unaffected: the durable approval is still keyed to the logical
   effect (run, NodeRun, binding, effect key, effect scope), its requester is the requesting
   NodeRun, and a later Attempt reuses the same durable decision without a second request.
3. No run-scoped approval expansion is built: no migration naming a Run as an approval
   subject, no approval-model change, no auto-resolution path for dangling requests.

**Re-opening condition.** This decision is revisited when **#2882 lands**: the delegation
grant gives a natural approver (the granting principal) and #2828's decision stream gives
the surface. If expansion is wanted then, it takes its own record with the migration and
the approver-identity story — this ADR neither authorizes nor precludes that successor.

## Alternatives considered

- **Expand now** (run-scoped `DurableApproval` subject + migration): rejected. With #2882
  open there is no honest requester to name, so the record would fabricate one or dangle;
  both defeat the durable-approval contract (ADR-083026-6c72's one-canonical-write
  settlement, ADR-090726-9a4e's bound approver identity).
- **Silent allow (treat approval-required as deny for run-scoped callers):** rejected — it
  would change the meaning of a binding's policy without a record; the refusal must be
  visible as an approval requirement, not disguised as a denial.

## Consequences

- Approval-required bindings are simply not usable for unattended evaluators until the
  re-opening condition is met; the operator changes the binding's policy or accepts no
  evaluation under that binding. Nothing else breaks: `eval_judge` on PR #2879 records its
  verdicts through the refusal path and stays honest.
- The guarded seam can never mint an approval whose requester is blank, closing the one
  reachable shape of the fabricated-requester hazard on this codebase.
- Cost: an unattended effect that *could* have been safe is refused rather than queued.
  That is deliberate — manufacturing an approver is worse than a visible refusal.

## Ratification

Drafted 2026-12-14 against #2886's own recommendation ("Until then fail-closed is the
honest default and blocks nothing"). The fail-closed call was made by the supervisor
pending this decision; acceptance is the owner's. Because the recorded contract is the
already-enforced behavior, ratification changes nothing operationally — only the successor
record (if any) after #2882 would.
