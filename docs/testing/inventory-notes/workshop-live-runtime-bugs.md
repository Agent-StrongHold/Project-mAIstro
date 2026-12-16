---
inventory-delta:
  packages/hive-conductor/backend/tests: +6
---
# workshop-live-runtime-bugs

Added 6 regression tests in `packages/hive-conductor/backend/tests` covering three live Workshop runtime bugs:

- `test_backlog_routes.py` (+1): `test_backlog_create_and_block_write_async_core_audit_without_loop_deadlock` — verifies `POST /v1/backlog` and `POST /v1/backlog/{id}/block` await async core audit writes without the 10-second event-loop deadlock.
- `test_audit_convergence.py` (+2): `test_write_core_audit_sync_from_running_loop_does_not_deadlock` and `test_write_core_audit_sync_from_worker_thread_blocks_until_persisted` — verifies `write_core_audit_sync` guards against self-deadlocking on the active loop thread while preserving synchronous persistence from worker threads.
- `test_csp.py` (+2): `test_vite_config_disables_font_inlining` and `test_the_built_css_has_no_data_uri_fonts` — verifies Vite disables base64 font inlining so `font-src 'self'` is never violated by `data:font/woff2` URIs.
- `test_workspace_learned_landing.py` (+1): `test_landing_suggestion_banner_is_event_driven_and_gates_profile_fetch` — verifies `LandingSuggestionBanner` uses `LANDING_UI_STATE_EVENT` instead of a 2-second `setInterval` poll and gates `GET /v1/profile` on local streak eligibility.
