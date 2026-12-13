# ATTEMPT-RETRO — L2810 (issue #2810, latching hands-free native audio)

## What I tried
- Verify/writer round at head `81a2be2cbc` (no code edits): re-proved the
  prior repair + merge instead of trusting them. Driver checks all pass
  (check-0..4.log: uv sync, ruff check/format, 66-test voice-live suite,
  hive-backend inventory 5590).
- Re-ran CI-exact gates first-hand: check-security-inventory; check_enumerations
  (1 tolerated baselined gap, none new); check-shipped-surface-truth;
  check-frontend-typed-client (14 raw fetch + 67 hand-typed tolerated, none
  new); check-vulture-baseline `packages/*/src --min-confidence 60 --exclude
  '*/third_party/*'` (1196==1196, unclassified 0); check-ratchet-provenance
  (all sub-ratchets OK); OpenAPI triple (dump-hive-openapi → gen:api →
  `git diff --exit-code` clean); check-frontend-accessibility;
  check-test-duplicates; full check-suite-inventory (21 suites, 41203 node
  IDs, 0 duplicates); hive frontend lint + tsc/vite build (incl.
  keyboard-controls check).
- Suites: tests/test_http_client_sites.py + tests/test_shipped_surface_truth.py
  49 passed (the 3 pre-repair FAILED are gone); test_voice_live_sessions +
  test_csp 66 passed.
- Source-verified the AC claims: routes `/v1/voice/live` (main.py:471); consent
  sheet names provider/destination/retention/transcript-policy/metering
  (VoiceLiveControls.tsx:474-501); single-active latch `_ACTIVE_BY_CHAT`
  (voice_live.py:226/:482); shared_client + configure_outbound_policy
  (:188/:359); per-user `active` (usage_report voice_live.py:611-669);
  barge-in speech_started → interrupt() → response.cancel
  (voiceLiveTransport.ts:237-243/:313); no localStorage/sessionStorage/cookie
  anywhere in the voice-live frontend (reload → Off); aria-pressed latch
  (:427).
- Investigated the acceptance-state ratchet: `--ratchet` alone now REFUSES
  ("59 note(s) were banked with --run-tests"); CI push-path
  `--run-tests --ratchet` fails locally: design_coverage 41.5529 < 46.1598.

## What worked
- Every CI-relevant gate that can run here passes first-hand at this head;
  tree clean; `8a5142de9c..81a2be2cbc` delta is ATTEMPT-RETRO.md only.
- The ac-state failure is PROVEN not branch-caused: measured develop
  d1564fe1e2 in this same environment (git-archive snapshot, fresh uv venv,
  8-minute run) — identical report (41.5529 < 46.1598; same 234 specs / 1073
  criteria / 772 markers / 170 taken decisions) and quality/ac-state.json
  byte-identical except the excluded Proposed-ADR rows and a +1 passing-tier
  flip. Branch corpus delta vs develop is additions only (Proposed ADR —
  `design_coverage()` skips non-taken statuses; inventory notes; shipped-
  surface rows; 1 enumeration exemption). CI (full services) stays the
  authority for that gate.
- Vulture repair clause confirmed N/A: CI-exact gate passes;
  `quality/vulture-baseline.json` untouched.

## What didn't
- The prior retro's "check-ac-state.py --ratchet RC=0" is not reproducible:
  the gate demands --run-tests mode (RC=1 without it), and locally
  `--run-tests --ratchet` fails on the stale 46.1598 floor for BOTH develop
  and this branch — environment artifact here (service-dependent AC tests
  cannot all pass against the shared running stack), not branch drift.
- AC1–AC3 real-provider/real-browser walkthroughs and AC4 owner ratification
  remain UNVERIFIED from this seat — owner-run items per ADR-121226-9f2e's
  own evidence table.
- Full hive-backend (5468) + root (7216) batteries not re-run this round
  (only the `-m ac` subset inside the ac-state run + targeted suites); zero
  code delta since the fully-validated merged head `8a5142de9c`.

## What might work next
- Re-run the merge queue so Gate C evaluates head `81a2be2cbc` (the assigned
  previous block; Gate C was still in_progress).
- Owner: ratify ADR-121226-9f2e and run the AC1–AC3 real-provider/
  real-browser walkthroughs per the ADR's evidence table — the only open
  acceptance items.
- If the queue's Quality/Acceptance-state job fails on design_coverage
  < 46.1598, compare develop's own queue run first: this branch measures
  identically to develop, so a fall is develop-side/stale-floor, fixed by
  restore-or-bank on develop — not by edits here.
