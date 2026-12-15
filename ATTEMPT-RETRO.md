## What I tried
- Scoped #2810 to assigned HEAD `6ca72a8e65ed`; inspected supplied check-0..4 logs, captured issue AC1–AC4, proposed native-audio ADR and accepted turn-identity/containment ADRs.
- Corrected `frontend/src/lib/voiceLiveTransport.ts` and `components/VoiceLiveControls.tsx`: interruption telemetry now measures provider speech-event receipt through local Web Audio stop requests, not elapsed reply age.
- Updated `backend/services/voice_live.py` report export to retain the measurement boundary, marking legacy samples unspecified; updated backend, Node transport and browser tests and added inventory note `2810-interruption-measurement.md`.
- Preserved prior checkpoint history in `REPAIR-2810-NOTES.md`; no ledger/grant edits or execution/authorization changes.

## What worked
- Exact requested vulture scan passed twice: 1195 reviewed identities / 1195 findings; unclassified 0. No amendment justified.
- Node transport tests passed 7/7 after fix; fake clock proves two 3ms stop requests yield 6ms even for a 5-second-old reply, with no sample when no playback exists.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed. Prior-finding root regressions: 52 passed.
- `npx --no-install playwright test --config voice-live.config.ts` from `packages/hive-conductor/tests/e2e`: 6 passed using this worktree's Vite SPA and intercepted voice/chat/provider boundaries.
- TypeScript, npm lint/keyboard, ruff check/format, security inventory, enumerations, frontend typed-client, backend suite inventory (5591 identities) and diff whitespace checks passed.

## What didn't
- Pre-fix regression: `AssertionError [ERR_ASSERTION]: two stop requests take 6ms, regardless of the 5s-old reply` / `undefined !== 6`.
- Initial format check: `1 file would be reformatted`; corrected wrapping, rerun passed.
- Initial guessed containment ADR path: `ENOENT: no such file or directory`; resolved existing path with find and read it.
- Initial checkpoint write replaced existing notes; diff review caught it, and the complete HEAD history was preserved with this round appended.
- Browser harness logged `Project not found` for its synthetic workspace; all six tests passed, but provider interception cannot establish hardware privacy or real native-duplex behavior.
- `git merge-base --is-ancestor 330ca84812cf0ec04d6b28044772de45d4030ffd HEAD` exited 1: assigned develop base is not an ancestor. No speculative merge performed.
- AC1–AC4 remain UNVERIFIED as a whole: no real-provider owner walkthrough, paired device/browser measurements, full physical privacy/failure matrix or owner ratification. Supplied Gate C `in_progress` is not completion evidence.

## What might work next
- Owner/architect reconcile native-duplex graduation with canonical transcript admission/readback; transport still instructs provider `You are a text-to-speech relay.`
- Collect consented real-provider final-SHA AC1/AC3 walkthroughs, paired #2809 task/cost reports and acoustic interruption measurements; distinguish them from the new local stop-request metric.
- Supervisor sync with the supplied develop base and revalidate; obtain hosted Gate C completion on a disposable runner, without destructive install cleanup in this worktree.
