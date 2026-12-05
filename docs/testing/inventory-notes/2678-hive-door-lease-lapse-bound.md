---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---
# 2678-hive-door-lease-lapse-bound

Issue #2678's typed `ExecutionLeaseLapsed` stop reaches one more product door:
Hive's `services/chat_runs.execute_turn`. Without its own branch, the lapse
fell into the generic nets below it — the ordinary-exception handler closing
the Run FAILED, or the dispatch's cancellation closing it CANCELLED —
terminalizing work recovery must own, because the heartbeat leaves the Attempt
active on its lapsed lease for the reclaimer (ADR-082526-b36a), which settles
it CANCELLED + RECOVERED.

`packages/hive-conductor/backend/tests` +1, in `test_chat_run_admission.py`:

- `test_a_lease_lapse_stop_travels_typed_and_leaves_the_runs_truth_to_recovery`
  — admits a real turn through `admit_turn`, stops it at the lapse bound at the
  `ChatAttemptExecutor.execute` seam (the same seam
  `test_an_answer_the_spine_could_not_record_is_returned_once_with_the_run_left_open`
  uses for its boundary twin), and asserts the typed failure travels out of
  `execute_turn` unconverted — a missing lapse branch surfaces as the generic
  net's HTTP 503 rewrite and the Run lands FAILED — while the Run stays
  RUNNING for reconciliation (#849). The real bound (renewals dead for a full
  TTL, exactly three ticks, the reclaimer's CANCELLED + RECOVERED leaf) is
  proven in `maistro-core`'s
  `test_a_worker_whose_renewals_stay_dead_past_the_ttl_stops_and_is_reclaimed`;
  this door test pins only the boundary contract, so it fakes nothing else.
