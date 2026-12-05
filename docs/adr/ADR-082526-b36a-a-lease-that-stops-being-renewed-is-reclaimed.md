---
id: ADR-082526-b36a
title: "A lease that stops being renewed is reclaimed; liveness is proven, not assumed"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-08-25
accepted: 2026-08-25
substrate:
  - maistro-engine#ADR-081626-f383
implements: []
related:
  - maistro-engine#ADR-082426-f170
  - maistro-engine#ADR-082426-e3ff
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/runs/test_spine_conformance.py
  - packages/maistro-core/tests/runs/test_execution_fencing.py
ac-modules:
  AC-1: maistro.runs.lifecycle
  AC-2: maistro.runs.lifecycle
  AC-3: maistro.runs.lifecycle
  AC-4: maistro.runs.store
  AC-5: maistro.runs.lifecycle
  AC-6: maistro.runs.lifecycle
  AC-7: maistro.runs.execution
  AC-8: maistro.runs.execution
  AC-9: maistro.runs.execution
  AC-10: maistro.runs.execution
history:
  - status: Proposed
    date: 2026-08-25
  - status: Accepted
    date: 2026-08-25
layer: Reliability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-082526-b36a: A lease that stops being renewed is reclaimed; liveness is proven, not assumed

## Context

#143 moved task execution onto `RunExecutionService` and named one case it did not close:

> A task Run whose executor never runs (queue drained at shutdown, worker died) must not leave
> a non-terminal Attempt behind.

PR #199 deferred that to #132; #132 landed PostgreSQL durability and retention and did not add
it. So a worker that dies after its Attempt is persisted `RUNNING` leaves durable state
claiming work is executing after the executor is gone, and `runs/reconciliation.py` cannot
help — it only accepts Attempts that are *already terminal*.

Two things were already true and shaped the answer.

**The liveness field existed and was never written.** `ExecutionLease` (ADR-081626-f383)
carries `expires_at`, validated against `issued_at`, and nothing in production ever set it.

**The durable Graph executor's orphan rule is not reusable.**
`_reconcile_orphaned_attempts` terminalizes every active Attempt found at resume. That is
sound for a graph Run, which has exactly one resumer. Applied to a multi-worker task queue it
would let any restarting worker cancel every other worker's live Attempt.

## Decision

**An Attempt may carry a lease TTL. A holder keeps it by renewing. A lease that lapses is
reclaimed.**

### Liveness is proven, not inferred

`reclaim_expired_attempts` settles only Attempts whose lease expiry has passed. Renewal —
`renew_lease(attempt_id, fencing_token=…, ttl=…)` — is how a holder proves it is still there.

Restart-implies-death was rejected: it is what the Graph does, and it is unsafe here for the
reason above. A bare TTL with no renewal was rejected too, and this is the subtler one: it
cannot distinguish a dead worker from a slow one, so a long-running healthy Attempt would be
reaped. `Attempt.deadline_at` cannot stand in either — overrunning a deadline is not dying,
and conflating them would make every slow task look like a crash.

**Renewal cadence is the caller's, and should be roughly TTL/3.** Two missed renewals then
lapse the lease, which tolerates one lost tick without reaping live work. The engine does not
enforce a ratio: the right TTL for a 200 ms tool call and a 40-minute build are different, and
a single constant would be wrong for both.

### Renewal keeps the same fencing token

Epoch, holder and token are unchanged by renewal. Renewal proves the *existing* holder is
alive; it is not a new claim. Minting a new token would invalidate the fence its own holder is
carrying (ADR-082426-e3ff) — the holder would be locked out by the act of proving it was
there.

Renewal is itself fenced, for the reason that matters most here: a stale worker that could
renew would keep alive precisely the Attempt recovery is trying to reclaim, which is the stuck
state this exists to end.

### A reclaimed Attempt is CANCELLED, and says who went quiet

Not `FAILED` — the work did not fail. Not `TIMED_OUT` — it did not exceed its own deadline.
Its *worker* stopped proving it was alive, and `CANCELLED` records that without inventing an
outcome the Attempt never had. `reclaimed_attempt_error` names the holder, so a reclaimed
Attempt is distinguishable from one a user cancelled — the distinction ADR-082426-f170 exists
to keep. From there the NodeRun parks for retry through that ADR's `RECOVERED` cause, which is
already the right shape and needed no new path.

