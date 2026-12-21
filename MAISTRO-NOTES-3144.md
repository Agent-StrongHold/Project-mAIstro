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
- frontend: src/lib/chatSessions.ts (frame types + accumulator/outcome helper);
  src/lib/chatUi.ts (typed `terminal` marker on Message + shared notice);
  components/WorksurfaceComposer.tsx, pages/Chat.tsx,
  components/WorkspaceAgentDock.tsx (fold frames; only `completed` is an
  answer; failed/cancelled/pending/interrupted render their own notice and
  are excluded from outbound history); tests/chatStreamTerminal.test.ts (new,
  in package.json `test:unit`)
- docs/testing/inventory-notes/3144-chat-stream-terminal-status.md (+13 backend
  node IDs; the frontend suite runs under `node --test`, no inventory delta)

## Negative control (executed this round, both restored byte-identical)
- frontend `settleChatStream`: `acc.terminal ?? "completed"` → 3 tests RED
  (EOF-as-success, unknown-status, notice-vocabulary).
- backend `event_gen` except branch: `status = TURN_COMPLETED` +
  `content = f"Error: {type(exc).__name__}"` → RED with the exact defect
  shape `'status': 'completed', 'content': 'Error: HTTPStatusError'`.

## CI repair round (coverage gate, re-executed on the branch head)
CI's `Coverage gate (publish-set floor + diff coverage)` at `fda56a4cc` was red on
the per-file diff gate, not the 87% floor:
`services/chat_runs.py: 75.0% of 24 changed lines (need 90%); uncovered 390, 393,
396, 397, 398, 400` — the fallback branches of `canonical_turn_status` (no Run
id, no Run store, a read that raises, a row the retention window swept). Four
tests (above) now drive them: two through `GET /v1/chat/turns/{turn_id}` on the
real embedded Container, two on the projection itself.

Executed locally on `fda56a4cc` + this change (no skipped test counted):
- `coverage run --branch --source=packages/hive-conductor/backend -m pytest
  packages/hive-conductor/backend/tests --timeout=30 -q` (the `coverage-hive`
  producer's exact command): **5702 passed, 126 skipped, 0 failed** (8m22s).
- `scripts/check-diff-coverage.py coverage.xml --base origin/develop` (CI's
  exact arguments): `ok: every measured file this change touches is at or above
  90% lines / 80% branch arcs`. Per file: `services/chat_runs.py` 24/24 changed
  lines = 100% (was 75%), 12/12 branch arcs; `routes/chat.py` 97.8% lines
  (45 changed, 1 uncovered), 93.8% branch arcs.
- Negative control re-run after the repair: catch-to-success in `event_gen` →
  **3 RED** (`..._without_a_fabricated_answer`, `..._no_successful_transcript_turn`,
  `..._read_failure_never_promotes_a_failed_turn_to_success`); EOF-as-success in
  `settleChatStream` → **3 RED**. Both mutations restored byte-identical
  (`git diff --quiet` on both production files).
- `test` job's other step (`dump-hive-openapi.py` + `gen:api` + `git diff
  --exit-code` on `types.gen.ts`): no drift. `npm run test:unit`: both
  `chatStreamTerminal` suites green.

## Residual (not proven this round)
- AC3's "PG tests": no PostgreSQL leg of `test_chat_stream_terminal_status.py`
  exists. The hive conftest scrubs `DATABASE_URL`, the `container` fixture pins
  `memory://`, and no CI producer (`coverage-hive`, `test`) offers the suite a
  database, so a PG leg would be skipped in CI and cannot count as executed
  evidence. The server-side cases (provider failure, cancellation, disconnect
  before the terminal, duplicate terminal, reconnect, stale Project binding)
  are proven on the in-memory spine only. The backend handler emits no token
  deltas (the answer arrives whole), so "exception after partial token" is
  reachable only at the frontend, where `chatStreamTerminal.test.ts` pins it.
