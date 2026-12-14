# #459: locked #463 fixtures versus live product surfaces

Investigation at develop `fb5ff64db2`. This is a source-level inventory, not a claim that all legacy scenarios have been executed against current code. The manifest requires all 15 scenario keys (`tests/cross_product_parity/test_cross_product_parity.py:1117`), not just one observation per product. No fixture, aggregate contract, or observation has been changed.

The owner identifies canonical Run inspection as the intended product, whereas the locked Conductor fixture characterizes a different, legacy task API. Importantly, the latter is **still shipped**, not proven retired: the task and websocket routers are mounted (`packages/hive-conductor/backend/main.py:422`, `:470`). Its existence does not make it the canonical inspection seam. The existing real parity scenario reads canonical detail and evidence (`tests/cross_product_parity/test_cross_product_parity.py:353`) and verifies reopen (`:375`–`:445`); none of the three task fixture scenarios describes that behavior. Renaming the manifest key cannot change those expectations without changing the locked oracle.

## All 15 fixture scenarios

Paths below are relative to `tests/golden_baselines/fixtures/v1/`. “Shipped” denotes the cited implementation surface exists; it does not prove the complete fixture assertion remains true in every deployment. Exact fixture inputs, literal expected values and provenance remain in the linked JSON.

| Product / fixture / scenario | Concrete fixture assertion | Develop surface and qualification |
|---|---|---|
| builders / `builders.json` / `artifact_handoff_preserves_identity` | Next request has artifact `artifact-spec-1`, runtime `v1`, stage `tests_written`, worker `mason`, same run id. | Shipped orchestrator stores result artifacts and builds request with them and runtime context (`packages/maistro-core/src/maistro/builders/orchestrator.py:147`, `:173`, `:185`). |
| builders / `builders.json` / `failed_stage_terminalizes` | Failed status and stage, `runtime_failed` event, message `tests failed`, same run id. | Shipped `apply_result` constructs event and terminalizes failed results (`packages/maistro-core/src/maistro/builders/orchestrator.py:161`–`:183`). |
| builders / `builders.json` / `retry_keeps_logical_run` | Same run, `implementation_started`, Mason, retry count 1, `retry_scheduled`, and after-request runtime `v1`. | Shipped `schedule_retry` updates existing run and `build_request` preserves identity/context (`packages/maistro-core/src/maistro/builders/orchestrator.py:264`, `:147`). |
| builders / `builders.json` / `revision_returns_to_implementation_same_run` | Same run returns to `implementation_started`/Mason, running, with `stage_advanced`. | Shipped transition mechanism mutates existing run, status and event (`packages/maistro-core/src/maistro/builders/orchestrator.py:190`–`:222`); allowed transitions are at `:26`. |
| conductor / `conductor.json` / `task_submission_preserves_public_identity` | Response id `abc123def456`, status `pending`, dispatched workspace null. | Legacy task surface shipped: mission submission forwards `workspace_id` and returns the task projection (`packages/hive-conductor/backend/routes/missions.py:171`–`:195`). Not a canonical inspection assertion. |
| conductor / `conductor.json` / `task_status_projection_is_stable` | Queued→pending; planning/coding/reviewing/testing→running; completed→completed; failed/cancelled→failed. | Legacy status map shipped (`packages/hive-conductor/backend/adapters/task_backend.py:36`–`:44`, `:74`); not canonical Run status. |
| conductor / `conductor.json` / `task_stream_terminates_after_completion` | Running then completed; final step `done`, progress `1.0`. | Legacy task websocket shipped and stops on completed/failed (`packages/hive-conductor/backend/routes/ws.py:87`–`:108`); adapter projects status and progress (`packages/hive-conductor/backend/adapters/task_backend.py:225`–`:235`). Exact supplied event contents depend on producer. |
| evolve / `evolve.json` / `service_refuses_access_before_start` | `RuntimeError` with exact message `not started`. | Refusal surface shipped, but exact fixture literal drifted: `EvolutionServiceNotStarted("EvolutionService not started")` (`packages/hive-conductor/backend/services/evolution.py:204`, `:235`–`:238`). |
| evolve / `evolve.json` / `cycle_error_is_visible_and_loop_survives` | `loop_continued` true and `status.last_error` exactly `synthetic cycle error`. | Conditional cadence loop and error projection shipped (`packages/hive-conductor/backend/services/evolution.py:1032`–`:1070`, `:1496`), but startup now requires authority and availability, and public error sanitization (`:49`) means exact text requires verification. |
| evolve / `evolve.json` / `successful_cycle_increments_count` | Cycle count becomes 1 and population passed into cycle. | Shipped canonical cycle receives population and increments on completed Run (`packages/hive-conductor/backend/services/evolution.py:1145`–`:1168`); execution is gated by authority and availability. |
| evolve / `evolve.json` / `status_projects_domain_state` | Count 7, last error `prev error`, population size 4, tournament matches 10. | Shipped domain projection (`packages/hive-conductor/backend/services/evolution.py:1481`–`:1499`); exact values depend on injected domain state and search mode. |
| schedules / `schedules.json` / `late_occurrence_is_catchup` | Noon occurrence is catchup at 12:05. | Shipped canonical engine classifies occurrence against fresh boundary (`packages/maistro-core/src/maistro/scheduling/engine.py:399`–`:409`); subject to catchup window/configuration. |
| schedules / `schedules.json` / `on_time_occurrence_is_not_catchup` | Noon occurrence is not catchup at 12:00:30. | Same shipped canonical engine (`packages/maistro-core/src/maistro/scheduling/engine.py:399`–`:409`); exact threshold must be exercised. |
| schedules / `schedules.json` / `overlap_skip_does_not_stack` | No new fire with in-flight work under SKIP. | Shipped overlap handling skips eligible occurrences (`packages/maistro-core/src/maistro/scheduling/engine.py:297`–`:331`); canonical runner checks active Run (`packages/hive-conductor/backend/services/scheduler.py:1022`). |
| schedules / `schedules.json` / `fire_produces_canonical_run_and_provenance` | Schedule Run provenance includes admission source, schedule id and noon occurrence; audit has `schedule_run`, `sched-prov`, completed, template version 1 and run id. | Canonical admission audit is shipped (`packages/hive-conductor/backend/services/scheduler.py:1042`–`:1081`); provenance is owned by canonical admitter. Audit status is read at admission, not necessarily completed: exact legacy assertion needs execution, not assumption. |

