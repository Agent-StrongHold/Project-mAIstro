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
  `services.evolve_domain_store`. Regression test covers the seam the routes call.
- Repaired the `TypeError` regression the protocol widening caused in
  `test_evolution_startup_wiring.py` `_BrokenStore` doubles (gained the `exclude_kinds`
  kwarg; test semantics unchanged — still asserts the store's own honest failure text).
- Made the pack-mode availability reason truthful ("pack search domain is not initialized"
  instead of the tournament wording), mode-gated so tournament messages are unchanged.
- Closed the local diff-coverage gate failures with meaningful tests: the exactly-once
  fence loser/race paths, evaluate-node process-loss adoption without re-charging, the
  pack recovery resolver's fail-closed latches + dispatch, pack store methods on
  memory/sqlite/PG (PG legs ran against the live `maistro-postgres` compose container),
  the approve/reject route status-code mappings, the Attention seam, service restore
  failure/replay-integrity branches, env-derived cycle config, seed materialization and
  proposal-ref derivation.
- Updated `docs/adr/ADR-088-maistro-evolve-experimental.md` with the pack-search contract
  and the retirement path (mode flag, 2027-03-31 retirement date); recorded the suite
  delta (+68) in `docs/testing/inventory-notes/2829-evidence-gated-pack-search.md`.
- Validation: `ruff check .` + `ruff format --check .` clean repo-wide; full hive backend
  suite: 5424 passed / 123 skipped with 2 standalone-green flakes (the documented 30s
  timeout flake on the charter test and an unrelated hypothesis property test); targeted
  charter/recovery/replay/store suites 69→251 passed; inventory gate ok (5549);
  `check-diff-coverage.py --base 5eb65539` ok (90% lines / 80% branches per changed file,
  PG legs included via the live compose container).

## What worked
- Building on the salvage; only the broken approval import, the store-double conformance,
  the availability wording and coverage gaps needed work.
- `git diff > ../incoming-2829.patch` first, per the salvage rule; no destructive git ops.
- Checking reachable production behavior (route → service seam) instead of trusting
  passing tests: the domain-only approval test bypassed `record_pack_approval_decision`
  via a local `_decide` helper, hiding the ImportError.
- The gate's MEASURED_ROOTS + exempt-test design made "write the missing meaningful test"
  the only acceptable repair; PG coverage locally via the existing `maistro-postgres`
  compose container (DSN from the container env, port 5433) reproduced CI's producer.

## What didn't
- `uv run python` from `packages/hive-conductor/backend` fails (hatchling editable-build
  error); use repo-root invocations.
- `check-suite-inventory.py --update` without `--suite` fails (known ~34 full-tree
  collection errors without services up); scoped `--suite ... --note ...` works.
- `check-diff-coverage.py --base <develop>` scores nothing before committing (it diffs
  `<base>...HEAD`) — run it after each commit.
- Two full-suite runs hit: `test_evolution_cadence_charter.py::test_valid_charter_admits_a_canonical_run_with_chartered_provenance`
  (the documented 30s `--timeout=30` flake; passes standalone in ~58s) and
  `test_vocabulary_property.py::test_keywords_any_word_present_returns_true`
  (hypothesis flake; passes standalone). Both files are untouched by this diff.

## What might work next
- CI: watch `test`, `coverage (Hive backend)`, `coverage (PostgreSQL)`,
  `Coverage gate (publish-set floor + diff coverage)`, `integration-scope`
  (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`, `wheel-imports`).
- Branch is 1 develop commit behind (`5eb65539` Turing route-seam fix); merge origin/develop
  if the supervisor requires a synced PR base.
- Residual: pack proposal sources are deterministic proxies (retired eval failures +
  tournament export) until the pack-contract issue lands richer telemetry plumbing.
- Residual: the charter-test 30s timeout flake is a pre-existing suite-infra issue.
