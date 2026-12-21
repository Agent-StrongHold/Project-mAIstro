---
inventory-delta:
  packages/hive-conductor/backend/tests: +13
---
# 3144-chat-stream-terminal-status

Thirteen node IDs added to `packages/hive-conductor/backend/tests` in the new file
`test_chat_stream_terminal_status.py` (none collected before, thirteen after; no
parametrization). Nothing was removed or moved between suites, so no
compensating change is hidden in this number. Three existing files were edited
in place — `test_chat_routes.py` (21 before and after), `test_chat_run_admission.py`
(36 test functions before and after; 43 collected under parametrization) and
`test_chat_session_project_scope.py` (8 before and after) — to unpin the
catch-to-success shape (`done["content"].startswith("Error:")`) and accept the
typed terminal frame; their counts do not change.

The suite drives the real `/v1/chat/stream` route through the real
`create_container` Run store (`memory://`) with the model gateway replaced by a
recording socket that can answer or raise:

- `test_success_stream_emits_completed_terminal_frame_correlated_to_its_run` pins
  that a completed turn's `done` frame carries `status: "completed"`, its
  `run_id` and `turn_id`, agreeing with the Run row.
- `test_provider_failure_emits_failed_terminal_frame_without_a_fabricated_answer`
  and `test_provider_failure_leaves_no_successful_transcript_turn` pin that a
  provider exception settles `status: "failed"` with the failure category, an
  empty `content`, and no assistant turn in the transcript.
- `test_disconnect_before_the_terminal_frame_cancels_the_turn_and_reports_it`
  pins the client disconnect before the terminal frame: the Run is cancelled and
  the receipt says so.
- `test_in_flight_reconnect_resolves_the_same_run_and_never_admits_a_second` pins
  the reconnect with the same client `turn_id`: one `pending` frame naming the
  original `run_id`, no second Run.
- `test_completed_turn_replays_its_own_terminal_frame_not_a_new_attempt` pins
  the duplicate terminal replay.
- `test_turn_status_reports_the_canonical_run_not_just_the_ring` and
  `test_turn_status_of_an_unknown_turn_is_still_404` pin that
  `GET /v1/chat/turns/{turn_id}` reports the Run's recorded fate (and keeps the
  no-existence-oracle 404).
- `test_turn_status_of_a_run_the_retention_window_swept_keeps_the_recorded_word`
  and `test_turn_status_read_failure_never_promotes_a_failed_turn_to_success`
  pin the other two ways the canonical read can come back empty — a Run row the
  retention window already swept, and a Run store that raises on the read — on
  the real embedded Container: the receipt's own recorded status stands in, so a
  turn that failed is never promoted to a success and one that completed is not
  re-opened. (CI's diff-coverage gate found `canonical_turn_status`'s fallback
  branches at 75% of changed lines; these are that proof, driven through the
  shipped status route rather than the function alone.)
- `test_canonical_turn_status_maps_every_run_state_onto_exactly_one_turn_status`
  pins the projection total: every `RunStatus` maps, `TIMED_OUT` is a failure,
  every still-open state is `pending`, and `COMPLETED` is the only Run state that
  is a successful turn — a new Run state cannot fall through unclassified.
- `test_canonical_turn_status_without_a_run_to_read_returns_the_callers_word`
  pins the three guards (no Run id, no Run store, no container): each hands back
  the caller's recorded word unchanged, never an invented status.
- `test_terminal_frame_and_receipt_carry_the_binding_fixed_before_the_stream` pins
  the Project binding is fixed before the stream starts, so a stale Project
  event cannot rebind the terminal frame.

The frontend tests in `packages/hive-conductor/frontend/tests/chatStreamTerminal.test.ts`
run under `node --test`, which no inventory suite collects, so they carry no
delta.
