# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Verification/writer round at head `edbb1b709e` (zero code delta vs the
  fully-validated merged head `8a5142de9c`): re-proved every gate first-hand
  instead of trusting the prior retro.
- Driver checks (check-0..4.log): uv sync, ruff check, ruff format, 66-test
  voice-live/CSP suite, hive-backend suite inventory 5590 — all pass.
- Re-ran the gates named in the prior findings: check-security-inventory
  RC=0; check_enumerations RC=0 (1 tolerated baselined gap, none new);
  check-frontend-typed-client RC=0 (14 raw fetch + 67 hand-typed tolerated,
  none new); CI-exact check-vulture-baseline `packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` RC=0 (1196==1196,
  unclassified 0, baseline untouched); check-shipped-surface-truth RC=0.
- pytest tests/test_http_client_sites.py tests/test_shipped_surface_truth.py
  → 49 passed (correct path is repo-root tests/, not packages/hive-conductor/
  backend/tests/ as the old finding said).
- OpenAPI triple: fresh dump-hive-openapi.py (304 paths, 176 schemas) is
  semantically identical to committed frontend/openapi.json; types.gen.ts
  byte-identical to HEAD.
- Source-verified AC evidence (first-hand this round): router mounted
  `/v1/voice/live` (main.py:471); pooled httpx seam shared_client + 
  configure_outbound_policy (voice_live.py:188/:359); latch `_ACTIVE_BY_CHAT`
  (:226/:482); per-user `active` count (:658, not deployment-wide);
  usage_report AC2 distributions + failures (:611-669); consent sheet names
  provider/destination/retention/transcript-policy/metering/active-Project
  (VoiceLiveControls.tsx:481-501); aria-pressed latch (:427); no
  localStorage/sessionStorage/cookie in any voice-live frontend file (grep
  clean → never auto-enables on reload); barge-in speech_started → interrupt()
  → response.cancel (voiceLiveTransport.ts:237-243/:308-313); mute = 
  track.enabled=false (:302-304), end = tracks stop + both AudioContexts
  closed + ws closed (:381-392); 31 backend tests map AC1–AC3 semantics;
  ADR-121226-9f2e registered in ADR-INDEX.md:245 with the 3 inventory notes'
  `inventory-delta:` front-matter intact.

## What worked
- Every locally-runnable gate passes first-hand at this head; tree clean.
- All six prior findings are confirmed fixed in the current head (no new
  typed-client debt, no new enumeration gaps, vulture ledger untouched,
  per-user count, pooled client, barge-in cancel implemented).
- OpenAPI/generated-types consistency proven fresh this round.

## What didn't
- Nothing failed this round. Standing environment fact (prior round, 8-min
  develop comparison): check-ac-state `--run-tests --ratchet` fails locally
  on the stale 46.1598 design_coverage floor for develop AND this branch
  identically — service-dependent AC tests cannot all pass here; CI full
  stack remains the authority for that gate. Not branch-caused.

## What might work next
- Operator: let Gate C finish evaluating head `edbb1b709e` in the merge
  queue (it was in_progress at dispatch; no push allowed from this seat).
- Owner: ratify ADR-121226-9f2e (status: Proposed) and run the AC1/AC4
  real-provider + real-browser walkthroughs per the ADR's evidence table —
  the only acceptance items no writer seat can execute. If the queue's
  Quality/Acceptance-state job fails on design_coverage, compare develop's
  own queue run first: this branch measures identically to develop.
