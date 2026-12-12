# Attempt retro — lane L2829 (issue #2829, evidence-gated pack search)

## What I tried
- Salvaged the prior attempt's uncommitted implementation (pack_search.py + evolution
  graph/service/store/attention/routes + 2 test files), backed up to `../incoming-2829.patch`.
- Read issue #2829 + dispatch context; comments contained no contract refinements (only
  automation progress notes and mis-pasted #552 retros).
- Verified and repaired one real production bug found in the salvage:
  `services/evolution.py` `record_pack_approval_decision` imported `EvolveDomainPublication`
  from `services.pack_search` (no such attribute → ImportError on the
  `/pack-promotions/{id}/approve|reject` routes); now imports it from
  `services.evolve_domain_store`. Added `test_service_record_pack_approval_decision_publishes_durably_and_is_final`
  covering the seam the routes call (durable publication, finality, 404/409 mappings).
- Fixed the `TypeError` regression the protocol widening caused in
  `test_evolution_startup_wiring.py` `_BrokenStore` doubles (gained the `exclude_kinds`
  kwarg; test semantics unchanged — still asserts the store's own honest failure text).
- Updated `docs/adr/ADR-088-maistro-evolve-experimental.md` with the pack-search contract
  and the tournament retirement path (mode flag, 2027-03-31 retirement date).
- Recorded suite inventory delta +28 in `docs/testing/inventory-notes/2829-evidence-gated-pack-search.md`.
- Validation: `ruff check .` + `ruff format --check .` clean repo-wide; full hive backend
  suite under `coverage run --branch --source=packages/hive-conductor/backend`:
  5388 passed / 121 skipped / 0 failed in 11:41 (no timeout flake this run); targeted
  charter/recovery/replay/domain-store suites 69 passed / 17 skipped; attention+evolution
  suites 137 passed; inventory gate `check-suite-inventory.py --suite
  packages/hive-conductor/backend/tests` ok (5509); diff-coverage gate re-run post-commit.

## What worked
- Building on the salvage: the implementation was essentially complete; only the broken
  approval import and the store-double conformance needed repair.
- `git diff > ../incoming-2829.patch` first, per the salvage rule; no destructive git ops.
- The verifier-first pass found the bug by checking reachable production behavior (the
  route → service seam) instead of trusting passing tests — the domain-only approval test
  bypassed `record_pack_approval_decision` via a local `_decide` helper.

## What didn't
- `uv run python` from `packages/hive-conductor/backend` fails (hatchling editable-build
  error); use `uv run pytest`/repo-root invocations instead.
- `check-suite-inventory.py --update` without `--suite` fails: known full-tree collection
  errors (~34) without all services up; scoped `--suite ... --note ...` works.
- First diff-coverage gate run scored 0 files: the gate diffs `<base>...HEAD`, so it is
  vacuous before committing. Re-ran after the commit (see final report).

## What might work next
- CI: watch `test`, `coverage (Hive backend)`, `coverage (no services)`,
  `Coverage gate (publish-set floor + diff coverage)`, `integration-scope`
  (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`, `wheel-imports`).
- Branch is 1 develop commit behind (`5eb65539` Turing route-seam fix); merge origin/develop
  if the supervisor requires a synced PR base.
- Residual: `_pack_recovery_resolver` (process-crash NodeRun-level recovery for pack Runs)
  is exercised only indirectly; a dedicated stranded-pack-run recovery test would close it.
- Residual: pack proposal sources are deterministic proxies (retired eval failures +
  tournament export) until the pack-contract issue lands richer telemetry plumbing.
