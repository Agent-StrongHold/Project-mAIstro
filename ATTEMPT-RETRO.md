## What I tried
- Scoped the repair to #2810 at `3f14c0c3978e`. Compared the captured issue criteria, driver check-0 through check-4 logs, accepted turn-identity ADR-083026-5fab and proposed ADR-121226-9f2e against the transport, control plate and adjacent tests.
- Drove the first utterance and a later barge-in through the shipped `voiceLiveTransport.ts` using the WebSocket boundary in `voice-live-transport.test.mjs`; observed outgoing frames before changing the transport.
- Guarded cancellation by the active reply window without changing local playback stop, pending-response suppression or canonical Run admission. Added `docs/testing/inventory-notes/2810-first-utterance-cancel.md`.

## What worked
- After the fix `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs` passed 6/6. First speech sends no cancel; later speech cancels an active readback once. Frontend `tsc --noEmit` passed.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -q -x`: 66 passed. `uv run ruff check .`, `uv run ruff format --check .`, `git diff --check` passed.
- Exact requested vulture scan: 1195 reviewed identities matched 1195 findings, zero unclassified; no ledger amendment justified. Gate C proof-entrypoint help passed, not an install test.

## What didn't
- Before the fix the new regression failed: `AssertionError [ERR_ASSERTION]: no response exists on the first utterance` (`1 !== 0`). An unnecessary cancel is unsafe on a provider that rejects cancellation without a response: the plate releases the session on provider errors.
- `VoiceLiveControls.tsx:185` records elapsed time since reply start as interruption latency; that is not speech-to-playback-stop latency. No paired device/browser measurements established AC2.
- No real-provider walkthrough, physical privacy/failure matrix or owner ratification verified. The readback transport describes itself as `You are a text-to-speech relay.`; deterministic tests do not prove native duplex graduation.
- No faithful hosted Gate C result established for this candidate. The supplied `in_progress` status is not a failure diagnostic; the clean-start workflow deletes local install state and tears down volumes. Did not run destructive steps in this worktree.

## What might work next
- Measure interruption latency from speech detection to actual playback stop, label the measurement boundary, and validate the report against paired device/browser scenarios.
- Have the owner reconcile canonical readback with native-duplex requirements, exercise AC1/AC3 on consented hardware, and review the #2809 comparison with measured costs. Run Gate C on a disposable clean runner at the reviewed SHA.
