# Attempt retrospective — lane L2810, verifier/writer round at b34c1c32c0

## What I tried
- Froze scope to #2810 at b34c1c32c089 (clean tree, no uncommitted salvage). Read driver check-0..4.log (uv sync, ruff check, format, 66 pytest, suite inventory 5590 — all green) and dispatch-context (issue body, 80 comments, prior retros).
- Re-proved the AC3 transport repair first-hand, not from prior claims: ran `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs` → 3/3 pass on HEAD; mirrored the same harness in /tmp against `b34c1c32c0^:…/voiceLiveTransport.ts` → 0 pass / 3 fail with the exact queued-frame, late-permission-track and late-module assertions. Repair is regression-proven.
- Ran 158 backend voice pytest (sessions/CSP/auth/intent/gates/security-headers); Playwright control plate `npx playwright test --config voice-live.config.ts` → 5 passed (2.4m) incl. consent gating, latch/end, mute, no orphaned mic.
- Ran CI gates with CI's exact argv: check-vulture-baseline (1196/1196), check-shipped-surface-truth --require-clean, check_enumerations, check-frontend-typed-client (67 tolerated, none new), check-security-inventory, check-ratchet-provenance, ruff check + format --check; frontend `npm run build` ✓.
- Verified each prior finding's fix in code: httpx seam (security-inventory RC=0), enumeration gaps gone, typed-client ledger complete, per-user `active` count (voice_live.py:658), barge-in `speech_started → interrupt() → response.cancel` (transport.ts:244,329).

## What worked
- No develop drift: origin/develop is still 45850601b4, merge-base equals the assigned base; no sync conflict for Gate C.
- Every executable acceptance check passes on this SHA with zero repairs needed; no ledger amendment was justified (vulture 1196/1196, unclassified 0).
- The inventory note `docs/testing/inventory-notes/2810-live-voice-transport-privacy.md` exists with `inventory-delta:` front-matter; no inventory changes required this round.

## What didn't
- AC1 (real registered provider walkthrough), AC2 (paired device/browser report collection), AC3 real-browser wire privacy, and AC4 owner ratification remain owner-run: no worker attempt can register a consented native provider or ratify ADR-121226-9f2e. Hosted Gate C on the final merge SHA is likewise outside this environment. Not fixable by code.

## What might work next
- Owner: run hosted Gate C on the final merge SHA; register a consented native provider; demonstrate two hands-free turns, natural barge-in, text↔voice switch, explicit end; collect paired device/browser reports via `GET /v1/voice/live/report`; ratify ADR-121226-9f2e before default availability.
- Re-run the standalone node transport command from the inventory note in future validation — it is not automatically included in CI.
