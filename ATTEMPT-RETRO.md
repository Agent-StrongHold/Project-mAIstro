## What I tried
- Froze scope to #2810 at head cf3ee4407f87 (worktree clean, base c8580af36f82 an ancestor). Read dispatch-context.json: found the full issue body this time (sources entry `repos/.../issues/2810`), resolving the prior round's "issue body UNRESOLVED".
- Re-ran every previously-failing gate first-hand: check-security-inventory.py (RC=0), check_enumerations.py ("no new enumeration gaps", RC=0), check-frontend-typed-client.py (RC=0), exact vulture gate `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (1195/1195, RC=0), pytest tests/test_http_client_sites.py + tests/test_shipped_surface_truth.py (52 passed).
- Ran wider batteries: full packages/hive-conductor/backend/tests (5467 passed, 124 skipped = 5591, matches inventory), frontend `npm run lint` (ESLint clean) and `npm run build` (tsc + vite, RC=0), `node --test tests/voice-live-transport.test.mjs` (3 passed).
- Reproduced the Quality/Acceptance-state ratchet FAIL (`design_coverage: 41.5529 falls below the floor of 46.1598`) with CI's exact command, then measured the BASE commit c8580af36f82 in a throwaway worktree: identical 41.5529 / 170 taken decisions / 87 at zero — the regression is inherited from the develop base (the branch's ADR-121226-9f2e is status: Proposed and is not a taken decision), not caused by this branch. Temp worktree removed afterward.
- Collected new browser evidence the deterministic rounds lacked: booted THIS branch's backend (uvicorn `--app-dir packages/hive-conductor/backend`, PYTHONPATH = the pytest pythonpath list, harness env incl. ALLOW_INSECURE_TRANSPORT/SESSION_COOKIE_SECURE=false, fresh throwaway sqlite) on 18110, served THIS worktree's SPA via vite dev on 8119 (temp config under gitignored node_modules), and ran the wired suite `HIVE_BASE_URL=... npx playwright test --config voice-live.config.ts` with Chromium's fake mic: **5 passed in 14.2s** (unavailable-not-fallback, consent gate, latch + partial-never-sent + canonical run_id + second-press-ends, re-latch reply containment, mute/release + rapid toggles). All child processes killed; leftover vite PID 212239 cleaned.
- No code, test, inventory or ledger edits made or needed: nothing this round failed that this lane may fix (ac-state notes banking is not an excepted ledger for this issue; the vulture ledger needs no amendment).

## What worked
- All previously-failing deterministic gates pass at final SHA cf3ee4407f87 — the three reproduced CI failures from the prior findings round are fixed in source (per-user active count at services/voice_live.py:658; barge-in sends response.cancel and calls interrupt() at voiceLiveTransport.ts:234-244).
- Real-browser e2e suite passes against this branch's real backend + fresh setup wizard (admin/pm accounts created by the suite), proving the control plate, consent sheet, latch, mute/end release and canonical-Run linkage end to end on a secure origin.
- Suite inventory (check-4.log) matches: 5591 unique identities, 0 duplicated evidence.

## What didn't
- Quality/Acceptance state: FAIL reproduced — "design_coverage: 41.5529 falls below the floor of 46.1598" — but the base commit measures the same 41.5529, so it is a develop-owned drift (likely #2878 M1 closeout pack), unfixable here without a prohibited ledger edit.
- `uv run uvicorn` from packages/hive-conductor/backend/ died: hatchling editable build error ("Dev mode installations are unsupported when any path rewrite in the `sources` option changes a prefix"); worked around with root-level `--app-dir` + PYTHONPATH.
- Host 127.0.0.1:8101 is bound by another stack (unknown creds, setup_complete) — left untouched; used 18110/8119 instead.
- AC1 real-provider walkthrough, AC2 paired device/browser reports, AC3 real-browser audio-wire privacy against a real provider, AC4 owner ratification remain UNVERIFIED — external evidence the ADR itself (lines 112-119) marks owner-required; deterministic/local runs cannot manufacture them.

## What might work next
- Owner: run the consented real-provider two-turn, barge-in, text↔voice switch, explicit-End walkthrough at final SHA cf3ee4407f87 (AC1), collecting paired device/browser task reports (AC2) and real-browser wire privacy/failure-matrix evidence (AC3); then ratify or amend ADR-121226-9f2e (AC4).
- Develop lane: repair the inherited acceptance-state regression (restore covered criteria or bank the fall with --bank with justification) — this branch cannot and should not.
- Hosted: let Gate C (canonical clean install, currently in_progress) conclude at the final SHA and compare canonical artifacts.
