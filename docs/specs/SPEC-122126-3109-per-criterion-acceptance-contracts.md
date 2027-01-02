---
id: SPEC-122126-3109
title: "Per-criterion acceptance contracts with required proof levels"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-21
history:
  - status: Proposed
    date: 2026-12-21
    reason: >-
      the measurement contract for #3109; owner review pending alongside its
      ADR-122126-3109.
substrate:
  - maistro-engine#ADR-122126-3109
implements:
  - maistro-engine#ADR-122126-3109
related:
  - maistro-engine#ADR-032
  - maistro-engine#ADR-082526-aef8
  - maistro-engine#SPEC-082926-c2d7
supersedes: []
superseded-by: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - tests/test_ac_state_contracts.py
source:
  - scripts/check_ac_state_impl.py
  - scripts/ac_outcome_plugin.py
ac-modules:
  AC-1: '@tool/check_ac_state_impl'
  AC-2: '@tool/check_ac_state_impl'
  AC-3: '@tool/check_ac_state_impl'
  AC-4: '@tool/check_ac_state_impl'
  AC-5: '@tool/check_ac_state_impl'
  AC-6: '@tool/check_ac_state_impl'
layer: Governance
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-122126-3109: Per-criterion acceptance contracts with required proof levels

Implements #3109 over the decision recorded in ADR-122126-3109. This spec is
also the pilot: every criterion below carries a real `ac-contract` block whose
door is the workflow that runs this gate (`.github/workflows/quality.yml`),
whose evidence is this spec's own test file, and whose negatives are the
refusal tests — the gate proves the #2703-shaped false-complete cases are
blocked by refusing to grade itself on anything weaker.

## Decision

`scripts/check_ac_state_impl.py` parses `ac-contract` body blocks, validates
kind/outcome/entry-point/required against the kind floors, resolves entry
points against the shipped-surface census and the reachability universe, binds
evidence to the resolved door, computes per-criterion proof levels from the
measured run, and refuses touched criteria whose contract is absent,
ambiguous, or unmet by their measured proof. `scripts/ac_outcome_plugin.py`
records per-node outcomes (`passed|failed|skipped|error`) so evidence binds to
executed tests, with abstention visible. Criteria without a contract keep
their legacy rung; the rungs, ratchet counters and design coverage are
unchanged.

## Acceptance criteria

- [ ] **AC-1** The existing gate owns criterion identity and state; a touched
  operational criterion requires a concrete entry point, observable outcome
  and required level, missing or ambiguous evidence fails the claim, and an
  explicit `ac-state: unproven AC-N - reason` marker still permits a safe
  partial merge.

<!-- ac-contract AC-1
kind: tooling
entry-point: workflow:quality.yml
outcome: the criterion mandate refuses a touched criterion with no contract and honors declared-unproven exemptions
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestContractParsing::test_a_contract_block_parses_into_its_fields
  - tests/test_ac_state_contracts.py::TestContractMandate::test_a_touched_criterion_without_a_contract_is_a_violation
  - tests/test_ac_state_contracts.py::TestContractMandate::test_a_declared_unproven_reason_still_exempts
negatives:
  - tests/test_ac_state_contracts.py::TestContractValidation::test_missing_entry_point_outcome_or_required_are_named
  - tests/test_ac_state_contracts.py::TestContractParsing::test_a_malformed_block_is_kept_and_flagged_not_dropped
-->

- [ ] **AC-2** A green isolated test plus an import-reachable module cannot
  discharge a product behavior criterion: proof must bind the declared shipped
  composition, and a test-only alternate composition is refused as an entry
  point.

<!-- ac-contract AC-2
kind: tooling
entry-point: workflow:quality.yml
outcome: shipped-level proof requires a resolved door with bound evidence and passing negatives
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestProofLadder::test_passing_evidence_and_negatives_at_a_bound_door_reach_shipped
  - tests/test_ac_state_contracts.py::TestProofLadder::test_unbound_evidence_cannot_reach_shipped
  - tests/test_ac_state_contracts.py::TestProofLadder::test_component_proof_still_passes_without_a_door
