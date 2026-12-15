## What I tried
- Frozen scope: #2810 only, exact head `30a9ea704d`, develop base `330ca84812cf` (verified ancestor); tree clean at start.
- Inspected driver logs check-0..4 (uv sync, ruff check/format, focused pytest 66, suite inventory 5591 — all RC=0), then re-proved the battery first-hand at the candidate SHA: exact-CI-argv vulture, enumerations, typed-client, security-inventory, ac-state bounds, voice/CSP pytest (66), root surface tests (52), node transport (7), `tsc --noEmit`, frontend lint + keyboard check.
- Reproduced then root-caused the Playwright e2e failure: served staging bundle has zero `voice-live-toggle`; re-ran the suite against this branch's own vite dev server (proxies /v1,/health → real Conductor on 8101) via an out-of-tree Playwright config with a managed webServer — no repo file edited.

## What worked
- Every deterministic gate RC=0 at `30a9ea704d`, including vulture 1195/1195, zero unclassified (no ledger amendment needed), enumerations/typed-client/security-inventory with no new findings.
- Playwright voice-live suite: **6/6 passed in Chromium** against the branch UI, covering consent sheet, latch + partial-never-sent + canonical Run, re-latch stale-reply exclusion, mute zero-frames + rapid toggles, headset-removal default stop, unregistered-provider unavailability — first e2e proof covering the newest voice code (`371e2bf1b3`, `6ca72a8e65`).
- Prior findings remain fixed in source: `shared_client` (services/voice_live.py:43,188), per-user active count (:661), `track.onended → onCaptureEnded` (voiceLiveTransport.ts:312–315), first-utterance cancel gating.

## What didn't
- e2e pointed directly at `localhost:8101`: `voice-live-toggle` never renders — the shared staging stack (`maistro-staging`, image built 2026-12-04 from old develop `47fe63e702`) predates the voice feature (0 occurrences in served `/assets/index-DuGC2WZ8.js`). Environmental; documented with the reproducible branch-dev-server path in REPAIR-2810-CURRENT.md.
- Gate C full local run: requires `docker compose down -v --remove-orphans` on the shared staging stack (ports 8000/8101 owned by another lane) — destructive, not attempted; the hosted run for this candidate is `in_progress`, not a failed command.

## What might work next
- Owner: ratify ADR-121226-9f2e (still `status: Proposed`), then run the consented real-provider walkthrough (two turns, barge-in, text↔voice, End), the paired #2809 comparison with device/browser reports, and the real-provider privacy/failure matrix; attach redacted SHA-bound artifacts for AC1–AC4.
- CI: let hosted Gate C complete for this SHA and retain the candidate image digest; for local e2e reruns, use the branch dev-server path recorded in REPAIR-2810-CURRENT.md rather than the stale staging bundle.
