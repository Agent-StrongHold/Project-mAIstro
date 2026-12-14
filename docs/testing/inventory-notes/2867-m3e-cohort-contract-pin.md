---
inventory-delta:
  packages/maistro-design/tests: +2
---
# 2867-m3e-cohort-contract-pin

Two named contract tests for the M3-E workshop cohort (#2867), mirroring the
M7-A15 cohort's issue-contract pins (`test_cohort_backends_match_the_issue_contract`,
`test_cohort_payload_kinds_are_named_and_registered`):

- `test_m3e_workshop_backends_match_the_issue_contract`
  (`TestPackExtensionRule`): pins each new pack's `execute_backends` by exact
  set equality to the issue bullets — plant shop and dog training are
  catalog + commerce with no canvas, only the social-media workshop binds
  canvas, the novel is text-only. Proved non-vacuous: adding an undeclared
  `canvas` binding to `plant_shop.yaml` in-process fails the test; reverting
  passes it.
- `test_m3e_payload_kinds_are_named_and_fail_closed`
  (`TestPackExtensionRule`): pins the judged payload kinds and the
  thin-pack fail-closed contract. Writing it exposed a real shell defect:
  `payload_model()` documented "or `None`" but raised `KeyError` for a
  declared kind with no registered schema (it caught only `ValueError`
  around a dict lookup), so a judged emission for `inventory_snapshot`,
  `curriculum_outline`, or `manuscript` crashed with `KeyError` instead of
  the contracted `PackArtifactError` from `parse_pack_artifact` step 3.
  `payload_model` now answers the lookup (`except (ValueError, KeyError)`);
  the test pins `payload_model(kind) is None` + `PackArtifactError` for the
  three schema-less kinds and a real `OperationsPlan` validation for the
  social-media workshop, whose judged kind reuses small_business's
  registered schema (data reusing a shell schema — no shell change).

No compensating change: both are new tests in `packages/maistro-design/tests`,
no test removed or parametrization changed.
