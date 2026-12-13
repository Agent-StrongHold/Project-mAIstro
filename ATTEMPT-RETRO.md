## What I tried
- Froze scope to #2810 at 8f7e716d036b, assigned base f4c7176c885e; read dispatch ACs, driver check-0..4 logs, live-voice ADR and accepted containment/idempotence ADRs.
- Preserved incoming merge state in ../incoming-2810.patch, ../incoming-2810-index.patch and ../incoming-2810-ATTEMPT-RETRO.md before editing.
- Resolved only the root retrospective conflict; MERGE_HEAD was already the exact assigned develop base. Incoming #2828 product changes are preserved unchanged.
- Inspected services/voice_live.py, frontend/src/lib/voiceLiveTransport.ts, adjacent backend tests and browser harness. Recorded scope/results in REPAIR-2810-VALIDATION.md.
- Ran exact requested vulture command, ruff check/format, focused pytest, security inventory, enumerations, frontend typed-client and backend suite inventory.

## What worked
- Vulture: 1196 reviewed identities / 1196 findings, unclassified 0; post-merge rerun at 3bf67e76c830 uses assigned base f4c7176c885e and passes; no ledger amendment justified.
- Ruff check and format --check passed; voice-live + security-headers pytest: 45 passed; HTTP-client + shipped-surface pytest: 49 passed.
- Security inventory passes; no new enumeration gaps; typed-client none new; backend inventory matches 5590.
- Prior dispatch barge-in claim is stale: voiceLiveTransport.ts speech_started calls interrupt(), which sends response.cancel.
- No new tests or inventory changes needed for this merge-resolution/validation-only round.

## What didn't
- Incoming git status reported "both modified:   ATTEMPT-RETRO.md"; preserved conflicting content externally and resolved to this attempt's required four sections.
- ADR-121226-9f2e still states "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected", "Real-browser audio-privacy verification still required", and "Owner ratification outstanding".
- No consented real-provider walkthrough, paired reports, or owner review was performed; no hosted Gate C result for the new commit is available locally. Local passing gates cannot prove graduation.

## What might work next
- Owner: register a consented native provider; run two hands-free turns, natural barge-in, text/voice roundtrip and explicit end against the same authorized tasks.
- Collect per-task paired device/browser distributions and verify outgoing wire silence after mute/end plus failure/scope/revocation behavior with draft/edit preservation.
- Attach reproducible evidence to ADR-121226-9f2e and obtain owner review; rerun hosted Gate C on the resulting exact SHA.
