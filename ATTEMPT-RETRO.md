# ATTEMPT-RETRO — combined lane history (conflict resolved for merge of b5f8b725)

## What I tried

### L2724 lane (issue #2724, prior attempt)
- Identified the ruff C901 error: `lifespan` function has cyclomatic complexity 12 > 10
- Extracted the optional background service startup logic into a new `_startup_background_services` function
- The helper function takes `settings` and `log` parameters, handles all try/except blocks for engine, agent roster, design service, scheduler, brief commit recovery, memory decay, and evolution
- Simplified `lifespan` to only handle critical path (foundation, session transport safety) and delegate to the helper
- Ran full validation: ruff check/format, mypy, vulture baseline, radon baseline, promotion surface, reachability, direct effects, route permissions, enumerations
- Ran full hive-conductor backend test suite (5327 passed, 121 skipped)

### L552 slice 2 lane (`rsi-canonical-containment`, develop b5f8b725)
- Extracted the check-runs captured in `dispatch-context.json` for head `5fc158f9a9`: ALL
  coverage producers green (`coverage (no services)`, `(MinIO)`, `(Hive backend)`,
  `(PostgreSQL)`, `(registry+ext)`, `(root gates tree)`, `(server/Turing/Design)`) and
  `exact-debt-ledger` / `Quality / Vulture` green — only the
  `Coverage gate (publish-set floor + diff coverage)` collector itself failed.
- Reproduced the gate locally with CI's exact mechanics: ran the hive backend suite under
  `coverage run --branch --source=packages/hive-conductor/backend` (10:23, 5359 passed, 121
  skipped, 1 unrelated timeout flake) and the full maistro-core suite under
  `coverage run --branch --source=packages/maistro-core/src/maistro` (20:42, 19418 passed,
  1409 skipped, 9 xfailed, all green), wrote `coverage xml`, then
  `scripts/check-diff-coverage.py <xml> --base c1ebe17811a9` — **reproduced**:
  `detect.py: 88.1% of 42 changed lines (need 90%); uncovered 246, 300, 301, 324, 325`.
- Fixed by covering the uncovered paths with 4 meaningful tests in
  `packages/maistro-core/tests/sandbox/test_real_backend.py`: the openable-device +
  daemon-reported-Kata fast path (no spawn probe paid for), an `image inspect` failure
  reading as absent-with-reason, a wedged guest boot (`TimeoutExpired`) reading as
  absent-with-reason, and a silent daemon failure naming the exit code (covers the
  line-329 ternary else arc).
- Amended the branch's own inventory note `docs/testing/inventory-notes/552-rsi-canonical-containment.md`
  (`+5` -> `+9` core tests) with prose naming the diff-coverage motivation.
- Ran `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`
  with CI's exact args: exit 0, 1196/1196 reviewed identities, unclassified 0 — no ledger
  amendment needed (nothing eliminated).

## What worked

### L2724 lane
- Ruff C901 error resolved: `uv run ruff check packages/hive-conductor/backend/main.py --select C901` passes
- All lint/format checks pass
- All quality gates pass (vulture 1196=1196, radon 124=124, promotion surface ok, reachability 75=75)
- All 5327 hive-conductor backend tests pass, including 6 lifespan-specific tests
- Mypy strict passes on all 1039 source files

### L552 slice 2 lane
- Post-fix, appended the re-run core leg into the same `.coverage` (union is faithful:
  new tests only add hits), regenerated the XML, and the diff gate printed:
  `ok: every measured file this change touches is at or above 90% lines / 80% branch arcs` (exit 0).
- `check-suite-inventory.py --suite packages/maistro-core/tests` and `--suite packages/hive-conductor/backend/tests`
  both `ok` with the amended note (collected 20840 / 5481).
- `detect.py` file coverage is 98.45% lines / 93.18% branches (129 statements): the added
  statements are covered above the ~88.2% publish-set aggregate, so the 87% floor cannot
  flip to failure from this branch (hive changes are non-publish, outside the floor).
- `ruff check .` and `ruff format --check .` clean; targeted sandbox suite 47 passed, 7 skipped.

## What didn't

### L2724 lane
- Nothing failed in the refactor itself; the lane repeatedly died to rate-limits/provider
  errors mid-merge, leaving the `ATTEMPT-RETRO.md` conflict unresolved (this round).

### L552 slice 2 lane
- Full-suite local run of `packages/hive-conductor/backend/tests` hit the known 30s
  pytest-timeout flake on unrelated
  `test_evolution_cadence_charter.py::test_valid_charter_admits_a_canonical_run_with_chartered_provenance`
  (same failure the previous two retros hit; the prior retro confirms it passes standalone
  in ~50s). Coverage data was still collected; the file is test code (exempt) so the diff
  gate was unaffected.
- The `uv pip install -r packages/hive-conductor/backend/requirements.txt` CI parity step
  downgrades structlog 26.1.0 -> 25.5.0 in the shared venv; must `uv sync --locked --extra dev`
  back before running maistro-core legs.

## What might work next

- L2724: the C901 complexity fix is complete; the broader issue #2724 (certify external
  interaction production lifecycle) still has UNVERIFIED acceptance criteria (hosted CI/UAT
  evidence, Entra/Google verification) — AC4 remains owner-side BLOCKED per prior attempts.
- L552 slice 2: CI on the new commit should now be green on `Coverage gate (publish-set floor
  + diff coverage)`; watch `test`, `coverage (Hive backend)`, `coverage (no services)` and
  `integration-scope` (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`,
  `wheel-imports`). Next slice: slice 3 (`rsi-canonical-work-consumer`, #50).
