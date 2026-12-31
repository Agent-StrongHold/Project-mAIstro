---
inventory-delta:
  packages/maistro-core/tests: +9
---

# Graded ensemble enumeration stays inside the suite timeout (#3384)

The canonical fan-out made the full ensemble report take longer than the
30 second pytest timeout under branch coverage. The graded ladder is the
long section, so it now builds in its own module fixture.
`test_graded_report_is_deterministic_across_invocations` rebuilds that
section and checks the assembled report digest.

Graded trials skip the 20ms overlap sleep. That sleep stays on the
structure arms that assert the concurrency witness. The graded ladder
checks quality selection and completion, and the witness is asserted
from the structure report.

Width 5 is still 243 trials, and under branch coverage that ladder alone
approaches the suite timeout. The graded cases now build one slice at a
time. `test_graded_slices_cover_every_quality_vector` checks that the
slices still enumerate the full ladder.

No tests were removed and no skips were added.
