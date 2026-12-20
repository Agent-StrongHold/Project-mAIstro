# #3144 implementation snapshot (frozen)

Issue: [M1-C5] Make shipped chat stream terminal status truthful and replayable from canonical Run.

## Defect (verified in code)
- `packages/hive-conductor/backend/routes/chat.py` `event_gen()`: on `execute_turn`
  raising, records receipt `failed` but emits the SAME success-shaped `done`
  frame with `content = f"Error: {type(exc).__name__}"` — transport completion
  conflated with execution success.
- UI (`WorksurfaceComposer.tsx` ~447-470, `Chat.tsx` ~578, `WorkspaceAgentDock.tsx`
  ~361): `done` frames always painted as success; EOF without terminal frame
  painted as "(no response)" success.
- Existing test `test_chat_run_admission.py::test_model_failure_on_stream_fails_the_run_and_reports_an_error`
  pins the buggy shape (`done["content"].startswith("Error:")`).

## Design decision (recorded)
- `type: "done"` stays the transport terminal frame; it now carries typed
  `status` ("completed" | "failed" | "cancelled" | "pending") + `error`
  (failure *category* only — provider detail never leaves the spine, per
  `failure_category` convention) + `turn_id`. Missing status ≠ success.
- Frame/receipt status is derived from the canonical Run row (one PK read
  after `execute_turn` returns) — status "comes from canonical terminal
  execution". Non-terminal Run → "pending". Row missing (retention-swept) →
  the route's own recorded receipt status.
- In-flight reconnect with same turn_id: never admits a second Run; emits one
  typed `status: "pending"` frame carrying the SAME run_id (AC: reconnect
  resolves same durable Run, not a new attempt by default).
- Failed terminal frames carry NO fabricated assistant content (transcript
  impact fixed); success/unrecorded answers keep their once-only content.
- UI: only `status: "completed"` (or dedup replay) paints success; failed /
  cancelled / pending / EOF-without-terminal render failure/waiting + retry,
  preserving partial content received so far.

## Files
- backend: routes/chat.py; tests/test_chat_stream_terminal_status.py (new);
  tests/test_chat_run_admission.py (unpin buggy shape)
- frontend: src/lib/chatSessions.ts (frame types + outcome helper);
  components/WorksurfaceComposer.tsx, pages/Chat.tsx,
  components/WorkspaceAgentDock.tsx; tests/chatStreamTerminal.test.ts (new);
  package.json test:unit list
- docs/testing/inventory-notes/ x2; ATTEMPT-RETRO.md

## Negative control plan
New tests written first and run RED against pre-change code (proof they fail
when catch-to-success is restored / EOF treated as success), then GREEN.
