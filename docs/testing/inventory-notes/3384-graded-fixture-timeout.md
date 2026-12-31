---
inventory-delta:
  packages/maistro-core/tests: +1
---

# Graded ensemble enumeration stays inside the suite timeout (#3384)

The canonical fan-out made the full ensemble report take longer than the
30 second pytest timeout under branch coverage. The graded ladder is the
long section, so it now builds in its own module fixture.
`test_graded_report_is_deterministic_across_invocations` rebuilds that
section and checks the assembled report digest.

No tests were removed and no skips were added.
