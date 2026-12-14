---
inventory-delta:
  tests/: +13
---
# #2724: refuse expected-failure tests as certification coverage

Adds 13 nodes to `tests/test_external_interaction_certification.py`:

- `TestCoverageNodeResolution::test_expected_failure_marks_decide_whether_a_node_is_coverage`
  (11 parameterized cases: function-level `xfail` as a call and bare, an imported
  `xfail` name, `marks=pytest.mark.xfail` on a `pytest.param`, `pytest.mark.skip`,
  a class decorator, a class `pytestmark`, a module `pytestmark`, a module-level
  `pytest.skip(..., allow_module_level=True)`, plus two controls that must stay
  acceptable: `skipif` and a parametrize value spelled `xfail`/`skip`);
- `TestCoverageNodeResolution::test_shipped_strict_xfail_nodes_are_refused_as_coverage`
  against the real tree;
- `TestLedgerGateRuns::test_claim_citing_an_expected_failure_cannot_certify`
  through the wired `--gate` run.

## Why

The gate's closure-claim check (`_covers_problems`) verified only that a cited
test node *exists* at its Python scope. This lane's own tree carries strict-xfail
nodes whose names spell out the vectors they reproduce the blocker for
(`TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header`,
`TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`).
Against the model at `6cdf705718`, a claim mapping `forwarded_link` and `restart`
to those two nodes produced **zero** refusals even though both nodes fail under
`--runxfail` on the shipped composition. With an allowed evidence class and a
matching SHA, such a claim would have reached `CERTIFIED`. The gate now refuses a
cited node marked `xfail` or `skip` at any scope pytest accepts; `skipif` is
deliberately still accepted because its nodes run when the condition holds, and
that is what the executed evidence must record.

No product code, claim or `exit_ready` state changes. `exit_ready` stays `false`.
