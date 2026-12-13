---
inventory-delta:
  packages/hive-conductor/backend/tests: +3
---
# 2810-live-voice-active-count-delta

CI-repair round for #2810 (latching hands-free live voice), on top of the +4
recorded in `2810-live-voice-repair-delta.md`. Three node IDs, two behaviours,
no existing test moved:

- `tests/test_voice_live_sessions.py` +1 —
  `test_the_active_count_is_this_caller_s_not_the_deployments`: the AC2
  report's `active` counter answers this caller's latched sessions, not the
  deployment-wide `len(_LIVE)` (which leaked other users' session activity
  into every caller's telemetry read-back). Shown failing against the pre-fix
  `services/voice_live.py` (deployment-wide count reported `active == 2` for
  each of two users holding one session each), then passing after the fix.
- `tests/test_csp.py` +2 —
  `test_an_endpoint_with_an_explicit_port_widens_to_that_origin` and
  `test_an_endpoint_that_is_not_a_stream_origin_admits_nothing`: the two
  previously uncovered branches of `_live_voice_connect_origins` — an endpoint
  that names an explicit port widens `connect-src` to exactly that origin
  (port included), and a misconfigured endpoint (scheme this mode does not
  speak, or no host) widens by nothing. Closed the per-file diff-coverage
  floor gap the branch's own `security_headers.py` change left open.

The delta is all `packages/hive-conductor/backend/tests`; no other suite
moves.
