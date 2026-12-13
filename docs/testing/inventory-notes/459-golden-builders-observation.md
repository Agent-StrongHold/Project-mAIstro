---
inventory-delta:
  tests/: +1
  tests/cross_product_parity: +27
---

# 459-golden-builders-observation

Closes the #459 scenario-6 evidence gap for the Builders half: the
`REAL_GOLDEN_PRODUCT_OBSERVATION` dependency ("Scenario 6 must feed a
converged product's own observation to the #463 matcher; feeding the
fixture's own example_observation back at itself only proves oracle wiring,
not product behavior") is satisfied by a real recorded product observation,
not by loosening its probe. The probe's forbidden token — the
`assert_matches_golden("builders", "retry_keeps_logical_run",
scenario["example_observation"])` self-feed — is removed unchanged in
strictness: the SourceProbe itself is untouched.

## What changed

- `tests/cross_product_parity/test_cross_product_parity.py` (+1 test,
  `test_golden_builders_observation_records_the_real_product`): a new
  `BUILDERS_GOLDEN_SCENARIO` ParityScenario executes the real Builders
  workflow product (shipped `BuildersOrchestrator` + `BuildersRuntime`, the
  #463 baseline's own product surface) through the harness's own scenario
  runner (`execute_scenario_sync`). The deterministic model stand-in is a
  registered Mason/`implementation_started` stage handler whose provider
  reply fails once ("transient provider failure"); the product's own retry
  decision (`schedule_retry`) then keeps the same logical run id, stage,
  worker, and runtime context. The validator feeds the fresh observation to
  the #463 matcher AND requires it to equal the recorded observation
  byte-for-byte, so the record can neither drift from live product behavior
  nor be hand-edited (content hash verified on load) without failing.
- `test_463_golden_fixtures_are_consumed_as_independent_oracle` now feeds
  the recorded product observation (loaded with fail-closed provenance
  verification) to the matcher instead of the fixture's own
  `example_observation`.
- `test_scaffold_only_scenarios_stay_blocked_until_real_execution_lands`
  flips its scenario-6 pin: `REAL_GOLDEN_PRODUCT_OBSERVATION` must now read
  as available (the self-feed returning would fail closed), while the
  aggregate `golden-real-observation` scenario keeps abstaining until every
  manifest product has a recorded observation.
- `tests/cross_product_parity/harness.py`: `load_recorded_observation`
  loads a recorded product observation and verifies its provenance
  fail-closed (40-hex commit, harness content sha256, non-empty capture
  command, content hash matching the observation bytes). The stale
  dependency comment block (scenarios 2/3/6 still scaffolds) is corrected.
- `tests/golden_baselines/observations/v1/builders.json` (new): the locked
  product-observation record for `builders/retry_keeps_logical_run`, in the
  #463 fixture conventions (per-product file under a versioned directory),
  carrying the required provenance: scenario id, harness version (sha256 of
  `harness.py`), capture commit (`b5f8b725a9...`, the develop tip whose
  product code produced the observation — this branch changes no product
  code), the exact capture command, and the observation content hash.
- `.github/workflows/cross-product-parity-strict.yml`: JUnit emission
  (`--junitxml=parity/cross-product-parity-strict.xml`) plus an
  `if: always()` artifact upload, per #459's 2026-10-03 clarification; the
  stale "expected to fail on the CONDUCTOR_INSPECTION blocker (#1036)"
  comment is corrected — #1036's seam is satisfied, and the expected strict
  failure is now the golden-real-observation aggregate (conductor, evolve,
  and schedules product observations unrecorded).

## Capture provenance

- Capture session (bootstrap, red first — test-first): the capture test
  ran before the record existed and failed closed with "no recorded product
  observation for product 'builders'". The observation bytes were then
  produced by executing the same scenario product path with the shared
  interpreter (`asyncio.run(_golden_builders_retry_product_observation())`,
  dumped as canonical JSON), and persisted with the provenance above.
- Capture command (recorded in the record, re-run green on the disposable
  migrated PostgreSQL harness):
  `bash /tmp/verify-pg.sh /home/dev/Git/wt/fix-459-golden-observation tests/cross_product_parity/test_cross_product_parity.py -k test_golden_builders_observation_records_the_real_product -v`
  → 1 passed, 26 deselected.
- Full-suite results: `tests/cross_product_parity` 27 passed in the
  CI-parity-job environment (no ambient DATABASE_URL, shared interpreter);
  strict mode (`MAISTRO_PARITY_STRICT=1`) 1 failed / 26 passed — the single
  failure is the aggregate golden-real-observation abstention, exactly the
  remaining #459 gap the strict workflow now names. Under the PG harness's
  ambient `DATABASE_URL`, two pre-existing failures (scenarios 1 and 3,
  `create_workspace` → EmbeddedRuntimeUnavailable) reproduce identically at
  the untouched develop base and are unaffected by this change; all
  scenario-6/golden tests pass under both environments.
- `tests/golden_baselines` + `tests/test_m1_golden_baselines.py`: 8 passed
  (the new observations file is not a manifest fixture, so the locked
  fixture hashes are untouched).
