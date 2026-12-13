## What I tried
- Read the driver's check-0..4.log (uv sync, ruff check, ruff format, 66 voice/CSP pytest, suite inventory 5590) — all green at 71cd0357a1.
- Re-ran the full executable gate battery first-hand: targeted pytest 66 passed; exact-CI vulture (1196/1196, unclassified 0); shipped-surface truth complete; enumerations no new gaps; typed-client none new; security inventory OK; ratchet provenance OK (56 consumers); tests/test_http_client_sites.py + test_shipped_surface_truth.py 49 passed; check-suite-inventory 21 suites ok.
- Ran the Playwright voice-live plate suite (`tests/e2e/voice-live.config.ts`, chromium): 2 of the first full cold runs failed the re-latch scenario's 5 s `turn_committed` poll; passes in isolation and warm.
- Diagnosed the failure from the trace page snapshot: re-latched session listened but the fresh utterance never sent (no user message, no throw) → the mock WS route's `providerSocket = null` on close let a late close of the ended session's socket null the *new* session's socket, silently no-oping the optional-chained `speak`.
- Fixed the harness race in `voice-live-control.spec.ts` (null only if still the closing socket), updated `docs/testing/inventory-notes/2810-live-voice-relatch.md` (+0 pytest delta), re-ran cold/warm: 5 of 5 pass.

## What worked
- All Python gates reproduce green first-hand at the exact head; prior attempt findings (httpx seam, per-user count, route classification, typed-client) remain fixed.
- The re-latch flake was reproduced, mechanism identified from the captured failure state (toggle "Listening · Live ON", second message absent), and eliminated: pre-fix 2/3 cold full-suite runs failed; post-fix 5/5 runs pass.
- Suite inventory and note front-matter (`inventory-delta: +0`) stay consistent.

## What didn't
- AC1/AC2-reports/AC3-real-browser/AC4-ratification remain owner-run: no consented registered provider, real devices, or hosted Gate C result exists here; the ADR's evidence table already records them as outstanding and nothing in this round can prove them.
- One `pkill` + rerun attempt timed out at 280 s (vite boot) before any test ran; a clean retry passed — no signal lost.

## What might work next
- Wait for hosted Gate C on this exact SHA; a local pass is not hosted evidence.
- Owner actions: real-provider two-turn/barge-in/text walkthrough, paired device/browser reports, real-browser audio-privacy verification, ADR-121226-9f2e ratification.
- If CI ever reruns the plate lane, run the suite once from a cold process before judging (first-run timing differs).
