---
inventory-delta:
  packages/maistro-core/tests: +4
---
# auto-2886-2886-should-run-scoped-unattended-effects-be-51af

Issue #2886 (ADR-121426-1c9d: run-scoped/unattended effects are not approvable;
durable approvals stay node-shaped). The whole delta is additive: the new
`packages/maistro-core/tests/capabilities/test_unattended_effect_approval_refusal.py`
suite, four tests, nothing removed elsewhere.

The suite pins the decision's enforceable contract on the governed approval
boundary (`GovernedInvocationExecutionService._enforce_approval`): a
`REQUIRE_APPROVAL` verdict for an effect that carries no NodeRun/Attempt
identity — the shape a run-scoped, unattended caller (a post-run evaluator
acting on a Run) produces — is refused with the contract exception
`InvocationApprovalRequired` after the policy decision event has recorded the
verdict and the requested binding, and before any durable record is written:
no `DurableApproval` is minted (requester can never be blank), no Invocation
row is written, the provider is never reached. Two refusal tests cover the
blank and the whitespace-only degenerate identities; the audit test asserts
the durable policy event (`decision=require_approval`, binding id, rule) and
the empty effect ledger through the store's public cross-node read; the
control test proves the guard is identity-triggered, not a blanket ban — a
node-bound caller still parks exactly one durable approval whose subject
names its NodeRun/Attempt and whose requester is its own NodeRun.

Before this change the same shape already could not mint a row
(`DurableApproval`'s identity validator refuses a blank `node_run_id`), but
the refusal surfaced as a raw pydantic `ValidationError` thrown across the
governed contract — an exception none of its consumers catch as an approval
outcome. The refusal tests fail against that unguarded behavior (verified by
temporarily removing the guard: 3 failed with `ValidationError` from
`DurableApproval` construction) and pass with the boundary guard in place.
