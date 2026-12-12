# Attempt retro — lane L552 salvage (job 94095d3232534b179031f4fdbfa1609b)

## What I tried
- Inspected PR #2805 CI check-runs and Codex review comments in `dispatch-context.json`:
  on `148730f88d`, `integration-scope` concluded `success`, while `test`, `coverage (Hive backend)`,
  and `Coverage gate` failed because `test_rsi_tier2_receipt_live.py` raised
  `ContainmentUnavailable` instead of skipping on non-Kata/gVisor CI hosts.
- Salvaged the uncommitted working-tree edit to
  `packages/hive-conductor/backend/tests/test_rsi_tier2_receipt_live.py` (backed up to
  `../incoming-552.patch`) and added an `(OSError, subprocess.SubprocessError)` skip guard
  on `docker image inspect` for `runsc`-without-`docker` hosts.
- Addressed Codex P2 on `packages/hive-conductor/backend/services/rsi_container_dispatch.py`
  (`poll_reports`): added `_checkpoint_sort_key` (`final > numeric cycle > other`) so unpadded
  `checkpoint-cycle-100.json` sorts after `checkpoint-cycle-99.json` and `checkpoint-final.json`
  survives noise under the `MAX_CHECKPOINTS_SCANNED` cap.
- Added 2 regression tests in `test_rsi_container_dispatch.py` (confirmed failing first:
  returned `cycles_run=99` vs `100` and `0` vs `15`), 1 standalone file-path grammar test in
  `test_rsi_execution_containment.py` (covering workspace fallback, `RSI_MODEL_GRAMMAR_FILE`,
  and missing-override refusal), and a `describe(spec)` fallback assertion.
- Updated `docs/testing/inventory-notes/552-rsi-canonical-containment.md` (`+30` -> `+33`).

## What worked
- `.venv/bin/python -m pytest packages/hive-conductor/backend/tests/test_rsi_{container_dispatch,execution_containment,tier2_receipt_live}.py`
  with coverage: **146 passed** (including live Kata receipt), 100% coverage on
  `rsi_container_dispatch.py` (256/256) and 99% on `rsi_execution_policy.py` (100% of diff).
- Simulated non-Kata/gVisor CI host (`PATH=/nonexistent`): `test_rsi_tier2_receipt_live.py`
  cleanly skipped (**2 skipped, 0 errors** in 1.13s).
- `uv run pytest packages/maistro-core/tests/sandbox/test_real_backend.py packages/maistro-rsi/tests/test_non_production_reachability.py`: **56 passed, 7 skipped**.
- All gates green: `ruff check`, `ruff format --check`, `check-suite-inventory.py` x3
  (`5481`, `20836`, `1906`), `check-radon-baseline.py` (124/124), `check-vulture-baseline.py`
  (`packages/*/src`, 1196/1196), `check-build-context.py`, `check-image-inventory.py`,
  `mypy detect.py`, `node --test tests/ci/integration-scope.test.cjs` (14/14).

## What didn't
- Running the entire 5480-test `packages/hive-conductor/backend/tests` directory locally with
  `--timeout=30` hit a 30s per-test timeout under load on unrelated
  `test_evolution_cadence_charter.py::test_valid_charter_admits_a_canonical_run_with_chartered_provenance`
  (passed 11/11 when run standalone in 50.75s) and exceeded the 300s bash timeout.
- Running `check-vulture-baseline.py` without CI's `packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  args failed on default test paths (`rc=1`); with CI's exact args it exited `0`.

## What might work next
- Wait for CI `test`, `coverage (Hive backend)`, `Coverage gate`, and `integration-scope`
  (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`, `wheel-imports`) on the
  new commit to confirm green across non-Kata GitHub runners.
- Next slice in epic #552: slice 3 (`rsi-canonical-work-consumer`, #50) once slice 2 merges.
