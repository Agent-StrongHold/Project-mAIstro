# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Salvaged the prior run's uncommitted work (backed up first to
  `../incoming-2810-uncommitted.patch`): CSP `connect-src` widening for the
  configured provider endpoint, per-issuance credential re-resolution, stale-
  session sweep, frontend race fixes (start-epoch cancel, deferred onDone), and
  a late-arriving canonical-voice-binding layer (`speakReply`) that landed
  mid-session in three frontend files (treated as salvage, verified, kept).
- Fixed the broken salvage edit: `voice_live.py` `set_api_key` had been
  inserted into `__init__`'s tail (F821×3) and `resolve_secret` was unimported
  (F821) — restored `__init__`, added function-level import; fixed test import
  order; `ruff format` for `csp_policy.py`; a11y floor fix `index.css` 11px→
  `var(--text-floor)`; committed regenerated `types.gen.ts` (OpenAPI gate).
- Added 4 regression tests (2 voice-live: stale-sweep-after-reload with fake
  clock, credential rotation/removal without restart; 2 CSP: configured origin
  in `connect-src`, unconfigured admits nothing) — each shown FAILING against
  pre-fix code, then passing. Recorded delta in
  `docs/testing/inventory-notes/2810-live-voice-repair-delta.md` (+4).
- Ran the full compose e2e suite locally (project `hive-2810-e2e`, port
  override via /tmp override file because host 8101 is taken): first run
  failed the voice spec with `navigator.mediaDevices` undefined.

## What worked
- Backend: `pytest packages/hive-conductor/backend/tests` 5366 passed/120
  skipped; `ruff check .` + `ruff format --check .` clean; vulture gate at CI
  exact argv rc=0 (1196==1196 scan-exact, no amendment needed); suite
  inventory ok (21 suites, scoped +4 delta recorded); contract markers OK.
- Frontend: a11y floors, lint+keyboard, tsc+vite build all green; OpenAPI
  types diff clean after committing regeneration.
- E2e compose: **270 passed, exit 0** after fixes (1 flaky dag-builder spec
  passed on retry, environmental). All 4 voice-live specs pass in 0.7–1.4s.

## What didn't
- The voice spec could never pass in the compose lane as written: the harness
  serves the SPA on `http://hive:8101` (insecure origin) where
  `getUserMedia`/AudioWorklet don't exist, and Chromium (verified) ignores
  `--unsafely-treat-insecure-origin-as-secure`. Trace debugging revealed a
  second latent bug: my first shim missed `AudioContext.close()`, so
  `release()` threw `this.captureCtx?.close is not a function` and End was
  swallowed. The spec's mock also predated the canonical-voice contract
  (provider-native reply audio is now cancelled; only self-initiated
  `response.created` unlocks audio).

## What might work next
- Owner ratification of ADR-121226-9f2e + a real-provider walkthrough
  (`VOICE_LIVE_PROVIDER=openai-realtime` + base URL/model/key) remain the
  open AC1–AC3 acceptance items — need a human with mic/browser and provider
  credentials; no code path can fake them.
- Gate C (canonical clean install) failure was a provider-side agent error
  (gemini thought_signature), not a code failure; re-run should clear.
- Consider surfacing "insecure origin" in the consent sheet (startCapture now
  throws the honest message; the plate shows it as an alert already).