negatives:
  - tests/test_ac_state_contracts.py::TestEntryPointResolution::test_a_test_tree_entry_point_is_refused
  - tests/test_ac_state_contracts.py::TestProofLadder::test_a_wrong_door_cannot_reach_shipped
-->

- [ ] **AC-3** Evidence binds the candidate tree, a stable contract revision
  and executed test nodes with actual outcomes, where skip, xfail and
  abstention are recorded and never discharge; candidate-authored checkboxes
  and markers alone cannot elevate state.

<!-- ac-contract AC-3
kind: tooling
entry-point: workflow:quality.yml
outcome: the report binds each contract to its revision and per-node outcomes including skips
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestEvidenceBinding::test_bindings_record_each_declared_test_outcome
  - tests/test_ac_state_contracts.py::TestEvidenceBinding::test_the_revision_moves_with_the_contract
  - tests/test_ac_state_contracts.py::TestEvidenceBinding::test_head_tree_names_a_commit
negatives:
  - tests/test_ac_state_contracts.py::TestProofLadder::test_a_skip_is_recorded_and_never_discharges
  - tests/test_ac_state_contracts.py::TestProofLadder::test_evidence_that_never_ran_is_named
-->

- [ ] **AC-4** New and touched claims cannot bank weak proof into the legacy
  population; unchanged criteria keep their rung, stay grandfathered on the
  folded bound, and no new ratcheted counter or baseline row is introduced.

<!-- ac-contract AC-4
kind: tooling
entry-point: workflow:quality.yml
outcome: untouched legacy criteria are never mandated and the ratcheted counter set is unchanged
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestContractMandate::test_untouched_legacy_criteria_stay_grandfathered
  - tests/test_ac_state_contracts.py::TestPilot2703::test_the_legacy_ladder_is_untouched_by_the_extension
negatives:
  - tests/test_ac_state_contracts.py::TestContractMandate::test_weak_proof_below_the_declared_requirement_fails
-->

- [ ] **AC-5** The refusal fixtures hold: mock-only DI and test-tree entry
  points, wrong or disabled doors, stale contract revisions, skipped evidence
  and relabeled criteria each fail their claim, while legitimate component and
  tooling proofs still pass.

<!-- ac-contract AC-5
kind: tooling
entry-point: workflow:quality.yml
outcome: every named refusal fixture fails and every legitimate component and tooling proof passes
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestProofLadder::test_unbound_evidence_cannot_reach_shipped
  - tests/test_ac_state_contracts.py::TestEvidenceBinding::test_the_revision_moves_with_the_contract
  - tests/test_ac_state_contracts.py::TestProofLadder::test_component_proof_still_passes_without_a_door
negatives:
  - tests/test_ac_state_contracts.py::TestProofLadder::test_a_skip_is_recorded_and_never_discharges
  - tests/test_ac_state_contracts.py::TestEntryPointResolution::test_a_test_tree_entry_point_is_refused
  - tests/test_ac_state_contracts.py::TestEntryPointResolution::test_a_route_no_surface_knows_is_refused
  - tests/test_ac_state_contracts.py::TestContractMandate::test_a_relabeled_criterion_is_touched_again
-->

- [ ] **AC-6** The #2703 pilot maps a real interaction door to a provider
  contract without activating deferred functionality; a false-complete claim
  is blocked, and unresolved real-provider UAT is reported as unverified
  rather than proven.

<!-- ac-contract AC-6
kind: tooling
entry-point: workflow:quality.yml
outcome: the pilot door resolves against the real shipped census and certification reads as unverified
required: shipped
evidence:
  - tests/test_ac_state_contracts.py::TestPilot2703::test_the_pilot_door_is_a_real_shipped_surface
  - tests/test_ac_state_contracts.py::TestPilot2703::test_unresolved_real_provider_uat_reads_as_unverified
negatives:
  - tests/test_ac_state_contracts.py::TestContractMandate::test_a_false_complete_claim_is_blocked
-->
