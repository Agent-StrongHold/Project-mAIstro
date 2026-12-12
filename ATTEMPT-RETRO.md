# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Implemented the live-voice mode end to end on head `c1ebe17811` (develop):
  - Backend authority: `packages/hive-conductor/backend/services/voice_live.py`, `routes/voice_live.py`, settings in `config.py`, router wired in `main.py`. Consent gate → provider-issued scoped/expiring ephemeral credentials (hashed at rest) → lifecycle events → bounded telemetry ledger + `GET /v1/voice/live/report`.
  - Frontend control plate: `frontend/src/lib/voiceLive.ts`, `lib/voiceLiveTransport.ts` (native-duplex WS transport, PCM16/24k, server-VAD barge-in), `components/VoiceLiveControls.tsx`, integrated into `pages/Chat.tsx` (composer bar + exactly-once `onDone` Run linkage in `sendMessage`), styles in `index.css`.
  - Tests: `backend/tests/test_voice_live_sessions.py` (34), `tests/e2e/voice-live-control.spec.ts` (4) + local `voice-live.config.ts` lane.
  - AC4 record: `docs/adr/ADR-121226-9f2e-voice-live-native-audio-composer-mode.md` (Proposed) + ADR-INDEX row; inventory note `docs/testing/inventory-notes/2810-voice-live-native-audio.md` (+34, measured via `check-suite-inventory.py --suite ... --update`); e2e README row.

## What worked
- `uv run pytest packages/hive-conductor/backend/tests -q` → **5362 passed, 120 skipped** (7:33) — no regressions from main/config wiring.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py -q` → 34 passed.
- Playwright: `npx playwright test --config voice-live.config.ts` (Vite dev on :8109 proxying to the running compose backend) → **4 passed** (unavailable-409 plate, consent gate, latch/partial-never-sent/canonical-Run-turn_committed/barge-in/end-release, mute/resume/rapid-toggle release).
- Gates with CI arguments: `ruff check .` + `ruff format --check .` clean; `check-suite-inventory.py --suite packages/hive-conductor/backend/tests` ok; `check-adr-index.py` ok (after `--add-missing`); `check-contract-markers.py` ok (after adding `pytest.mark.contract("behavioral")` to the new test module); `check-frontend-api-routes.py`, `check-public-routes.py`, `check-route-permissions.py`, `check-permission-matrix`, `check-test-duplicates.py`, `check-backlog-consistency.py`, `check-adr-status-language.py` all ok; `npm run build` + `npm run lint` (typed-client ratchet baseline clean) + keyboard check pass.

## What didn't
- `check-suite-inventory.py --update` (unscoped) fails locally: "One or more suites failed to collect. That is a broken suite, not inventory drift" — the known ~34 collection errors without services; scoped `--suite` works.
- First ADR draft failed registry validation: `layer: Input should be 'Foundation', …` — `layer: Product` is not an enum member; changed to `UserClient`.
- Two e2e assertion bugs were mine (read `body.run_id`/`body.latency_ms` instead of `body.payload.…`), and a `dblclick` assertion raced the consent dialog's inert backdrop (second click closed it); restructured to deterministic steps.
- The dispatched control token cannot open a token-only path: `AuthMiddleware` owns authentication (Bare Bearer is parsed as a session id), so the token is proof-of-possession on session-scoped routes — documented, tested, not a second authorization path.

## What might work next
- Owner walkthrough for AC1/AC2/AC3 with a real registered provider (`VOICE_LIVE_PROVIDER=openai-realtime` + base URL/model/key): two hands-free turns, barge-in, text↔voice switch, explicit end; collect paired device/browser scenario reports from `/v1/voice/live/report`.
- Real-browser audio-privacy verification after mute/end (WebRTC inspector / provider-side silence) to complete AC3 evidence.
- Owner ratification of ADR-121226-9f2e before any default-availability flip (the mode ships disabled: `voice_live_provider` unset).
- If a second execution authority is ever proposed for live audio, reject it: turns already join the canonical chat Run path.
