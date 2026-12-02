# Issue #61 — bounded recovery-event evidence and remaining blockers

## Scope and authority

This round preserves the existing lane commits and the production shape adopted
by merge `00b8924a288e811fe424cdb2d78c02f0281c78b8`. No production lifecycle,
scheduler, event authority, ledger or authorization path is changed. The
independently mergeable delta is two meaningful tests, a required-PG evidence
guard, and Container teardown in the earlier EventStore restart oracle.

Accepted ADR-081226-7248 requires durable append before delivery **and** an
outbox/reconciliation strategy for committed state whose event append fails.
Accepted ADR-082826-08f0 requires physical recovery through the existing
reconciler and idempotent parking. ADR-083026-6e2a keeps recovery state owned by
RunStore/GraphContinuationStore; no event-owned checkpoint is introduced.
ADR-086 is Proposed, not authority overriding these Accepted decisions.

## Executed acceptance evidence

Validation used Python 3.12 and a separate fully migrated PostgreSQL 18 database
on the existing lane-owned pgvector service. The original partially provisioned
database was preserved. The initial event run stopped at missing
`quota_invocation_evidence`; attempting to migrate that original database rolled
back on an already existing `event_log`. `alembic upgrade head` passed on the
separate database before the final validation runs.

| Current issue criterion | Executed evidence / limitation |
| --- | --- |
| Expired RUNNING Attempt persists one fully correlated PG envelope with restart-stable identity | Existing `events/test_recovery_sink_wiring.py::test_pg_swept_attempt_persists_identity_that_survives_store_restart` passes. New `runs/test_pg_recovery_disposition_events.py::test_pg_interrupted_reclaim_replays_through_two_configured_containers` additionally requires actual PgRunStore/PgEventStore instances and independently reopened Containers/pools. |
| Death after terminal Attempt, before reconciliation: replay once, no duplicate Workspace sequence or legacy delivery | New two-replica oracle passes. A barrier after the production terminal selector forces both replicas to select the same Attempt; only ordinary recovery ticks heal it. It asserts one envelope/sequence, full identity, one bus delivery, one `event_log.source_event_id` row, parked parents and no second delivery on further sweeps. This is not an OS-kill experiment. |
| Persistence failure is not successful publication; legacy sees post-commit facts | Existing fail-closed tests pass in the event battery. **Recovery after failure remains broken:** the separate restart probe below fails after the Run parks but before canonical append succeeds. |
| Every reachable product family has a tested source/store/inspector row or explicit domain-only disposition | **UNVERIFIED.** The events row in `docs/architecture/CONVERGENCE-MATRIX.md` still explicitly says incompletely adopted. This round does not substitute a generic envelope test for the Builders/Task/Evolve/Canvas/Hive/Turing producer census. |
| Bounds, ordering, identity security under replay/multi-replica races; no local sequence promotion | Envelope bounds, Workspace ordering/restart and two-PG-publisher projection dedupe tests pass in the event battery. Full cross-product identity-security and local-sequence census remain **UNVERIFIED**. |
| #2468 and exact-head strict #459 recover/replay evidence, negative publisher bypass, CI | Recovery seam and PG tests pass; deliberately bypassing the publisher makes the new oracle fail (0 canonical events). Strict #459 driver **fails** its two golden-real-observation checks. Remote CI is **UNVERIFIED**; no GitHub mutation was performed. |

## Validation commands and outcomes

With `MAISTRO_TEST_DATABASE_URL` and `MAISTRO_TEST_PG_DSN` selecting the migrated
validation DB and `MAISTRO_REQUIRE_PG_LEGS=1`:

- `uv sync --locked --extra dev`: passed.
- `uv run pytest packages/maistro-core/tests/events packages/maistro-core/tests/runs/test_recovery_event_seam.py packages/maistro-core/tests/runs/test_pg_recovery_disposition_events.py -x -q -rs`:
  **610 passed, 4 skipped**. Skips are unsupported memory/SQLite purge variants,
  not PostgreSQL evidence legs.
- `uv run pytest packages/maistro-core/tests/runs -x -q`:
  **2107 passed, 4 skipped**; existing aiosqlite teardown thread warnings occurred.
- `uv run ruff check .`, `uv run ruff format --check .`, and
  `uv run python scripts/check-convergence-matrix.py`: passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests`:
  **failed**, expected 19620, collected 19641. This change adds exactly two
  unparametrized tests and records +2 in its own inventory note. The remaining
  +21 drift is not banked as this change's tests or hidden by a baseline edit.
- `uv run python scripts/run-m1-closeout.py`: **2 failed, 24 passed**.
  `test_463_golden_fixtures_are_consumed_as_independent_oracle` reports its real
  observation dependency unavailable; `test_golden_real_observation_emits_strict_closeout_evidence`
  abstains because that producer/observer path is not shipped.
- External pytest mutation plugin: **2 intentional failures**. Replacing the
  canonical recovery seam with the bare bus fails the new PG oracle at
  `len(history) == 1` (observed 0). Restoring the old unconditional-skip helper
  fails the new required-PG guard test rather than silently skipping that test.

## Reproduced upstream durability gap — still needs repair

The acceptance probe used the real configured Container and PG stores:

1. Provision a Workspace/Project/Run/NodeRun and leased RUNNING Attempt.
2. Fail only canonical `append_with_disposition`; run the ordinary recovery tick.
3. Observe the loud failure, settled physical Attempt, WAITING parent and zero
   canonical envelopes (correct fail-closed delivery, but missing durable fact).
4. Close the Container/pool and reopen on an independent pool after healing.
5. Run `recover_abandoned_attempts` and `process_durable_events`, without directly
   invoking the sink. The assertion requiring one envelope **fails: still 0**.

Source: `runs/reconciliation.py` parks through
`apply_recovered_attempt_disposition` before `_announce`; Container's terminal
rediscovery lists only RUNNING Runs. The failed event append leaves a WAITING
Run outside that rediscovery. Projection replay cannot repair an envelope that
never committed. The existing healed-store test directly invokes `sink.emit`,
so its passing result does not prove autonomous recovery from this window.

Raw logs, the negative mutation plugin, credential-free command runner and the
failing restart diagnostic are retained in job directory
`/home/dev/maistro/jobs/2ba3c1fc34e844078de5eb10f0a7b666/` (`check-*.log`,
`negative_mutations.py`, `run_validation.py`, `probe_append_failure.py`).

**Disposition: NEEDS-REPAIR for complete #61 acceptance.** Next repair must use
canonical state/event ownership to make the missing fact autonomously reachable,
not add another event bus or rewrite parked lifecycle history. The live-source
census, strict golden observation and inventory drift also remain unresolved.
This is a partial evidence handoff, not integration approval or issue closure.
