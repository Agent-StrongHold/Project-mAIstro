---
inventory-delta:
  packages/maistro-core/tests: +16
  packages/maistro-server/tests: +3
---
# fix-2677-2678-lease-reclamation

Residual #2677 and #2678 lease-authority and durable Attempt reclamation
hardening:

## `packages/maistro-core/tests` (+16)

- `packages/maistro-core/tests/runs/test_execution_fencing.py` (+14):
  - `test_monotonic_lease_deadline_helpers_are_conservative` (+1): verifies
    conservative monotonic lease deadline anchoring to renewal-start time and
    shorter store-expiry clamping.
  - `test_blocked_and_cancellation_resistant_renewal_stops_work_by_lease_deadline`
    (+1): proves an indefinitely blocked, cancellation-resistant `renew_lease`
    stops runtime work by expiry via the independent watchdog without hanging
    or terminalizing the Attempt.
  - `test_slow_renewal_failures_stop_work_by_monotonic_deadline_before_three_failures`
    (+1): proves slow renewal failures cannot stretch execution past TTL to
    three failures.
  - `test_definitive_refusal_stops_runtime_immediately_and_blocks_downstream_effects`
    (+3 parametrized over `AttemptNotFound`, `InvalidLifecycleTransition`,
    `StaleLeaseRenewal`): proves immediate runtime cancellation on first
    definitive refusal with zero retries on stale tokens and zero subsequent
    downstream effects.
  - `test_stale_holder_after_competing_recovery_stops_effects` (+2 parametrized
    over `memory` and `sqlite`): proves stale worker stops initiating effects
    before competing recovery reclaims and starts a second worker.
  - `test_explicit_cancellation_still_records_requested_cancellation_not_lease_lapse`
    (+1): positive control confirming requested cancellation preserves
    `CancelledError` and `RunStatus.CANCELLED` reconciliation.
  - `test_durable_graph_propagates_lease_lapse_without_terminalizing_run` (+1):
    proves durable Graph walk propagates `ExecutionLeaseLapsed` without
    marking the Run `FAILED` or `CANCELLED`.
  - `test_confirmed_renewal_with_already_expired_timestamp_triggers_lapse` (+1):
    proves a confirmed renewal returning an already-past expiry triggers lapse.
  - `test_completing_while_renewal_in_flight_detaches_without_blocking` (+1):
    proves stopping the heartbeat mid-renewal cancels and detaches cleanly.
  - `test_consecutive_transient_failures_reaching_lapse_bound_trigger_lapse` (+1):
    proves hitting `ceil(TTL / interval)` consecutive failures triggers lapse.
  - `test_swallowing_cancellation_after_lapse_still_raises_and_cancel_helper_stops_task`
    (+1): proves normal return after lapse still raises `ExecutionLeaseLapsed`
    and `_cancel_unfinished_runtime` cancels pending tasks.
- `packages/maistro-core/tests/runs/test_lease_lapse_postgres.py` (+2):
  - Real migrated PostgreSQL 17/18 independent-pool proofs of blocked renewal
    behind a fault barrier + competing reclaim, and definitive PostgreSQL
    refusal after competing recovery (enforcing `MAISTRO_REQUIRE_PG_LEGS=1`).

## `packages/maistro-server/tests` (+3)

- `packages/maistro-server/tests/test_abandoned_attempt_recovery.py` (+3):
  - `test_long_running_workload_is_distinguished_from_no_successful_sweep` (+1)
  - `test_no_successful_sweep_alarms_even_without_gauge_sample_and_clears` (+1)
  - `test_sqlite_backed_container_reclaims_expired_attempts_after_restart` (+1)
