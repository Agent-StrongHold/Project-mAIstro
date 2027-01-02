---
id: SPEC-122026-a002
title: Spec-first delivery governance evidence
repo: maistro-engine
kind: spec
status: AC Defined
created: 2026-12-20
accepted: 2026-12-20
substrate:
  - maistro-engine#ADR-002
implements:
  - maistro-engine#ADR-002
related: []
contracts:
  - behavioral
tests:
  - tests/test_check_citation_status.py
  - tests/test_check_ac_state.py
  - tests/test_mutation_pr_gate.py
  - tests/test_check_branch_protection.py
  - tests/test_check_pr_base.py
  - tests/test_check_ratchet_provenance.py
ac-modules:
  AC-1: 'maistro_registry.citations'
  AC-2: '@tool/check_ac_state_impl'
  AC-3: '@tool/check_ac_state_impl'
  AC-4: '@tool/mutation_pr_gate'
  AC-5: '@tool/check_branch_protection'
  AC-6: '@tool/check-pr-base'
  AC-7: '@tool/check_ac_state_impl'
layer: Foundation
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-20
  - status: Accepted
    date: 2026-12-20
  - status: AC Defined
    date: 2026-12-20
---

# SPEC-122026-a002: Spec-first delivery governance evidence

## Acceptance criteria

- [ ] **AC-1** Active documents reject inactive governing authorities.
- [ ] **AC-2** Changes introducing missing ADR to SPEC to AC links are rejected.
- [ ] **AC-3** Missing, nonpassing or unreachable evidence cannot receive reachable credit.
- [ ] **AC-4** Governed mutation checks reject new unapproved survivors and regression below reviewed floors.
- [ ] **AC-5** Declared required checks agree with executable workflow producers.
- [ ] **AC-6** Unauthorized PR base branches are rejected and authorized release routing is accepted.
- [ ] **AC-7** Acceptance exemptions require a reason and apply only to the named criterion.
- [ ] **AC-8** Behavioral implementation changes trace to their governing specification and acceptance criteria, with scoped nonbehavioral exceptions.
  <!-- ac-state: unproven AC-8 - comprehensive implementation-to-spec enforcement has not been verified; track under epic #160 -->
- [ ] **AC-9** New behavior follows test-first sequencing with failing happy-path and edge-case tests before implementation.
  <!-- ac-state: unproven AC-9 - historical sequencing cannot be established from a passing final test suite; enforcement evidence remains unverified under epic #160 -->

## Verification

Existing tests are reused. AC-5 concerns declared configuration, not independently verified deployed rulesets. AC-7 is supplemented by trusted baseline provenance tests. Run the existing acceptance-state gate and verify anchors and outcomes before claiming coverage. No change to coverage computation or baseline floors is authorized.
