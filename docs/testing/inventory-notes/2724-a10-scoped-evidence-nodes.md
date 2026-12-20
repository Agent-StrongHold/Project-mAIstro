---
inventory-delta:
  tests/: +15
---
# #2724: resolve scoped certification evidence nodes

Adds 14 structural coverage-reference cases and one reference to the real
shipped HTTP-vector test. Before the repair, the actual
`TestAC3InternalHitlBoundary::test_internal_hitl_regression_stays_out_of_reach_of_the_external_door`
node was rejected, but a file-only reference was accepted. A regex also accepted
comments, strings, helper functions and methods at an incorrect scope.

Resolve definitions through the Python AST without importing test files. Cover
module, async, class, nested-class and parameter-suffixed references, with
negative cases for file-only, helper, comment/string, wrong/missing class,
nested function and invalid Python. Correct the existing CLI fixture to cite
its actual `TestCli::test_report_mode_exits_zero_even_when_blocked` node.

The 15 new nodes were executed against the pre-repair implementation: 12 failed
and 3 passed. This is evidence of the reference-validation defect, **not** of
production lifecycle certification. Parameter suffixes resolve the base test
definition only; neither parameter collection nor execution/pass status can be
established by static inspection. Live CI/UAT and production prerequisite gaps
remain separate obligations. No certification ledger or quality grant is edited.
