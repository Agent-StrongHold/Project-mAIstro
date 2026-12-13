## What I tried
- Froze scope to #2810 at f9653a96963e; inspected job dispatch body and check-0..4.log, existing voice ADR, accepted turn-identity ADR, production lifecycle/transport and adjacent tests.
- Added REPAIR-2810-NOTES.md; replaced this retrospective (previous version preserved in git history). No product, test or ledger changes.
- Executed exact requested vulture gate; Node transport regressions; scoped backend voice/CSP/security-header pytest; ruff check/format; security inventory, enumeration and frontend typed-client gates.
- Kept canonical Run authority and disabled-by-default availability unchanged; no guessed scanner repair.

## What worked
- Vulture: 1196 reviewed / 1196 findings, unclassified 0, never_allowlist 0; no amendment justified.
- Node shipped-transport tests: 3 passed; backend focused suite: 74 passed.
- Ruff check and format --check passed (7979 files); security inventory passed (67 paths / 26 rows), enumeration no new gaps, frontend typed client none new.
- Existing transport inventory note documents meaningful queued-frame / late-permission / late-module regressions; no new tests needing inventory deltas.

## What didn't
- AC1/AC2/AC3 real-provider/browser evidence and AC4 owner ratification remain absent; ADR-121226-9f2e states "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected.", "Real-browser audio-privacy verification still required.", and "Owner ratification outstanding".
- Hosted Gate C is supplied as "in_progress"; no final-SHA hosted success proven locally.
- An initial guessed ADR filename returned "ENOENT: no such file or directory"; resolved the existing filename and read it. A top-level test-definition grep returned 1 because tests are indented, not because validation failed.

## What might work next
- Owner: register a consented native provider and demonstrate two hands-free turns, barge-in, text/voice roundtrip and End against authorized artifacts.
- Collect paired device/browser task reports and real-browser wire privacy/failure-matrix evidence; review/ratify the Proposed ADR before default availability.
- Run hosted Gate C on final SHA. Re-run standalone Node transport tests explicitly; pytest does not include them.
