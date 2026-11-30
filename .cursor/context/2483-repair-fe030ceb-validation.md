# #2483 repair round — validation log (2026-11-30, job `fe030cebfa584beea658daf87fba060c`)

Lane CR2483. Head unchanged this round: `92a791dd18c8` (dependabot commit,
= PR #2483 head as dispatched), tree clean before this note, base
`e8340489c10c` (develop) is the direct parent. The PR is a semver-patch
dependabot bump: `react-router-dom` `^7.9.5`→`^7.18.6` in
`packages/hive-conductor/frontend/package.json` plus lockfile regeneration
(`react-router-dom` and `react-router` 7.18.5→7.18.6, npm license metadata
added for `cookie`/`react-router`/`react-router-dom`/`set-cookie-parser`).
No production code changed this round; this note is the only edit.

## Prior attempt (job `b68f02c75718481c975a18121db79380`)

Died on provider 429 rate-limit after running only the deterministic checks
(all rc=0). No tree changes to salvage; worktree was clean at `92a791dd18c8`.

## Failing gate: `integration-scope` — diagnosed as transient check-suite race

Only genuine red on head SHA (from `dispatch-context.json` check-runs rollup):
`integration-scope` conclusion **failure**, started 03:06:10Z, completed
03:06:22Z (12 s — far too fast for the 245-min evidence timeout, so it failed
on already-present non-success evidence, not starvation).

Evidence (check-run id → name/conclusion/suite):
- suite `125359337661` (created 03:05:47Z, seconds after the head push at
  03:05:39Z): `hive-conductor-e2e-ui` 141604749326, `hive-conductor-e2e`
  141604749475, `docker-build` 141604750020, `wheel-imports` 141604750300 —
  all `completed/cancelled` **within the same second they were created**
  (instantly-superseded duplicate suite).
- suite `125359338960` (started 03:09:16Z+): same four names concluded
  **success** on the identical SHA (`docker-build` 141605716701,
  `hive-conductor-e2e` 141605716636, `hive-conductor-e2e-ui` 141605716631,
  `wheel-imports` 141605716743).

Root cause: `.github/workflows/integration-scope.yml` "Wait only for required
specialized CI evidence" keeps, per required name, the check-run with the
**highest id**; at aggregator poll time (03:06:10–03:06:22Z) the only runs in
existence for the four required names were the cancelled suite `…661` set —
the successful `…960` runs did not exist yet (first started 03:09:16Z). The
aggregator therefore failed closed on `concluded cancelled`, exactly per its
documented same-SHA supersession rule. All four required legs later succeeded
on the same SHA, so a fresh aggregator run resolves green; re-triggering CI is
a GitHub mutation and is out of worker permissions. **No gate or workflow edit
was made** — the fail-closed behavior worked as designed.

Required-leg resolution replayed locally (CI's exact pipeline):
`git diff --no-renames --name-only e8340489c...HEAD` → the two frontend
manifest files; `python3 scripts/ci_merge_group_scope.py --json <paths>` →
`{"docker_build": true, "durable_events": false, "hive_e2e": true,
"object_storage": false, "postgres": false, "strike_ladder": false,
"wheel_imports": true}`; `scripts/check-integration-scope.py --event-name
pull_request --required-json` → `["docker-build", "hive-conductor-e2e",
"hive-conductor-e2e-ui", "wheel-imports"]` — matching the four names above.

## Local validation at `92a791dd18c8` (all executed this round)

- `npm ci` (frontend) → rc=0, 342 packages: lockfile↔package.json fully
  consistent (`npm ci` fails on any inconsistency).
- Lockfile integrity `sha512-a8JzFsKEY3EY9QL7t4T1b1OhuY0ngEfwMzXQNgBO/…`
  matches live registry: `npm view react-router-dom@7.18.6 dist.integrity`
  → identical string.
- `npm ls react-router-dom react-router` → `7.18.6` / `7.18.6`.
- `npm run build` (tsc app + tsc node, then vite build) → rc=0, built in 615 ms.
- `npm run lint` (ESLint + keyboard-controls check) → rc=0 ("Frontend ESLint
  clean; 95 baselined warning groups remain", pre-existing baseline).
- No other frontend in the monorepo depends on `react-router-dom`
  (grep over `packages/*/package.json`).
- Deterministic gates re-run: `uv run ruff check .` → "All checks passed!";
  `uv run ruff format --check .` → "7532 files already formatted".
- `uv sync --locked --extra dev` → rc=0 (driver check-0.log; env already synced).

## Inventory / ledger

No tests added or changed → no `docs/testing/inventory-notes/` delta required.
`exact-debt-ledger` is green on CI for this head (no Python change at all), so
no `quality/vulture-baseline.json` amendment was needed.

## Residual action (maintainer, not this worker)

Re-run the failed `integration-scope` job (or push any trigger) so the
aggregator repolls and observes the already-successful required evidence.
