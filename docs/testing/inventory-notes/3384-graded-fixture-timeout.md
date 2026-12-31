---
inventory-delta:
  packages/maistro-core/tests: +32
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

Width 5 is still 243 trials, and under branch coverage a slice of 81
trials exceeded the suite timeout when the determinism case rebuilt it.
Each graded slice is now at most 27 trials, the width-3 ladder that
stayed inside the timeout on the same runner.
`test_graded_slices_cover_every_quality_vector` checks that the slices
still enumerate the full ladder.

The base report rebuild also exceeded the timeout after the module
fixture had already built it. The fixture case now owns that build, and
each report section has its own determinism case that rebuilds only that
section.

No tests were removed and no skips were added.
