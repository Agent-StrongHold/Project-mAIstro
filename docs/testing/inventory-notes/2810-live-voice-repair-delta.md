---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
---
# 2810-live-voice-repair-delta

Repair-round delta for #2810 (latching hands-free live voice), on top of the
+34 recorded in `2810-voice-live-native-audio.md`. Four node IDs, two
behaviours, no existing test moved:

- `tests/test_voice_live_sessions.py` +2 —
  `test_a_reload_sweeps_a_stale_reservation_instead_of_409_forever` (the next
  start sweeps a stale chat reservation that no access ever touches once it is
  past its idle deadline, while a live reservation still answers 409) and
  `test_a_rotated_or_removed_credential_takes_effect_without_a_restart`
  (`registered_provider` re-resolves `VOICE_LIVE_PROVIDER_API_KEY` per call,
  so a vault rotation reaches the next minted session and a removal closes the
  mode without a process restart — SPEC-003). Both were shown failing against
  the pre-fix `services/voice_live.py`, then passing after the fix.
- `tests/test_csp.py` +2 —
  `test_a_configured_live_voice_provider_is_admitted_to_connect_src` and
  `test_an_unconfigured_deployment_admits_nothing_extra`: the browser opens
  the realtime WebSocket straight to the configured provider endpoint, so
  `connect-src` admits exactly that origin when `voice_live_provider_endpoint`
  is set and nothing extra when it is not.

The delta is all `packages/hive-conductor/backend/tests`; the Playwright
e2e lane does not move the pytest-collected count (+0 by construction).
