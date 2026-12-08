---
inventory-delta:
  packages/maistro-core/tests: +81
  packages/maistro-canvas/tests: +1
---

# auto-2712-2712-enforce-interaction-assurance-and-exact (#2712, epic #2703 A3)

Interaction assurance and exact-payload approval policy. Every added node is a
negative or positive control on the same two canonical seams: the durable
approval record plus its resolving stores (`maistro.capabilities.approval_store`)
and the governed resume gate (`maistro.capabilities.governed_invocation`).

## `packages/maistro-core/tests` (+81)

### +66 — new `tests/capabilities/test_interaction_assurance_policy.py`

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
- `test_a_raised_distinct_approver_demand_binds_the_next_spend` — the SoD twin of
  the raised-floor test: the live verdict's `require_distinct_approver` reaches
  the spend gate and is OR-ed with the demand recorded at admission, so a policy
  that starts demanding a distinct approver denies the next spend by the approver
  as executor while still releasing it for a genuinely distinct one. Fails
  against the gate before the live demand was threaded (`DID NOT RAISE`).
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

Executor attribution, added in the repair round (AC-1/AC-3/AC-4):

- `test_a_distinct_approver_demand_is_not_satisfied_by_an_unknown_executor` (3
  params: `""`, `"   "`, `"\t"`) — a policy-demanded distinct approver is not
  discharged by an invocation that names no executor, and the same row still
  refuses the approver and still releases for a named distinct principal. This is
  the fail-open the gate used to have: `invoking_actor` defaulted to `""` and the
  old `approver == invoking_actor.strip()` comparison matched nothing, so omitting
  `actor_id` silently deleted the control. Fails against the pre-fix gate.
- `test_a_resume_that_names_no_principal_denies_a_distinct_approver_effect` — the
  same refusal proven at the production seam, asserting `InvocationDenied` and
  that no provider call happened. Fails against the pre-fix gate (`DID NOT RAISE`).
- `test_an_unattributed_resume_still_releases_where_no_distinct_approver_is_demanded`
  — positive control bounding the fix: no demand, no refusal. Passes before and
  after, which is the point: it prevents the repair becoming an outage.

### +15 — `tests/conformance/_approval_contract.py` (5 checks x 3 backends)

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
- `a_distinct_approver_demand_survives_the_store_and_binds_an_unknown_executor` —
  the demand itself must survive the backend: `require_distinct_approver` is
  recorded, read back after a restart, and the canonical gate then refuses an
  unattributed spend and the approver-as-executor while releasing a named distinct
  executor. Without this leg a store that dropped the flag would read as `False`
  to the gate and release a forbidden effect. Fails against the pre-fix gate on
  both the memory and SQLite legs.

The PostgreSQL leg skips without a server (the suite records that honestly); the
memory and SQLite legs run in CI and both pass here.

## `packages/maistro-canvas/tests` (+1)

- `TestGovernedExportVersions::test_export_attributes_the_invocation_to_the_authenticated_principal`
  — `export_canvas` already receives the route's authenticated principal for the
  Run spine but dropped it before `invoke`, leaving the durable Invocation
  attributed to nobody and the resume gate unable to check a distinct-approver
  demand. Asserts the principal reaches the Invocation and that an unstated
  principal stays empty rather than being invented. Fails when the threading is
  removed.

## Removed

One non-test deletion, recorded here because it is a dead-code ledger concern:
`maistro.capabilities.authority._vulture_assurance_usage` (and its
`typing.TYPE_CHECKING` marker) was removed. Its docstring justified the shim by
downstream consumers "outside the `packages/*/src` Vulture surface (the Conductor
HITL door and the step-up ceremony adapters)" — no such consumers exist at this
SHA, and `Assurance`, `parse_assurance` and `assurance_satisfies` are all used
in-surface, so `vulture` reports nothing for them with or without the shim and
`quality/vulture-baseline.json` carries no assurance rows. No test node changed as
a result.

## Repair round (CI SAST)

The gitleaks git-range scan flagged three `generic-api-key` findings on
`test_interaction_assurance_policy.py` (lines 537/639/671): the `_mint` helper
bound its signing sentinel through a keyword-named parameter, and gitleaks
reads such a binding as a credential assignment. The first repair attempt
(e1cd36f859) renamed the parameter (`secret=` → `material=`) and added a
commit-scoped, path-scoped, rule-scoped exemption for the introducing commit
`c8a7d9a4ad`. That attempt was wrong on both halves, established empirically
against the pinned gitleaks 8.30.1:

- The rename is ineffective. The generic-api-key rule matches the
  `assurance="password"` keyword on the same line, treats `,` as an assignment
  operator, and captures the following binding (`material=_SECRET`) as the
  secret — the renamed lines still triggered, 3 findings on e1cd36f859 plus
  the original 3 on c8a7d9a4ad.
- The commit scoping is inert. gitleaks 8.30.1 evaluates allowlist criteria
  with OR semantics by default (`detect.go: checkCommitOrPathAllowed`), so a
  matching path alone allows the whole fragment for every commit scanned;
  replacing the SHA with a deadbeef SHA changed nothing, and a synthetic
  future commit adding a live-key-shaped secret to that file was suppressed.
  The entry was a de-facto blanket disabling of generic-api-key on the
  assurance suite file.

The repaired entry replaces commit scoping with content scoping under
`condition = "and"` (which ANDs path and secret-regex at finding level):
only findings in that one file whose captured secret ends with the `_SECRET`
sentinel are exempted. Verified against gitleaks 8.30.1 on this branch:

- `82810ee544..HEAD` and merge-base `c2a22e55..HEAD` range scans: clean.
- Full-history `--all` scan: identical finding set to the pre-repair config
  (3 pre-existing findings on unrelated refs, none on this branch or
  develop) — no new suppression anywhere.
- Fail closed: a synthetic future commit binding non-sentinel values in the
  exact flagged shape (`material=_FUT9xQ2mK`, `material=Zk8sW2vN9pQ4rT6u`,
  `material=_OtherSigningMaterial`) is flagged identically with and without
  the entry; a live-key-shaped line (`sk-live-…`) is flagged (the old blanket
  suppressed it).
- Benign churn stays green: re-adding the same `_SECRET` sentinel shape in a
  future commit is exempted, matching the precedent entries' purpose.

Test count and node identities are unchanged by this round — the
inventory-delta above still holds.

## Salvage round (live SoD demand threaded to the spend gate)

One production seam left the stricter-of principle half-applied: the resume gate
in `governed_invocation.GovernedInvocationExecutionService._handle_existing_approval`
passed the live `required_assurance` into `approval_policy_violation` but not the
live `require_distinct_approver`, so the SoD demand was frozen at admission while
the assurance floor stayed live. `approval_policy_violation` now accepts
`require_distinct_approver` and enforces `recorded or live` (the same shape
`_stricter_floor` uses for assurance, and the same fail-closed direction: it can
only add refusals), and the resume gate threads `verdict.require_distinct_approver`.
Covered by `test_a_raised_distinct_approver_demand_binds_the_next_spend` above
(+1 node, reflected in the delta).
