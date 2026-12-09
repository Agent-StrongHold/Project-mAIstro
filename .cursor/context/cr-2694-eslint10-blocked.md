# CR-2694: eslint 9→10 bump reverted — plugin ecosystem does not support ESLint 10

## Resolution (2026-12-06, repair round 2)

The Dependabot bump of `eslint` 9.39.5 → 10.16.0 in
`packages/hive-conductor/frontend` is **unlandable**: the frontend ESLint
plugin ecosystem has no ESLint-10-capable release. The bump (and its lockfile)
has been reverted to the develop base state on this branch, so the branch
carries only this documentation note and every CI gate returns to the
develop-green state. Re-open the major bump only after the "Reopen
conditions" below hold.

## Root cause (verified locally with CI-exact tooling)

`npm ci` run with npm 10.9.11 (the npm bundled with the node 22 CI runner)
fails ERESOLVE on the bumped lockfile:

```
npm error Could not resolve dependency:
npm error peer eslint@"^3 || ^4 || ^5 || ^6 || ^7 || ^8 || ^9" from eslint-plugin-jsx-a11y@6.10.2
npm error Conflicting peer dependency: eslint@9.39.5
npm error Fix the upstream dependency conflict, or retry
npm error this command with --force or --legacy-peer-deps
```

`eslint-plugin-react@7.37.5` (`^3…^9.7`) conflicts one conflict later.
Registry check 2026-12-06: **no version of either plugin accepts
`eslint@^10`** — `eslint-plugin-jsx-a11y` has published nothing since
6.10.2 (2024-10-26) and has no prerelease line; `eslint-plugin-react`'s
latest is 7.37.5 (2025-04-03) and its `next` dist-tag (7.8.0-rc.0) is an
ancient `^3 || ^4` line. Peer overrides or `--legacy-peer-deps` would force
what npm itself calls "an incorrect (and potentially broken) dependency
resolution" — that is a hidden gate weakening, not a fix.

### Plugin compatibility matrix (queried 2026-12-06, npm registry)

| Package | Latest | eslint 10 in peerDeps? |
|---------|--------|------------------------|
| eslint-plugin-jsx-a11y | 6.10.2 | ❌ `^3…^9` |
| eslint-plugin-react | 7.37.5 | ❌ `^3…^9.7` |
| eslint-plugin-no-unsanitized | 4.1.5 | ✅ `^9 ‖ ^10` |
| eslint-plugin-react-hooks | 7.1.1 | ✅ `^3…^10` |
| eslint-plugin-react-refresh | 0.5.8 | ✅ `^9 ‖ ^10` |
| typescript-eslint | 8.74.0 | ✅ `^8.57 ‖ ^9 ‖ ^10` |
| @eslint/js | 10.0.1 | ✅ `^10` (branch still pins `^9.39.5`; needs a simultaneous bump) |

## Why all eight red gates share this one cause

The PR-head check runs (commit 96385a5c8efc) failed: `docker-build`,
`hive-conductor-e2e-ui`, `hive-conductor-compose-durability`,
`hive-conductor-e2e`, `test`, `Container scan + SBOM + cosign`,
`integration-scope`, `Gate C — canonical clean install`. Every one of them
installs or builds the hive-conductor frontend from this lockfile:

