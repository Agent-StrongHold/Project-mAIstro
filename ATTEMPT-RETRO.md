# ATTEMPT-RETRO — epic #552 CI-repair lane (slice `rsi-activation-contract`, L552)

## What I tried
- Completed the preserved in-progress merge of `7375160644` (only conflict:
  `ATTEMPT-RETRO.md` vs lane L878; resolved in place, commit `c33677b1fc`) and
  merged `origin/develop` (`e8bc35e646`, commit `982a911683`), resolving the
  same root `ATTEMPT-RETRO.md` conflict without any destructive git commands.
- Inspected the job's 7 deterministic check logs (all green) and read the exact
  failing CodeQL check-run (`150329571399`) annotation:
  `packages/hive-conductor/backend/routes/rsi.py:85` — `py/stack-trace-exposure`
  ("Information exposure through an exception").
- Traced the dataflow: `services/rsi_activation.py::activation_report()` returned
  `str(refused).split(" — ")[0]`, flowing exception text (including host file
  paths from `_read_contract_file()`'s `OSError`) into `services/rsi.py::status()`
  and `GET /v1/rsi/status` (`routes/rsi.py:85`).
- Added regression test `test_status_reason_never_exposes_exception_paths_or_recorded_values`
  in `packages/hive-conductor/backend/tests/test_rsi_activation_contract.py` and
  proved it failed on the unfixed code (leaked `OSError` path verbatim).
- Fixed `services/rsi_activation.py::activation_report()` to log the refusal at
  debug level and return kind-only fixed text
  (`f"{type(refused).__name__}: RSI is not activated; see server logs"`), matching
  `routes/rsi.py` and `services/engine.py`.
- Updated `docs/testing/inventory-notes/552-rsi-activation-contract.md` (+28 -> +29
  for `packages/hive-conductor/backend/tests`, total 48 added node IDs).

## What worked
- `git merge-base --is-ancestor origin/develop HEAD` confirmed `e8bc35e646` is
  an ancestor (PR #2804's dirty merge conflict on `ATTEMPT-RETRO.md` resolved).
- Regression test failed against unfixed code with verbatim path leak
  (`.../secret-dir/rsi-contract.json`), then passed after fix (29/29 passed,
  99% coverage on `rsi_activation.py`, 100% on edited lines).
- Full validation passed: `ruff check .` (clean), `ruff format --check .` (7944
  files), maistro-rsi tests (101 passed), Conductor RSI/auth/public-failure tests
  (174 passed), `check-suite-inventory.py` (Conductor 5448 ok, maistro-rsi 1906
  ok), `check-vulture-baseline.py` CI-exact (1196 -> 1196, no ledger edit needed),
  `check-radon-baseline.py` (124 -> 124), `check-promotion-surface.py` (ok),
  `check-reachability.py` (1613/75), `check-public-routes.py` (11/11),
  `check-route-permissions.py` (43/0), `check-doc-links.py` (3986 files, 0
  broken), `check-backlog-consistency.py` (167 items ok), `check-merge-markers.py`
  (clean), `mypy` on `rsi_activation.py` (0 issues).

## What didn't
- `scripts/check-enumerations.py` and `scripts/check-reachability-baseline.py`
  do not exist under those names; ran `scripts/check-reachability.py` and
  `scripts/check-merge-markers.py` instead.
- Running `mypy packages/maistro-rsi/src` surfaced 18 pre-existing `no-any-return`
  errors outside this slice's files (that package is not in AGENTS.md's mypy
  target list); `mypy` on `rsi_activation.py` passed cleanly.

## What might work next
- Re-run GitHub CodeQL on the pushed head to verify check-run `CodeQL` clears
  with 0 alerts (PR #2804 had 84/85 green checks before this fix).
- Proceed with epic #552 slice 2 (`rsi-canonical-containment`) once slice 1
  merges.
