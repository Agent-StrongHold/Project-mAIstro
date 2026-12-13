## What I tried
- Froze #2810 scope at f3717ad76adb and supplied develop c20534687245; inspected supplied dispatch and check-0..4.log, not live GitHub.
- Preserved incoming unstaged/staged diffs and conflicted retro in ../incoming-2810{.patch,-index.patch,-retro-conflict.md}.
- Resolved the pending merge of supplied develop: only ATTEMPT-RETRO.md conflicted; retained staged #2824 develop content unchanged. Historical retros remain in both parents and the backup.
- Read Proposed ADR-121226-9f2e, Accepted ADR-083026-5fab, live routes, transport, component, adjacent backend and browser tests.
- Ran voice-live/CSP pytest, exact vulture scan, provenance, shipped-surface, security inventory, enumerations and frontend typed-client gates. Detailed evidence: REPAIR-2810.md.

## What worked
- Voice/CSP suite: 66 passed; driver inventory log matches 5590 backend tests.
- Vulture: 1196 reviewed / 1196 findings, unclassified 0; no ledger amendment warranted.
- Provenance (56 consumers), shipped-surface, security inventory, enumeration and typed-client gates pass; prior scanner findings not reproduced.
- Merge cc7a7edee0 completes supplied develop sync. Post-merge ruff check/format pass; vulture and provenance pass against c20534687245; HTTP-client/shipped-surface regression tests: 49 passed; git diff --check clean.
- No product-code change, new tests, or inventory delta for an unreproduced vulture failure; this round authored only ATTEMPT-RETRO.md and REPAIR-2810.md.

## What didn't
- Initial git status reported "You have unmerged paths." Only the shared retrospective conflicted in the preserved develop merge.
- Graduation is not demonstrated: ADR evidence table says "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected.", "Real-browser audio-privacy verification still required.", and "Owner ratification outstanding".
- No fresh hosted Gate C result was obtained; supplied in_progress status is not proof of success.
- Source review also found the finalized-turn callback uses current transportRef without checking the capture epoch; late-completion isolation requires a focused regression test before claiming AC3.

## What might work next
- Run the real registered-provider two-turn/barge-in/text roundtrip walkthrough and paired device/browser scenarios; attach redacted measurements and failures.
- Verify mute/end wire privacy and late completions across a scope change/re-latch in a real browser; bind completion callbacks to their originating capture epoch if reproduced.
- Obtain owner review of the comparison/privacy/cost/rollback ADR before default availability; do not mark graduation complete based on doubles.
- Re-run hosted clean-install/acceptance-state gates on the committed merge; local scanner success is not hosted CI evidence.
