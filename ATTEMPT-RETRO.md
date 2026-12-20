## What I tried
- Scoped the repair to #2810 at `d4f4ff06a266`, inspected the issue criteria, proposed ADR-121226-9f2e, transport implementation and supplied `check-0.log` through `check-4.log`.
- Ran the assigned vulture exact-identity command, both repository Ruff gates, the backend voice-session and CSP tests, and the Node voice transport tests. Changed only this retrospective.

## What worked
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1256 reviewed identities matched 1256 findings; no ledger amendment warranted.
- `uv run ruff check .` and `uv run ruff format --check .` passed. `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 68 passed. `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`: 7 passed. Driver suite inventory matched 5849 backend tests.

## What didn't
- `voiceLiveTransport.ts:265-266` forwards finalized text; lines 22–30 describe suppressing unsolicited provider replies and reading back canonical output. Passing transport tests do not demonstrate native provider turn semantics or equivalent authorized artifacts on real tasks.
- ADR-121226-9f2e:116–119: “Real-provider walkthrough still required”, “Paired device/browser scenario reports not yet collected”, “Real-browser audio-privacy verification still required”, and “Owner ratification outstanding”. No real audio session or owner walkthrough was run here.
- Dispatch named Gate C `in_progress`, not a failed install step; hosted completion on this SHA was not verified. Did not run destructive clean-install teardown against the shared Docker host.

## What might work next
- Have the owner resolve the native duplex/read-back distinction, then demonstrate two consented hands-free turns, interruption, mode switches, matching authorized artifacts and explicit end against a registered provider.
- Collect paired task/device/browser reports and wire-level mute/end, background, revocation, and late-completion evidence. Review graduation against #2809 before changing defaults. Verify Gate C on the candidate SHA in a disposable runner.
