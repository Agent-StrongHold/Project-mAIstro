# Interaction assurance and exact-payload approval policy

Issue: [#2712](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2712) —
child of epic [#2703](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2703)
(Governed asynchronous external interactions over canonical HITL).
Authority: [ADR-090726-9a4e](../adr/ADR-090726-9a4e-crypto-bound-approvals-hybrid-webauthn-biscuit-hash-chain.md)
(crypto-bound approvals), [#60](https://github.com/Agent-StrongHold/Project-mAIstro/issues/60)
(common approval capability), [#329](https://github.com/Agent-StrongHold/Project-mAIstro/issues/329)
(exact-artifact binding).

This note records **who owns which half** of the assurance decision, so the later
A-epic lanes (`#2706` external principals, `#2713` invitations, `#2719` gateway,
`#2720` external surface, `#2721` continuation) extend this seam instead of
standing up a parallel authority.

## One seam, three roles

| Concern | Owner | Not owner |
|---------|-------|-----------|
| What a decision must prove (`required_assurance`, distinct approver, window) | the **policy evaluator**, through `PolicyVerdict` (`maistro.policy.types`) | the effect payload, the model, the caller, or the UI |
| Recording and settling the decision | `maistro.capabilities.approval_store` (`DurableApproval` + the three `ApprovalStore` backends) | any route, ticket system, or inbox of its own |
| Spending the decision to release an effect | `GovernedInvocationExecutionService` (`maistro.capabilities.governed_invocation`) | the node, the provider, or a resume path that skips the Invocation boundary |
| Minting assurance evidence | `maistro.capabilities.authority` — the ADR-090726 evidence seam | a caller-provided label |

No second scheduler, approval store, or authorization path is introduced: an
approval is admitted, settled and spent through the canonical
`Goal → Graph → Run → NodeRun → Attempt` seams exactly as before. What changed is
what the canonical seams now require.

## The ladder

`Assurance` (`maistro.capabilities.authority`) is an ordered, closed set:

```
password  <  otp  <  mfa  <  webauthn
```

- `password` is a one-factor session, **including a federated Entra or Google
  login with no step-up claim**. It proves identity, not presence — the epic's
  "login alone does not imply MFA or artifact-bound approval" is expressed by it
  clearing no floor above itself.
- `otp` and `mfa` are second-factor and multi-factor sessions that are still not
  bound to the approved artifact.
- `webauthn` is a human-presence assertion over the exact approval payload
  (ADR-090726 leg 1). It is the only class that proves a person signed *this*
  effect.

Anything else — `""`, `"email"`, `"reply-accepted"`, a non-string — is **not a
level**: `parse_assurance` returns `None` and it satisfies nothing. A default
email reply is refused by construction rather than by a denylist, and a policy
that names an unrankable floor is denied at admission instead of parking a
request no answer could ever settle.

## What the server checks before an effect resumes

`approval_policy_violation()` is the single canonical reading of the policy, and
`GovernedInvocationExecutionService` runs it in front of every provider dispatch
that an existing approval would release. It returns a reason, never a
permission, and it has no permissive branch:

1. **revocation** — a withdrawn approval (`revoked_at` / `revoked_by`, set through
   `ApprovalStore.revoke`) never authorizes again; revoking a pending request
   withdraws it without settling it.
2. **exact payload** — the stored `request_digest` must equal the live digest of
   the request being attempted, and the evidence signature covers that digest, so
   an approval for one effect cannot release another and cannot be replayed after
   the payload changes.
3. **freshness** — the decision window must still be open. The window is the
   verdict's (`approval_window_seconds`), clamped to `MAX_APPROVAL_DECISION_WINDOW`
   and defaulting to `APPROVAL_DECISION_WINDOW`; it is a *length* policy set at
   admission, re-based on the decision when that decision is made, so a late answer
   does not inherit a clock nobody could meet while an old answer still stops
   authorizing. Durability alone cannot make a weak approval immortal (#329's
   warning).
4. **separation of duties** — the approver is never the requester named on the
   ask (`ApprovalRequest.requester`), and never the executing principal when the
   policy demanded a distinct approver (`require_distinct_approver`). The store
   enforces the first half when the decision is made; the gate enforces both when
   it is spent. A distinct-approver demand also cannot be spent by an invocation
   that names no executing principal at all: `invoke(actor_id=...)` is optional,
   so treating an empty actor as a pass would let any caller opt out of the
   control by declining to say who it was. An unknown executor is an
   **unattributed** one and refuses (AC-3), which means callers that hold a real
   principal must pass it — `GovernedCanvasExporter.export_canvas` threads the
   route's `actor_principal_id` for exactly this reason. Autonomous seams with no
   human principal (the self-repair `infra_action` path) stay unattributed and are
   therefore refused by a distinct-approver policy rather than passing on silence.
5. **authority** — against the **stricter** of the recorded floor and the live
   policy floor, so raising a floor binds the next spend of an older approval.
   The level must rank at or above it *and* its signature must verify over this
   row's principal, request id and payload digest.

A refusal is a denial, not a re-park: an approval that cannot authorize this
effect must not quietly mint a second request for the same logical effect.

## Minting evidence (the ceremony's job)

`ApprovalEvidence` carries the claim; `verify_approval_evidence()` checks it. The
signature is produced by the existing canonical authority scheme — no second
crypto format:

```python
signature = sign_approval_authority(approval_evidence_authority(evidence), secret)
```

under `approval_signing_secret()` (the `CONDUCTOR_APPROVAL_SIGNING_SECRET`
deployment key, the same seam the RSI promotion gate signs with). Producing a
claim is the step-up ceremony's responsibility: ADR-090726-9a4e phases 2–4
(WebAuthn assertion over the challenge derived from `request_digest`, Biscuit
delegation) mint here, and `#2706` supplies the IdP authentication evidence that
justifies a level above `password`. Until a ceremony exists, a door that cannot
prove a level settles with **no** claim — which is exactly what the floor exists
to refuse.

## Failure posture

Unknown level, missing signature, unconfigured signing key, blank approver, blank
correlation identity, partial evidence claims, an unattributed executor for a
distinct-approver demand, and unattributable revocations all refuse.

Freshness is the deliberate exception to that list: a *naive* stored timestamp is
read as UTC rather than refused. A backend that dropped the offset would otherwise
make the comparison raise, and an exception inside a freshness check reads as an
outage rather than a refusal — so `approval_store._aware()` normalizes both sides
and the row still expires on its own terms (pinned by
`test_a_naive_expiry_is_read_as_utc_not_as_forever`). Normalizing the *timezone*
is not waiving the *deadline*: an expired approval still refuses.

The stored record keeps the floor it was admitted under, the level it was answered
with, the evidence id and the signature, and the
`capability.invocation.approval_required` /
`capability.invocation.approval_satisfied` events carry `required_assurance` /
`assurance` / `evidence_id` so an auditor can tell a step-up approval from an
unproven one without the database.

Tests: `packages/maistro-core/tests/capabilities/test_interaction_assurance_policy.py`,
the assurance and duty legs of `packages/maistro-core/tests/conformance/_approval_contract.py`
(which run the same contract against the in-memory, SQLite and PostgreSQL approval
stores, including that a distinct-approver demand survives the store), and
`packages/maistro-canvas/tests/test_publishing.py` for the exporter threading its
authenticated principal.