## Schedule fixture versus requested live tick/restart

The first two fixture rows pin catchup classification, the third overlap refusal, the fourth an audit and provenance payload. None pins cursor advancement, no duplicate after restart, stale projection repair, or inspection identity. Those are independently exercised by the existing configured scheduler scenario: it creates a real schedule and template, starts the scheduler, checks canonical Run and cursor (`tests/cross_product_parity/test_cross_product_parity.py:267`–`:325`), then reopens the SQLite spine and checks one Run and durable cursor (`:375`–`:423`). The canonical scheduler projects the cursor (`packages/hive-conductor/backend/services/scheduler.py:1025`–`:1040`) and emits admission audit (`:1042`–`:1081`). A projection from that path cannot honestly be asserted to satisfy all four different legacy scenarios without executing each and retaining its real fields.

## PR #2833 Builders matcher

PR head `b78edbc90c833acfa5ab3c2f33ad6482a89a6052` does **not** bypass the #463 matcher for its one Builders retry observation. Its capture scenario invokes `BuildersOrchestrator` and `BuildersRuntime` with a deterministic failing provider and calls `schedule_retry` (`test_cross_product_parity.py` at that head, lines 1195–1279). Its validator calls `assert_matches_golden("builders", "retry_keeps_logical_run", fresh)` before comparing to the record (same file, lines 1283–1295). At that head, `harness.py:741`–`:769` loads `fixtures/v1/builders.json`, selects that scenario and invokes `tests.golden_baselines.contract.assert_observation_matches`; the latter evaluates the locked expectation (`tests/golden_baselines/contract.py:181`–`:188`). The exact retry fields are still described by shipped Builders source cited above. This proves only that one Builders scenario, not all 15, and does not resolve the Conductor/inspection semantic mismatch.

## v1 Builders fixture: all four scenarios were pre-cutover orchestrator internals

The v1 #2833 Builders capture exercised `BuildersOrchestrator`, which has no
production callers; v2 captures must use `BuilderPipeline.execute()` through
`CanonicalGraphPipelineExecutor` instead. PR #2883 supersedes #2833's capture
path. `RuntimeDispatcher.run` drops `RunResult.artifacts` and passes the output
summary forward (`pipeline.py:482–499`); whether artifact references should flow
through that dispatcher is a product question, not a parity fix. The actual
pipeline puts stage output in the run context for the next stage
(`graph_executor.py:365–388`), and the canonical Attempt also records the output.

### v1 retry_keeps_logical_run: retired in v2

Converged Builders stage policies set `max_attempts: 1`
(`graph_executor.py:509,557,669`): a stage failure exhausts immediately and
terminalizes its canonical Run. Retry moved to the lane level (`attempt_retro`).
The successor `failed_stage_keeps_logical_run_identity` captures the canonical
Run, failed NodeRun and single Attempt; restoring stage retry would be a product
decision, not a parity gap. Gate-driven revision is separate: it routes back to
an earlier stage under the same canonical Run (`graph_executor.py:285–314,535–541`).

## Scheduler admission status drift

The v1 `fire_produces_canonical_run_and_provenance` fixture asserted
`audit.status == completed`, but canonical admission writes `queued` before the
Run is executed (`scheduler.py:1042–1081`). The original v1 inputs (`s-prov`,
`sched-prov`, 12:00 occurrence, late catch-up) were driven through the real
scheduler in the v2 observation capture; the terminal `completed` status is a
later Run state, not the admission audit status.
