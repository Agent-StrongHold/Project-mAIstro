---
inventory-delta:
  packages/maistro-bootstrap/tests: +3
  packages/maistro-core/tests: -3
---
# integration-absorb-develop-tonight-c32a

This note corrects the inventory after merging `develop` into the Fleet, Builders
and Workshop integration branch. No test was added or removed by this change; it
only fixes the bookkeeping for one retirement that two earlier notes recorded
independently. The net across all suites is zero.

Develop's `56-retire-dead-egress.md` (PR #2879, commit `16b6919f`) recorded
`packages/maistro-bootstrap/tests: -3`. In that commit
`packages/maistro-bootstrap/tests/test_model_selector.py` lost four tests
(`test_run_benchmark_refuses_library_callers`,
`test_run_benchmark_has_no_self_attested_operator_flag`,
`test_run_benchmark_allows_only_the_module_cli` and
`test_run_benchmark_refuses_a_faked_different_main`) and gained one
(`test_discover_models_keeps_gateway_listing`), which is a net of three.

The Fleet branch's `fleet-factory-builders-integration.md` had already moved that whole
file from `maistro-bootstrap` to `maistro-core`, where it lives at
`packages/maistro-core/tests/builders/interactive/test_model_selector.py`. It computed
its `maistro-bootstrap -173` and `maistro-core +890` before #2879 existed, so both
figures include the four retired tests.

Once the two branches were merged, git carried the #2879 edit onto the moved copy in
`maistro-core`, and no `test_model_selector.py` remains in `maistro-bootstrap`. Adding
both notes therefore subtracted the same three tests from `maistro-bootstrap` twice (once
inside the move, once in the retirement) and never subtracted them from `maistro-core`.
This note adds three back to `maistro-bootstrap` and removes three from `maistro-core`,
and collection now matches the recorded totals.
