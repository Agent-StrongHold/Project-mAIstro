---
inventory-delta:
  packages/hive-conductor/backend/tests: 0
  packages/maistro-core/tests: 0
  tests/: 0
---

# #1199 recertification round at the exact develop head

Exact candidate: `4f2ea7c4a4eaf26b452d29de15010efa3c000339` (worktree clean;
`git diff 4f2ea7c4a HEAD` empty, so base == head and no production or test
file differs from develop). The 2026-11-30 issue comment directs this lane to
**verification, not reimplementation**: replay the written audit contract at
`develop@f4579ae07bbf` or later; this head is later, and the post-audit fix
(#2476 `e7bc89473`, plus the #2477 docs/tip `bafac6e83`) is an ancestor of it.

## Fresh execution (lane-owned pg18 at 127.0.0.1:18998, alembic upgraded 000->075)

- `uv run ruff check .` — All checks passed (two pre-existing invalid `# noqa`
  warnings on `discovery_source_fetch.py`, present at base; not scheduling code).
- `uv run ruff format --check .` — 7555 files already formatted.
- `uv run pytest packages/maistro-core/tests/scheduling -q` — **289 passed,
  38 skipped**; every skip is `MAISTRO_TEST_PG_DSN is not set`.
- `MAISTRO_TEST_PG_DSN=postgresql://maistro:...@127.0.0.1:18998/maistro uv run
  pytest packages/maistro-core/tests/scheduling -q` — **327 passed** (zero
  skips): memory + SQLite + PostgreSQL legs, including
  `test_concurrent_record_fire_does_not_lose_an_increment` (PG row lock),
  `test_concurrent_record_fire_on_one_store_does_not_lose_an_increment` and
  `test_concurrent_put_and_record_fire_on_one_sqlite_connection` (SQLite
  `BEGIN IMMEDIATE` serialization), and
  `test_serialized_fire_count_disables_after_concurrent_admissions`.
- `MAISTRO_TEST_PG_DSN=... uv run pytest test_scheduler_canonical_due.py
  test_scheduler_projection_authority.py test_schedule_canonical_definitions.py
  test_schedule_projection_authority.py (core) test_store.py
  test_admission_backend_parity.py -q` — **269 passed, 1 skipped** (the skip
  is the documented memory-only two-process case).
- Full scheduler/projection selection without DSN — 134 passed, 47 skipped;
  standalone `test_schedule_projection_authority.py` — 36 passed, 18 skipped
  (PG legs), matching the pre-fix run's failed/skip partition exactly.
- `packages/hive-conductor/backend/tests/test_scheduler_canonical_admission.py`
  with the four core store concurrency tests — **27 passed** with PG live,
  including `test_two_live_runners_claim_one_occurrence` (#850/#220 occurrence
  uniqueness owned by the Run-store claim).
- Strict closeout parity (MAISTRO_PARITY_MODE=m1-closeout MAISTRO_PARITY_STRICT=1,
  `-k 'schedule_required or schedule_fire or scaffold_only'`): **3 passed** and
  emitted `M1_PARITY_EVIDENCE {"executed": true, "scenario":
  "scheduler-occurrence-to-conductor", "status": "PASSED"}` — the #459 leg.
- `uv run mypy packages/maistro-core/src` — **Success: no issues found in 863
  source files** (after `uv pip install -e packages/maistro-bootstrap`; without
  it the run reports one import-not-found for `maistro_bootstrap.cli`, an
  extras-env artifact, not a code defect).

## Negative-before / positive-after (audit contract replay)

The regression file `test_schedule_projection_authority.py` was copied verbatim
into a throwaway detached worktree at the pre-repair commit `b7adbea8c` (the
parent of the #2476 fix `e7bc89473`), deps synced with `uv sync --locked
--extra dev`, and executed: **36 failed, 18 skipped** — the old startup
reconciliation reverts an acknowledged canonical disable, reimports deleted
schedules, and re-runs the import pass unboundedly, exactly the #2467 failure
path the issue body names. The identical file at this head: **36 passed,
18 skipped**; with the PG DSN set the PG parametrizations pass as part of the
269-passed run above. Before/after differ only in the repair's landing.

## Gates not executable locally, with why

- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` refuses to run: "the base revision resolves to
  HEAD itself … the comparison could not fail." With base == head and a clean
  worktree the candidate tree is the trusted base, so the per-identity ledger
  comparison is an identity; a regression is structurally impossible and no
  ledger amendment is involved.
- `scripts/check-suite-inventory.py`: all scheduler-relevant suites collect and
  match (packages/maistro-core/tests 19612, packages/hive-conductor/backend/
  tests 4890, tests/ 7037). Six `extensions/*` suites fail collection with
  `ModuleNotFoundError` (extension packages not installed in this venv);
  environmental, present identically at base, untouched by this issue.

## Verdict of the round

Every acceptance criterion in the issue body maps to executed, passing
production-path tests at this exact SHA; the #2467 regression replay shows the
negative-before/positive-after the closure gate demands. This round changes no
test (deltas zero) and adds evidence only.
