---
inventory-delta:
  packages/maistro-core/tests: +72
---

# auto-2712-2712-enforce-interaction-assurance-and-exact (#2712, epic #2703 A3)

Interaction assurance and exact-payload approval policy. Every added node is a
negative or positive control on the same two canonical seams: the durable
approval record plus its resolving stores (`maistro.capabilities.approval_store`)
and the governed resume gate (`maistro.capabilities.governed_invocation`).

## `packages/maistro-core/tests` (+69)

### +60 — new `tests/capabilities/test_interaction_assurance_policy.py`

Policy vocabulary (AC-3, fail closed on weak/unknown claims):

- `test_an_unknown_claim_is_not_an_assurance_level` (9 params),
  `test_a_non_string_claim_is_not_an_assurance_level` (4),
  `test_case_and_padding_are_normalized_but_not_reinterpreted`,
  `test_assurance_is_an_ordered_floor_not_an_equality_check` (13) — proves
  `password` (an Entra/Google session with no step-up claim) clears no floor,
  `otp`/`mfa` do not reach `webauthn`, and an unrankable name fails on either
  side.
- `test_evidence_without_a_deployment_key_is_unverifiable` — the four refusal
  reasons of the evidence seam, including a signature minted over a different
  payload digest.
- Model-boundary refusals (AC-3): `test_a_half_recorded_assurance_claim_is_refused_by_the_model`,
  `test_an_unrankable_policy_floor_is_refused_by_the_model` (3),
  `test_an_anonymous_revocation_is_refused_by_the_model`.

Admission records what policy demanded (AC-1):

- `test_admission_records_the_policy_floor_window_and_duties` — the floor, the
  distinct-approver demand and the deadline land on the durable row and in the
  `approval_required` event, sourced from the verdict, never the request.
- `test_an_approval_window_can_be_shortened_never_extended` — the window clamps to
  `MAX_APPROVAL_DECISION_WINDOW`.
- `test_an_unrankable_policy_floor_denies_instead_of_parking_forever` — the effect
  is denied, no approval is parked, and the provider is not called.

The door refuses decisions that could never authorize (AC-3/AC-4):

- `test_an_unauthenticated_reply_cannot_settle_a_step_up_request` (the default
  email-reply shape),
- `test_a_federated_login_alone_is_insufficient_assurance`,
- `test_an_invented_assurance_tier_is_not_a_level`,
- `test_a_partial_assurance_claim_is_refused`,
- `test_evidence_signed_under_another_key_cannot_settle`,
- `test_evidence_minted_for_another_principal_cannot_be_used` (wrong actor),
- `test_evidence_minted_for_another_payload_digest_cannot_be_used` (replay),
- `test_the_requester_cannot_approve_its_own_effect` (separation of duties),
- `test_a_verified_step_up_decision_settles_and_persists` (positive control).

The resume gate in front of the provider (AC-1/AC-2/AC-4):

- `test_exact_payload_with_step_up_assurance_releases_the_effect` — positive path,
  and the `approval_satisfied` audit names the floor and the level that cleared it,
- `test_a_changed_payload_cannot_be_approved_by_the_parked_decision`,
- `test_a_raised_policy_floor_binds_the_next_spend` (insufficient assurance),
- `test_an_elapsed_decision_window_cannot_release_the_effect` (freshness),
- `test_a_late_answer_is_measured_from_the_answer_not_the_ask`,
- `test_a_shortened_window_survives_the_decision`,
- `test_a_recorded_window_is_clamped_not_ignored` — the window is a length policy
  set, re-based on the decision when it is made, never silently restored to the
  default.
- `test_a_revoked_approval_cannot_release_the_effect` and
  `test_revoking_a_pending_request_withdraws_it_without_settling_it` (revocation),
- `test_a_revocation_names_a_principal_or_does_not_happen`,
- `test_the_executing_principal_cannot_approve_when_policy_says_otherwise`,
- `test_a_parked_approval_is_not_a_decision`,
- `test_an_unbound_or_mismatched_digest_authorizes_nothing`,
- `test_a_naive_expiry_is_read_as_utc_not_as_forever`,
- `test_an_aging_approval_default_expires_without_being_told_to`.

### +12 — `tests/conformance/_approval_contract.py` (4 checks x 3 backends)

One durable-approval contract, run unchanged against the in-memory, SQLite and
PostgreSQL stores, so the assurance semantics cannot depend on which backend a
deployment selected:

- `resolve_refuses_an_unmet_assurance_floor` — no claim, a weak claim, a forged
  claim; the row stays pending.
- `verified_assurance_evidence_round_trips` — the signed claim and the recorded
  floor survive a restart.
- `a_requester_cannot_approve_its_own_effect` — separation of duties at the store.
- `revocation_withdraws_and_survives` — anonymous and unknown-id revocations
  refuse; a revocation does not settle the request, is idempotent, and survives a
  restart.

The PostgreSQL leg skips without a server (the suite records that honestly); the
memory and SQLite legs run in CI and both pass here.

## Removed

Nothing. No test was deleted or renamed by this change.
