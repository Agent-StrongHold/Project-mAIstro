---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
---

The Node transport suite (`packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`,
executed with `node --test`, outside the pytest inventory) adds two tests for
the headset-removal case #2810 names in its session design ("Handle … headset
removal … Never leave an orphaned mic"), which previously had no handling:
`grep -rn 'onended' voiceLiveTransport.ts VoiceLiveControls.tsx` matched only
the *playback* source's `onended`, and the Playwright fake track declared an
`onended` slot that no scenario ever fired. A capture track that ended on its
own left the plate on "Listening · Live ON" over a dead microphone.

Product change (frontend only, no backend or wire change):

- `voiceLiveTransport.ts`: the transport attaches `track.onended` to every
  capture track and reports the loss through a new optional
  `VoiceLiveTransportEvents.onCaptureEnded`; after a loss the worklet sender is
  gated (`captureEnded`) so pre-loss queued samples never cross the wire;
  `close()` detaches the handler before stopping tracks, so End is never
  mistaken for a device loss.
- `VoiceLiveControls.tsx`: `onCaptureEnded` is routed through the stable events
  memo and handled like a transport loss — explicit alert ("microphone was
  lost … Press Live to start again"), `release("disconnected")` (the existing
  terminal telemetry kind), deliberate restart only. No automatic re-capture.

Tests (both run the shipped transport via the vm harness):

- "a microphone lost on its own (headset removal) is a default stop …": one
  report, zero frames after the loss even before the handler releases, and End
  never reports a loss. Fails against the pre-fix transport with
  `expected: 1 / actual: 0` (loss never reported); passes with the fix.
- "ending a session never reports a microphone loss when the track had been
  healthy": the degenerate-path control; passes before and after.

The Playwright plate suite (`tests/e2e/voice-live-control.spec.ts`, run with
`--config voice-live.config.ts`, also outside the pytest inventory) adds one
browser scenario: a controllable fake track is ended externally mid-session;
the plate must go Off with the "microphone was lost" alert, post the terminal
`disconnected` kind (not `ended`, no DELETE), release the provider socket and
the track, and the next press must re-ask for consent. Against the pre-fix
transport and component the scenario fails with the plate still reading
"Listening · Live ON" after the loss — the orphaned-mic state itself.

Verified 2026-12-14 at the develop-synced head: `node --test` 5/5, Playwright
6/6 (Chromium), `npm run
lint`, `tsc --noEmit` (both configs), `npm run build`, accessibility floors,
API-route resolution and the keyboard-controls check all pass. The real-browser
half of this scenario (physical headset removal against a registered provider)
remains owner-walkthrough evidence, like the rest of AC3.
