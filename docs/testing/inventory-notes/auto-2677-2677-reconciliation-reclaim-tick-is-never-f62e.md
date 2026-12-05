---
inventory-delta:
  packages/maistro-server/tests: +10
---
# auto-2677-2677-reconciliation-reclaim-tick-is-never-f62e

#2677 acceptance for `maistro-server`, seven tests in one file:

- **Interval beats the leases (+2).** The cadence's 10s interval is pinned
  arithmetically against `GRAPH_ATTEMPT_LEASE_TTL` and `DEFAULT_TASK_LEASE_TTL`
  (two intervals must fit inside one TTL), and the tick is pinned to resolve
  `Container.recover_abandoned_attempts` — the canonical sweep — so a rename
  cannot silently leave the loop ticking a lookalike.
- **Registration is observable (+3).** `start` now returns whether the cadence
  task is live; the composition root asserts on it (`main.py` raises at startup
  if the sweep could not start), and the boolean's live/stop/restart behavior
  is pinned. The assertion itself is pinned in `api/test_main.py`: the lifespan
  driven with `start_abandoned_attempt_recovery` returning False raises the
  #2677 RuntimeError and the outer wrapper publishes StartupPhase.FAILED —
  the fail-fast path the coverage gate caught uncovered (main.py:817).
- **Crashed engine converges within two intervals (+1).** Three real chat
  workers die mid-turn against a real `InMemoryRunStore`, leases lapse, and
  the unmodified loop must leave zero Attempts RUNNING — each reclaimed
  Attempt CANCELLED naming the dead holder, its NodeRun and Run parked
  WAITING — inside two cadence intervals (plus loop-scheduling grace).
- **Killed engine converges on real PostgreSQL (+2, DSN-gated).**
  `test_abandoned_attempt_recovery_postgres.py` is the issue's literal
  integration shape: a separate OS process holds three mid-turn Attempts on
  `PgRunStore` and is SIGKILLed; a survivor Container (fresh pool, DB access
  restored) schedules the cadence and the whole durable state — Attempts
  CANCELLED+RECOVERED naming the holder, NodeRuns and Runs WAITING —
  converges within two intervals of lease expiry, with the sweep recorded
  from the survivor and before/after read by an independent witness pool.
  The control test proves the negative: with no cadence scheduled, the same
  killed-process residue stays RUNNING through a dozen would-be intervals —
  nothing in the Container self-schedules (ADR-019), so the reclamation
  came from the deployment's tick. Skipped without `MAISTRO_TEST_PG_DSN`
  (a migrated pgvector/pg17); executed against one as recorded evidence.
- **Staleness alarm (+2).** The cadence now reads the #338 recovery gauges
  each tick and warns once per crossing when
  `oldest_non_terminal_run_age_seconds` exceeds the threshold (20m, the
  incident's stuck window), re-arming when the age comes back under. Pinned:
  silent before any gauge sample exists, one warning per crossing, cleared
  exactly once.
