---
inventory-delta:
  packages/hive-conductor/backend/tests: +34
---

# 2810 — Latching hands-free native audio mode

Adds the backend authority for the latching live voice mode and the control
plate that exercises it (#2810, M8-J):

- `backend/services/voice_live.py` + `backend/routes/voice_live.py` — consent
  gate, provider registry (native-duplex only, OpenAI-compatible realtime
  adapter), scoped expiring credentials hashed at rest, single-latch rule per
  chat session, expiry/idle sweep on access, terminal-event default stop
  (hidden/disconnected), bounded event ledger, and the AC2 report
  (`GET /v1/voice/live/report`) that records distributions and failures, not
  averages.
- `backend/tests/test_voice_live_sessions.py` — the +34 node IDs: unset means
  closed (409, never a fallback), affirmative-consent enforcement, credential
  scoping/expiry/idle, proof-of-possession on the session-scoped routes,
  idempotent release, unknown-event refusal, `turn_committed` requiring the
  canonical Run id, cross-user/Workspace/Project 404-or-refusal, provider
  failure leaving nothing behind, and the report shapes.
- `frontend/src/lib/voiceLive.ts` + `voiceLiveTransport.ts` +
  `components/VoiceLiveControls.tsx`, wired into `pages/Chat.tsx` — the
  control plate (Off/Connecting/Listening/Speaking/Paused), consent sheet,
  mute/end, and the finalized-transcript path through the canonical chat
  stream. `Chat.tsx` `sendMessage` gained an exactly-once `onDone` linkage so
  voice turns can report their Run.
- `tests/e2e/voice-live-control.spec.ts` (+ local `voice-live.config.ts`
  lane) — Playwright contract for the plate. Playwright specs do not move the
  pytest-collected count (+0 by construction, same as #1048/#1049).

The delta is all `packages/hive-conductor/backend/tests`; no existing test
moved. The decision record is `docs/adr/ADR-121226-9f2e-voice-live-native-audio-composer-mode.md`
(Proposed — owner ratification of the graduation recommendation is
outstanding by design, not an accident of this note).