- `.github/workflows/ci.yml:727` — `npm ci && npm run lint && npm run build`
  (the `test` job's frontend leg).
- `packages/hive-conductor/Dockerfile` frontend stage —
  `RUN npm ci --audit-level=high` + `RUN npm run build`. Every failing
  container/compose/e2e/scan job consumes this image build.
- `docker-compose.yml:313-316` — the `hive-conductor` service builds from
  that Dockerfile, and Gate C's `./install.sh` brings the compose stack up,
  so Gate C failed on the same frontend stage. (Correction to the earlier
  revision of this note, which claimed Gate C is unaffected: Gate C's
  compose build includes the frontend stage and did fail on the bump.)
- `security.yml` "Build frontend license surfaces" — `npm ci` +
  `npm run build` on both frontends.

`integration-scope` failed as the aggregator over the required legs above.

## Local proof of the repair (this branch, after the revert)

- `npm ci` (npm 10.9.11, `audit-level=high`) — exit 0, 0 vulnerabilities.
- `npm run lint` — "Frontend ESLint clean; 93 baselined warning groups
  remain", keyboard check passed, exit 0.
- `npm run build` — tsc + vite build, exit 0.
- `docker build -f packages/hive-conductor/Dockerfile --target frontend .`
  — exit 0 (the exact stage every failing container gate builds).
- `scripts/ci_merge_group_scope.py` on the final branch diff
  (`.cursor/context/cr-2694-eslint10-blocked.md` only): no specialized legs
  required (`docker_build/hive_e2e/…` all false);
  `scripts/check-integration-scope.py --required-json` → `[]`.

## Reopen conditions

- `eslint-plugin-jsx-a11y` publishes a version whose peerDependencies accept
  `eslint@^10`.
- `eslint-plugin-react` publishes a version whose peerDependencies accept
  `eslint@^10`.
- `@eslint/js` is bumped to `^10.0.1` in the same change (it is a separate
  major; this Dependabot PR does not include it).

Until then, close this PR upstream with `@dependabot ignore this major
version` (eslint, packages/hive-conductor/frontend).

## Update (2026-12-08, repair round 3): branch synced, residual red is CI-external

At head `b40bb84f9b7` the hosted CI run (48122324517) showed every gate
**success** except two, and neither is reachable from this branch's diff:

- `coverage (registry + extension suites)` (job 147675971124) failed after
  **17 seconds** (18:02:43 → 18:03:00Z) with `##[error]fetch failed` — a
  network-step death during checkout/setup, long before the first of its
  three pytest legs could start. The branch diff at that head was this note
  only; no change of ours is in that job's measured set.
- `Coverage gate (publish-set floor + diff coverage)` (job 147701242291)
  failed solely as the downstream consequence: its fail-closed dependency
  evaluator (`scripts/check_ci_job_results.py`) emitted
  `coverage-registry-ext: dependency did not succeed`.

Local proof on this branch (repair round 3):

- The producer job's three legs were executed with CI-exact arguments
  (`.github/workflows/quality.yml`, `coverage-registry-ext`): registry leg
  366 passed, ext-harness leg 273 passed, ext-sdk leg 147 passed — all exit 0.
- `scripts/check_ci_job_results.py` was exercised both ways: a synthetic
  needs-set with `coverage-registry-ext: failure` reproduces the exact CI
  error line; the identical set with all `success` prints
  `All 7 required dependency jobs succeeded` and exits 0. The gate is
  correct and passes whenever its producers succeed.
- Branch merged `origin/develop` (`1c4572cbae`) with no conflicts; the
  branch's unique diff remains this note only, and
  `packages/hive-conductor/frontend/package.json` + lockfile are identical
  to develop (`"eslint": "^9.39.5"`).

The residual red is a transient runner/network failure, not a defect in
this branch; a re-run of the coverage producer on an updated head is the
correct resolution.

## Update (2026-12-09, repair round 4): all 84 hosted checks green at current head

At head `db24f5944b` (the branch merged develop `a221778486` plus earlier
cleanup), the hosted CI check-runs captured 2026-12-09T06:12Z show **all 84
check-runs completed with `success` or `skipped` — zero failures**,
including every gate that was red in earlier rounds:

- `coverage (registry + extension suites)` — success (04:20:31Z).
- `Coverage gate (publish-set floor + diff coverage)` — success (04:49:01Z).
- `Container scan + SBOM + cosign` — success (04:40:44Z).
- `Gate C — canonical clean install` — success (04:22:35Z).
- `test` — success (05:10:31Z).
- `exact-debt-ledger`, `integration-scope`, `block` — success.

The only non-terminal item is the `gates-ran` commit status, still
**pending** ("Required execution evidence is still arriving", runs
48231323338 / 48233993202). Pending is not failed; it resolves when the
workflow stamps its summary. That pending status — not any red gate — is
what the merge-queue evaluation reported as "commit status not
successful".

Local re-proof on this branch (repair round 4, head `db24f5944b`):

- All three `coverage-registry-ext` producer legs re-run with CI-exact
  arguments: registry leg **366 passed**, ext-harness leg **273 passed**,
  ext-sdk leg **147 passed**, combined coverage run exit 0.
- `scripts/check_ci_job_results.py` re-exercised both ways with the
  7-job CI needs-set: all-`success` → "All 7 required dependency jobs
  succeeded", exit 0; `coverage-registry-ext: failure` → the exact CI
  error line, exit 1 (fail-closed preserved).
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `packages/hive-conductor/frontend/package.json` and lockfile remain
  byte-identical to develop (`"eslint": "^9.39.5"`); the branch-unique
  diff is this note only.

Conclusion: the branch is green at the current head; the residual
`gates-ran` pending status is workflow-internal timing, not a repairable
defect in this tree.

## Update (2026-12-09, repair round 5): the pending `gates-ran` was structural, and is repaired

**The round-4 conclusion above was wrong and is superseded.** The pending
status was not timing: nothing else was going to arrive. Replaying the
publisher's own evaluator (`scripts/check-gates-ran.py --require-complete
--base-branch develop --event-name pull_request --changed-files <measured
1-file envelope>`) against the 84 check-runs captured at head `cd2ac6188b`
reproduces the hosted verdict exactly — exit 2, **`not present yet (1):
Mutation gate (changed critical lines)`** — and the last publisher run
(07:10:39Z) executed *after* the final producer (`test`, 07:10:16Z) had
completed, so no later run could ever flip it.

Root cause: the `mutation` workflow has a `pull_request.paths:` filter and
this PR's surviving diff (`.cursor/context/cr-2694-eslint10-blocked.md`)
matched none of its 16 entries, so GitHub never created the Mutation
check-run. That is the same producer-absence failure mode repaired seven
times before (#2120, #2371, #2432, #2345, #2450, #2442/#2485, #2568), whose
doctrine is written in `.github/workflows/mutation.yml` itself: *the repair
is trigger coverage, not evaluator leniency*.

Repair (this round, on top of head `cd2ac6188b`):

- `.github/workflows/mutation.yml`: added `.cursor/context/**` to the
  `pull_request.paths` filter with the class motivation (the repo's
  documented durable-notes surface per AGENTS.md; 151 tracked files, 38
  develop commits, zero `.py`; job pathspec stays `-- packages`, so
  zero-overlap by construction).
- `tests/test_mutation_targets.py`: `TestAgentContextPrSurfacesStillTrigger`
  (+4) — entry exists and matches the envelope at any depth, surface exists,
  zero-overlap is structural, the new glob alone is class-scoped (does not
  reach `.cursor/rules/`, `.cursor/agents/`, `.cursor/context.md`, root
  `README.md`).
- `tests/test_check_required_checks.py`: `TestPathsFilters.SHIPPED` updated
  under review (+ `.cursor/context/**`, lineage docstring extended) and a
  `test_agent_context_notes_are_inside_the_mutation_producer_trigger` replay
  under GitHub match semantics with wrong-reason guards (+1).
- `docs/testing/inventory-notes/cr2694-mutation-trigger-agent-context-surfaces.md`
  (`inventory-delta: tests/: +5`).

Evidence for this round:

- Evaluator flip: real payload → exit 2 (mutation row absent, 77/78
  present); same payload + a synthetic successful mutation check-run → `ok:
  all 78 required check(s) ran on this head`, exit 0.
- Regression proof: pre-repair filter (`git show HEAD:.github/workflows/
  mutation.yml`, 16 entries) does not match the envelope under either match
  model; post-repair (17 entries) is a pure addition with no duplicates.
- Producer zero-overlap path executed as the `pr-gate` job will: trusted
  baseline present at merge-base `a221778486`; 0 changed files under
  `packages/`; `mutation_critical.py --changed-from` exit 0, empty TSV
  (`overlap=none`); `--validate` exit 0; toolchain import ok → job success.
- `uv run pytest tests/test_mutation_targets.py
  tests/test_check_required_checks.py -q`: 133 passed (128 before, +5);
  `tests/test_check_gates_ran.py tests/test_gates_ran_publisher_contract.py`:
  94 passed.
- Gates run locally, all exit 0: `uv run ruff check .`, `uv run ruff format
  --check .`, `scripts/check-required-checks.py` (83 PR checks),
  `scripts/check-suite-inventory.py` (21 suites),
  `scripts/check-test-duplicates.py`, `scripts/check-workflow-inventory.py`
  (35 workflows), `scripts/check-branch-protection.py`,
  `scripts/check-compliance.py`, actionlint 1.7.7 + shellcheck (CI-exact),
  and the vulture ratchet with CI-exact arguments (1196 → 1196 against base
  `a221778486`).

Consequence to expect on the first post-push run: because the diff now
touches a workflow file, `ci_merge_group_scope.py` classifies
`docker_build: true`, so the `docker-build` leg leaves the skipped set and
runs for real. It is not at risk from this diff: no build input differs
from develop (the only non-docs/tests file is `mutation.yml`), and
`docker-build` is `success` on develop head `a221778486` itself
(02:30:52Z→02:48:13Z and 03:10:33Z→03:27:35Z, read back 2026-12-09).

The eslint 9→10 bump itself remains reverted and unlandable (see the
plugin matrix above); this round changes nothing about that decision.

