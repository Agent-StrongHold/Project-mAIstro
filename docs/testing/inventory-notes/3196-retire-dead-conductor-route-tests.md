---
inventory-delta:
  packages/hive-conductor/backend/tests: -139
---
# 3196-retire-dead-conductor-route-tests

One hundred thirty-nine node IDs left `packages/hive-conductor/backend/tests`,
and every one of them was a test of a route module this branch had already
deleted: e4b7f01d5 removed the six dead-weight Conductor routers
(`voice`, `missions`, `work_items`, `topology`, `dashboard_layout`,
`messages`) plus `services/voice_identity.py`, and the tests naming those
modules were left behind pointing at surfaces that no longer exist.

That left the suite unrunnable, not merely red: three files still imported
`from routes import chat, voice` and died at collection
(`test_voice_intent_contract.py`, `test_chat_voice_gates.py`,
`test_m0_tool_containment.py`), so every coverage job that runs the hive
backend aborted with `3 errors during collection` — which also masked 93
runtime failures in fifteen more files that drive the deleted routes over
HTTP (404s where 200s were asserted, `ModuleNotFoundError: routes.missions`,
`routes.dashboard_layout`).

What was removed, by disposition:

- **Retired whole** (nothing in them survived the surface):
  `test_voice_intent_contract.py` (8 node IDs, the deleted route's response
  contract), `test_voice_auth.py` (16, the `/v1/voice/` device-credential gate
  and its deleted `services/voice_identity.py`), `test_dashboard_layout.py`
  (9, the `/v1/dashboard/*` routes), `test_request_correlation_boundary.py`
  (4, the request-id chain whose Hive-side entry was `POST /v1/tasks`),
  `test_work_items_routes.py` (10, `/v1/work-items/*` — five failing on the
  404s, five passing vacuously on refusal assertions a 404 satisfies).
- **Stripped of dead legs, live half kept**: the three voice-importing files
  (kept their chat/tool-loop coverage), `test_workspace_scoped_submission.py`
  (kept the backend-level workspace-scope tests), `test_mission_controls.py`
  (kept the engine `supports_clear` capability tests),
  `test_dashboard_layout_durability.py` (kept the 25 service-level durability
  tests — the layout store, presets and revision contract live in
  `services.dashboard_layouts`, which was never deleted), `test_platform.py`,
  `test_api.py`, `test_topology_compare.py`, `test_auth_routes.py`,
  `test_fresh_install_security_truthfulness.py`, `test_auth_middleware.py`,
  `test_session_idle_policy.py`, `test_oauth_product_wiring.py`,
  `test_production_workspace_scope.py`, `test_pm_poc_execution_truthfulness.py`,
  `test_task_acceptance_policy_2315.py`, `test_dashboard_metrics.py` (one
  dead route test each; the `/v1/tasks` probe route in the auth-session tests
  moved to `/v1/agents`, which still exists).

No test was ported to a live route that it did not already drive: the
invariants the dead legs pinned — conversation-only model turns, the shared
`admit_turn` ceiling, request-id correlation onto canonical Runs — are each
still pinned by the chat-path tests that remain in these same files, and the
ac-marked coverage of SPEC-082926-3b80's five criteria survives on the kept
service-level tests. The two documents whose front matter named the retired
files were updated alongside: ADR-082826-51b9 (voice) is Deprecated with its
module anchors and test citations cleared, and ADR/SPEC-082926-3b80 now cite
`test_dashboard_layout_durability.py`.

After the change the suite collects clean and passes in full: 5563 passed,
126 skipped, 0 failed (the 3 collection errors and 93 masked failures gone).
No suite other than this one moved a count.
