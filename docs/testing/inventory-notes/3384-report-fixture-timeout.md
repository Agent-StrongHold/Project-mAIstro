---
inventory-delta:
  packages/maistro-core/tests: +1
---

# Ensemble report fixture stays inside the suite timeout (#3384)

`test_report_fixture_builds_inside_the_suite_timeout` requests the module
report fixture before the determinism case rebuilds it. pytest-timeout charges
the fixture setup to the first test that asks for the report, and that build
plus a second full invocation exceeded the 30 second suite timeout.

No tests were removed and no skips were added.
