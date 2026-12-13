# Attempt retro — issue #2810 verification round 2

## What I tried
- Read driver check-0..4 logs (all green: sync, ruff, format, 66 pytest, 5590-id inventory) and the issue/ADR-121226-9f2e from dispatch-context.json.
- Independently re-ran every previously-failing gate with CI's exact argv at fe45d21650: check-vulture-baseline.py (packages/*/src --min-confidence 60 --exclude '*/third_party/*'), check_enumerations.py, check-frontend-typed-client.py, check-security-inventory.py — all RC=0.
- Re-ran acceptance tests: 118 pytest (test_voice_live_sessions.py, test_csp.py, tests/test_http_client_sites.py, tests/test_shipped_surface_truth.py), node --test voice-live-transport.test.mjs 3/3, Playwright voice-live.config.ts lane 5/5 (backend uvicorn on 8101 attempt, standing deployment answered).
- Merged origin/develop (f757e65f2f, dep bumps only) → 0b3760ce57, clean; re-ran everything post-merge incl. npm ci in frontend and a cold Playwright lane: all green; suite-inventory and check-ac-state also green.
- Confirmed prior findings fixed in code: per-user active count (services/voice_live.py:658), speech_started→interrupt()→response.cancel (voiceLiveTransport.ts:238/:244/:329).

## What worked
- Every worker-executable acceptance check passes first-hand at merge head 0b3760ce57; vulture 1196/1196 now measured against the new develop base (no ledger amendment needed — gate passes, so none made).
- Develop sync merged without conflict; dep-bump-only overlap meant no voice-live regressions; Playwright lane re-proven after the @vitejs/plugin-react bump.

## What didn't
- `../../.venv/bin/python -m uvicorn ...` from packages/hive-conductor/backend — wrong relative depth (venv is at worktree root); the standing fleet-deploy container on 8101 answered instead, so Playwright's non-intercepted requests (login) hit a backend without this branch's voice_live.py. Frontend-under-test was still this worktree's Vite build; backend authority stays covered by the pytest suite.
- AC1/AC2/AC4 and real-provider AC3 wire evidence cannot be produced by a worker: no consented provider registration, paired-device report collection or owner ratification is reachable from this lane (same as all three prior attempts).

## What might work next
- Owner: register a consented native provider (deployment settings), demonstrate two hands-free turns, natural barge-in, text↔voice switch, explicit end; collect paired device/browser task reports and the AC3 failure matrix on the final merge SHA; ratify ADR-121226-9f2e (flip Proposed→Accepted) before default availability.
- For a fully worktree-local Playwright run: free port 8101 or make the vite proxy target env-overridable (tiny upstreamable change), then run `npx playwright test --config voice-live.config.ts` against this worktree's uvicorn.
