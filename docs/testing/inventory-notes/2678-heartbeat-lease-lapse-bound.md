---
inventory-delta:
  packages/maistro-core/tests: +4
---
# 2678-heartbeat-lease-lapse-bound

Issue #2678 — the executor heartbeat swallowed `renew_lease` failures without
bound: after the lease provably lapsed (renewals failing for a full TTL), the
runtime task kept running in-process, and a reclaimer could hand the Attempt to
a second executor while the first still drove its work — the double-execution
window, with side effects nothing fences.

## What the change does

The heartbeat now counts consecutive transient renewal failures and, at
`ceil(TTL / interval)` (= 3 at the TTL/3 cadence), cancels the runtime task,
emits the new `maistro_heartbeat_lease_lapses_total` counter, and returns.
Permanent refusals (`AttemptNotFound` / `InvalidLifecycleTransition`
/ `StaleLeaseRenewal`) keep their #1244 behavior (stop the heartbeat only). The
executor deliberately does *not* terminalize the Attempt on the lapse — the
RECOVERED leaf is recovery's (#232 P3c) — so the record stays RUNNING on its
lapsed lease for the reclaimer, which settles it as CANCELLED + RECOVERED. The
stop surfaces as the new typed `ExecutionLeaseLapsed`, deliberately not
`CancelledError`, which callers read as a requested cancellation and which the
durable Graph walk answers by persisting a cancelled Run. The trade-off and the
bound are recorded as a dated amendment to ADR-082526-b36a.

## Test movement

`packages/maistro-core/tests/runs` +1 net, all in `test_execution_fencing.py`:

- `test_a_worker_that_dies_mid_attempt_is_reclaimed` (AC-7) was rewritten as
  `test_a_worker_whose_renewals_stay_dead_past_the_ttl_stops_and_is_reclaimed`.
  Its old premise — the durable record still claims RUNNING past the TTL while
  the in-process worker runs on — is precisely the defect #2678 removes, so the
  old assertions were unsatisfiable alongside the fix. The rewrite keeps AC-7's
  contract (driven through `AttemptExecutionService`, reclaimer settles the
  record, holder named) and adds the bound, asserted structurally: exactly 3
  renewal attempts at stop, no terminalization by the executor, lapse counter
  +1, sweep settles CANCELLED + RECOVERED, and the stop surfaces as
  `ExecutionLeaseLapsed`.
- New: `test_renewals_failing_below_the_bound_then_recovering_keep_the_executor_running`
  — two consecutive failures (< the bound) then recovery: executor keeps
  running, resumes renewing, completes, nothing reclaimable, fallback metric
  unfired. The existing single-blip test (#1244) still passes unchanged.

## Product boundaries (review follow-up)

The typed stop only preserves recovery's handoff if the product boundaries it
reaches do not terminalize the Run out from under the reclaimer. Three were
audited and named:

- `TaskRunner` (`_execute_task` / `_run_with_permit`): the claim context's
  fail-fast disposition and the generic handler's `update_status(FAILED)`
  would both terminalize the Run through the admitter and cascade its NodeRun.
  The lapse is now caught ahead of both; neither the receipt nor the Run
  moves.
- `ChatAttemptExecutor.execute`: the lapse used to be routed through
  `_raise_spine_failure`, which surfaces the dispatch's cancellation — which
  doors close as a CANCELLED Run. It now re-raises typed.
- `Container.route_request` and Hive's `chat_runs.execute_turn`: each generic
  net (`except BaseException` / `except Exception`·`CancelledError`) now has
  an `ExecutionLeaseLapsed` handler ahead of it that leaves the Run open and
  re-raises.

Covered by `test_a_lease_lapse_stop_does_not_terminalize_the_receipt_or_run`
(tasks), `test_a_lease_lapse_stop_travels_typed_and_leaves_the_run_open`
(chat executor), and `test_a_lease_lapse_stop_leaves_the_routes_run_open`
(route door) — each drives the real lapse (renewals dead for a full TTL at
the 0.06–0.12s TTLs) and asserts the Run and Attempt stay RUNNING.
