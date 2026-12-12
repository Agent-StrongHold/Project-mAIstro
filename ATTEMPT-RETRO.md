# Attempt retro — lane L552 CI-repair (job 8d7fd7097fe94ed7b0b7fa7dc53695f6)

## What I tried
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
- CI on the new commit should now be green on `Coverage gate (publish-set floor + diff coverage)`;
  watch `test`, `coverage (Hive backend)`, `coverage (no services)` and `integration-scope`
  (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`, `wheel-imports`).
- Next slice in epic #552: slice 3 (`rsi-canonical-work-consumer`, #50) once slice 2 merges.