### The executor holds the heartbeat, because the executor is what dies

`AttemptExecutionService` takes the TTL and does two things with it: every Attempt it creates
carries an expiring lease, and a heartbeat renews that lease **from this process** while the
executor runs, at a third of the TTL so one lost tick under load does not look like death.

Putting the heartbeat here rather than in each domain is what makes the mechanism true rather
than available. The work runs *in* this process, so if the process dies the heartbeat dies with
it and the lease lapses on its own — nothing has to notice the death, which is the only design
that survives `SIGKILL`. Every path that reaches `execute_node` — tasks, chat, graph — gets
this from one seam.

The heartbeat is stopped in a `finally` nested *inside* the executor call, so it is always
stopped before any terminalization: a renewal landing between the executor stopping and the
Attempt terminalizing would race the terminal write. A failed renewal stops the heartbeat
rather than killing the work — the store may be briefly unreachable, and the correct response
is the same as death, which is safe.

> **Amended 2026-08-28 (#1244): only a *permanent* renewal refusal stops the heartbeat.**
> That sentence was wrong about what a failed renewal means. Death stops the executor;
> stopping only the heartbeat while the executor keeps running in this process is not death
> — it is a lapse through nobody's death, and the lease then makes a live Attempt
> reclaimable while its work continues, which is the double-execution window: recovery
> redispatches work whose physical try never stopped. So: a permanent refusal
> (`AttemptNotFound`, `InvalidLifecycleTransition`, `StaleLeaseRenewal` — terminalized,
> lapsed or superseded) still ends the heartbeat, because no retry can ever succeed. Any
> other failure — a store blip — costs one tick, not the lease: the cadence is TTL/3, so
> the next tick renews in time and liveness keeps being proven. Renewals failing for a
> full TTL still lapse the lease, and that remains the genuine-death outcome reclamation
> exists for.
>
> **Amended 2026-12-05 (#2678): the transient tolerance is bounded, and the bound stops the work** — proven by AC-9 and AC-10 below.
> #1244 left the other half of that window open: renewals failing for a full TTL lapsed the
> lease while the executor kept running *in this process*, so the genuine-death outcome
> reclamation exists for still had a live worker to collide with — recovery could
> redispatch the Attempt to a second executor while the first still drove its work, and
> side effects are not fenced. The heartbeat therefore counts consecutive transient
> failures and, at `ceil(TTL / interval)` — three ticks at the TTL/3 cadence, the moment
> the lapse is provable — cancels the runtime task (the same cancel a requested stop
> delivers) and emits `maistro_heartbeat_lease_lapses_total`, so a store outage that
> outlives a lease is visible when it happens. The executor deliberately does not
> terminalize the Attempt: the RECOVERED leaf is recovery's (#232 P3c), so the record is
> left active on its lapsed lease for the reclaimer, which settles it as CANCELLED +
> RECOVERED and parks the NodeRun for the retry policy. The double-execution window is
> thus bounded by the TTL, not unbounded: no executor runs unleased for more than one
> renewal interval past its lapse. The stop surfaces as `ExecutionLeaseLapsed`, not
> `CancelledError` — callers read the latter as a requested cancellation, and the durable
> Graph walk would persist a cancelled Run that recovery, not the request, must own.
> A permanent refusal still ends the heartbeat alone (#1244), because there the Attempt's
> record is already answered and the executor's own terminalization meets the same
> refusal through its fencing token.

### No TTL means no reclamation, ever

An Attempt with no lease, or a lease with no `expires_at`, is never expired. This is what keeps
the change additive: every existing caller keeps exactly today's behaviour, and nothing already
in flight becomes reclaimable because this shipped.

### No dedicated index, and why that is not an oversight

The obvious expression index on the cast expiry is impossible — `text::timestamptz` depends on
the session `TimeZone`, and PostgreSQL refuses to index a non-IMMUTABLE expression. It is also
unnecessary. `ix_canonical_attempts_one_active` (migration 012) is unique and partial on the
same `status IN ('created','running')` predicate, so at most one Attempt per NodeRun is ever a
candidate and the candidate set is bounded by **worker concurrency rather than by history**. A
sweep reads the Attempts running now, not every Attempt ever run.

## Acceptance Criteria

Each rule is asserted from one shared helper by a `spine`-parameterized test (all three stores,
in CI's postgres legs) and a `memory_spine` test (the criterion, where no database is
configured), for the reason recorded in `conftest.py`.

- [x] **AC-1**: A worker whose lease is still live is not reclaimed. The failure mode #232's
  acceptance names, and worse than the stuck state being fixed.
- [x] **AC-2**: Renewal extends the expiry and keeps the same fencing token.
- [x] **AC-3**: A lapsed lease is reclaimed as `CANCELLED`, naming the holder that stopped
  renewing.
- [x] **AC-4**: Reclamation is idempotent — two sweepers, or one restarted, is normal.
- [x] **AC-5**: An Attempt created without a TTL is never reclaimed.
- [x] **AC-6**: A stale fencing token cannot renew.
- [x] **AC-7**: A worker that stops being able to renew, while its Attempt stays durably
  `RUNNING`, is reclaimed — driven through `AttemptExecutionService`, not the store alone, and
  the settled record names the holder. This is #232's headline acceptance. Cancelling the
  executor task is deliberately *not* how it is simulated: `execute` catches `CancelledError`
  and terminalizes as `CANCELLED` (ADR-082426-f170), an orderly in-process stop that leaves
  nothing to reclaim. The failure mode is the one where no handler runs at all.
- [x] **AC-8**: A worker slower than its own TTL survives, because the heartbeat is renewing.
  The half a naive TTL fails, and failing it would trade a stuck Attempt for a reaped healthy
  one.
- [x] **AC-9**: The transient tolerance is bounded (#2678): after `ceil(TTL / interval)`
  consecutive failed renewals — the moment the lease is provably lapsed — the heartbeat
  cancels the runtime task, counts the lapse in `maistro_heartbeat_lease_lapses_total`, and
  deliberately leaves the Attempt `RUNNING` on its lapsed lease for the reclaimer, which
  settles it `CANCELLED` + `RECOVERED`. No executor keeps driving work unleased past its
  own lapse: an outage longer than the TTL cannot leave a live worker for a second executor
  to collide with. Driven through `AttemptExecutionService`, like AC-7.
- [x] **AC-10**: An outage shorter than the TTL is still transient (#2678): renewals failing
  below the bound that then recover keep the executor running, a renewal after recovery
  pushes the expiry past where the initial TTL put it, and nothing is reclaimable. The
  bound may never fire on a partition the lease survives.

## Consequences

### Positive

- The crash boundary #143 named is closed on the task path, through the canonical seam rather
  than a second mechanism.
- The lease stops being half-built: `expires_at` now means something.

### Negative / Trade-offs

- A renewing worker writes periodically to `canonical_attempts` for the life of an Attempt.
  Bounded by concurrency and cadence, and the TTL/3 guidance is what keeps it modest.
- A caller that opts into a TTL and then forgets to renew will have healthy work reclaimed.
  That is the contract, and it is why the TTL is opt-in rather than defaulted.

### Neutral

- **`renew_lease` is called by the heartbeat**, so the four ledger entries an earlier draft of
  this PR banked under `core-public-api-surface` are pruned in the same change. Banking them
  was the wrong instinct: the surface had no caller because the executor had not been wired,
  and wiring it was the work. `reclaim_expired_attempts` is likewise wired, through
  `Container.recover_abandoned_attempts`.
- **#232's sixth acceptance item is resolved by this ADR, not deferred.** An earlier draft said
  it remained open, which contradicted the section above and the issue's own audit comment —
  that comment explicitly permits reconciliation by *"an ADR stating why the two orphan
  definitions legitimately differ"* rather than forcing identical mechanics. This ADR states
  exactly that: the durable Graph's rule (active-at-resume) is safe because a graph Run has one
  resumer; the task path's rule (lease lapsed without renewal) is safe because liveness is
  proven. They answer different questions and both are correct in scope. Making them one
  *mechanism* would need the Graph on the canonical store, which is #44 — but identical
  mechanics were never what item 6 required.
