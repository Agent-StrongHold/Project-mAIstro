---
inventory-delta:
  packages/maistro-core/tests: +0
---

# verify-1871-covgate-48f7f04 — coverage-gate round re-proven after the develop sync

Round record for issue #1871 (Alembic as the canonical Event schema authority)
on branch `dot/schema-authority-1135`, head `48f7f04b73cb` (develop sync
`930ef1cf99` merged into the diff-coverage repair `23db97a09f`), base
`930ef1cf99` (= merge-base with `origin/develop`; `origin/develop` has since
moved to `2b02406d83`, which does not change the measured set — every commit
in `930ef1cf..48f7f04` is this PR's own). No test changed this round; this
note records the re-executed evidence for the named red gate after the sync.

## What was actually red, and what repaired it

The merge-queue failure of "Coverage gate (publish-set floor + diff
coverage)" at `8d8e4d8218` (run 46201166995, job 141158374583) was **not**
the older "producer coverage-postgres contributed no coverage data /
RuntimeError: Event loop is closed" evidence: the producer itself succeeded
at that head, and the job reached the diff-coverage step, which failed on
`packages/maistro-core/src/maistro/events/pg_envelope.py` — 89.5% of 38
changed lines (uncovered 265, 269, 270, 295: the `purge_expired` limit guard,
legal-hold branch, probe-throttle early return). The repair is
`23db97a09f`: three real-PostgreSQL purge legs in
`tests/events/test_envelope.py`, recorded as +3 in
`dot-schema-authority-1135-f504.md` (net +1 against baseline 19502).

The `RuntimeError: Event loop is closed` lines reproduce at this head too,
but only as `PytestUnhandledThreadExceptionWarning` from GC'd aiosqlite
worker threads after their loops close — a warning, not a failure; the same
suite passes with it present, so those CI log lines were never the gate's
cause.

## Re-executed evidence at this head (fresh pgvector/pgvector:pg17 on :25434, CI's coverage-postgres image/major, producer env `MAISTRO_REQUIRE_PG_LEGS=1 REQUIRE_AUTH=false MAISTRO_DRY_RUN=1`)

- Migrations suite against the unmigrated database, under coverage: **174
  passed** (245.7s) — CI step 1 verbatim.
- `alembic upgrade head`, then the full maistro-core arc under `coverage run
  --append`: **7968 passed / 99 skipped / 4 xfailed** (520.2s) — CI step 2
  verbatim.
- Backlog arc: **115 passed / 2 skipped**. Canvas arc: **666 passed / 3
  skipped**. Hive-conductor Evolve legs: **58 passed**; brief-commit
  boundary: **49 passed** — CI steps 3/4 verbatim.
- `coverage xml` + `scripts/check-diff-coverage.py coverage.xml --base
  930ef1cf99` (the merge-group-effective base): **exit 0**, 3 measured files
  at ≥90% lines / ≥80% branches, 16 exempt — the same measured/exempt scope
  the gate printed in CI.
- Red-check for the repair: `pg_envelope.py` lines 265, 269, 270, 295 all
  report hits=1 in the producer coverage data; the three purge legs pass
  individually (3 passed, 1.50s).
- Schema-authority and wiring suites: **22 passed** against the real server.
- Vulture ledger, CI-exact arguments (`packages/*/src --min-confidence 60
  --exclude '*/third_party/*'`): **1217 reviewed identities == 1217
  findings**, exit 0 (base `930ef1cf99` → candidate `48f7f04b73cb`).
- Merge-sanity for the develop sync: `tests/pi_recovery` (new in
  `930ef1cf99`) **178 passed + 32 subtests**; the sync touched no
  `events/` or `migrations/` file (`git diff 23db97a09f 48f7f04` names none).
- Migration 030 diff vs base: **0 lines** (the duplicate DDL authority stays
  removed; Alembic remains the schema authority). `ruff check .` and
  `ruff format --check .` clean; `scripts/check-suite-inventory.py --suite
  packages/maistro-core/tests` ok (19,503 == 19,502 + 1 recorded).

## Residual

The publish-set floor (`--fail-under=87` over the unit+archive producers)
was not re-run locally — it needs those two producers' data. It passed in CI
at `8d8e4d8` (the job reached the diff step), and this branch's delta since
then adds no publish-set source lines outside the merge base. CI must
re-evaluate the pushed head for the authoritative verdict; push stays with
the driver.
