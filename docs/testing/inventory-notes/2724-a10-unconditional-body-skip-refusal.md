---
inventory-delta:
  tests/: +5
---
# #2724: refuse an unconditional in-body `pytest.skip()` as certification coverage

Adds 5 nodes to `tests/test_external_interaction_certification.py`:

- `TestCoverageNodeResolution::test_expected_failure_marks_decide_whether_a_node_is_coverage`
  (4 parameterized cases on the existing node: a bare `pytest.skip(...)` statement at
  the top of a test body and the same via `from pytest import skip`, both refused; a
  `pytest.skip(...)` guarded by an `if` and a `skip` that is merely an argument to
  another call, both still accepted);
- `TestCoverageNodeResolution::test_real_pg_suite_stays_citable_under_the_body_skip_rule`
  against the real tree.

## Why

The gate's closure-claim check refused a cited node *marked* `xfail` or `skip`
(`745491130b`) and bound every citation to its vector (`fa26608a50`). A third
spelling of the same non-result was still accepted: a bare `pytest.skip(...)` as
the first statement of the test's own body. Executed against the model at
`dd78ab93a5`, a claim citing such a node for `forwarded_link` produced **zero**
refusals for that vector, while the identical test marked `@pytest.mark.skip` was
refused. Both nodes never run; the stated reason for allowing `skipif` ("its nodes
do run when the condition holds") does not cover a skip that has no condition.

The rule added in `_skips_before_running` looks only at the function's *direct*
statements and only at a `skip`/`xfail` that is the callee of a whole statement, so
the conditional shapes stay citable: `skipif`, a skip under an `if` or `try`, and
the one real-PostgreSQL suite in this tree, whose DSN guard lives in the `replicas`
fixture and only fires when `pg_pool is None`. The real-tree test pins exactly that
- every test definition in `test_pg_external_settlement_replicas.py` (ten, collecting
to twelve nodes) must keep resolving to coverage - and fails, naming the node, if the
guard is ever moved into a test body as a bare statement (checked in memory, not by
editing the tree). Mutation check: forcing `_skips_before_running` to `False` makes
both refusal cases fail, so they test the rule rather than the fixture.

No product code, claim or `exit_ready` state changes. `exit_ready` stays `false`.
The strict gate still exits 1 at this tree; this closes a way a *future* claim could
have certified, it is not certification.
