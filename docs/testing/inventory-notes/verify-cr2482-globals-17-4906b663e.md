---
inventory-delta:
  packages/hive-conductor/backend/tests: +0
  packages/hive-conductor/tests/e2e: +0
---

# verify-cr2482-globals-17

Verification record for the CR-2482 repair lane (issue #2482, PR branch
`dependabot/npm_and_yarn/packages/hive-conductor/frontend/globals-17.14.0`) at
exact head `4906b663e1c3962dacdf56c81190b411686c0f26` on top of develop base
`e8340489c10c1a8a285331eff9b8d185e1e5310b`. The change under verification is a
single dependabot commit bumping the devDependency `globals` from `^16.5.0` to
`^17.14.0` in `packages/hive-conductor/frontend` (`package.json` one line,
`package-lock.json` entry repinned with registry integrity hash). It is a
development-only dependency consumed by exactly one file,
`packages/hive-conductor/frontend/eslint.config.js` (`globals.browser`); no
bundled runtime code imports `globals`. This note moves no test counts: the
delta block records the two hive-conductor pytest suites as unchanged, because
the commit touches no Python surface and no test file.

## Why this note exists

The previous lane round reported all acceptance evidence green but committed
nothing, so the repair round carried no durable in-repo record and the branch
was left byte-identical to the CI-validated dependabot commit. This note is
that record: an independent re-execution of the acceptance sweep at the same
head, plus the resolved state of the one red CI gate. The dependabot commit
itself is intentionally left untouched — amending validated lockfile content
would diverge the PR from the exact bytes its green producer runs executed.

## Writer-executed checks (all at 4906b663e1c3)

- `npm ci` (cwd `packages/hive-conductor/frontend`, `audit-level=high`) —
  **exit 0**: 342 packages installed, lock consistent with the manifest,
  `globals` resolves to 17.14.0 with valid integrity, "found 0
  vulnerabilities". Pre-existing EBADENGINE warning is `@redocly/openapi-core`
  wanting npm >= 9.5.0 under local npm 9.2.0 — unrelated to this bump.
- `npm run lint` — **exit 0**: "Frontend ESLint clean; 95 baselined warning
  groups remain" plus `check:keyboard` pass. This exercises the sole consumer
  (`globals.browser`, eslint.config.js:2,19) under the installed 17.14.0
  (verified via `require('globals/package.json').version`).
- `npm run build` — **exit 0**: `tsc -p tsconfig.json --noEmit`, `tsc -p
  tsconfig.node.json --noEmit`, then `vite build` (built in 517 ms).
- `uv run python scripts/check-frontend-accessibility.py` — **exit 0**
  ("Frontend accessibility floors and reviewed HTML sink checks passed").
- OpenAPI drift gate: `uv run python scripts/dump-hive-openapi.py` (255 paths,
  155 schemas), `npm run gen:api`, then `git diff --exit-code` on
  `src/api/types.gen.ts` — **no drift**.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — **exit 0**: 1210 reviewed
  identities -> 1210 findings, base e8340489c10c vs candidate 4906b663e1c3; no
  ledger amendment needed.
- Driver deterministic checks in the job directory: `uv sync --locked --extra
  dev` (216 packages), `uv run ruff check .` ("All checks passed!"), `uv run
  ruff format --check .` ("7532 files already formatted") — all exit 0.
- Scope determinism: `python3 scripts/ci_merge_group_scope.py --json` over the
  PR's changed paths yields exactly `docker_build/hive_e2e/wheel_imports =
  true`; the classification is invariant to adding this note file.

## CI evidence at this head (read-only API, captured 2026-11-30T04:03Z)

Every required integration-scope producer concluded success on attempt 2 at
4906b663e1c3: docker-build, hive-conductor-e2e, hive-conductor-e2e-ui,
wheel-imports. Also success: postgres (pg17, pg18), test, lint-and-type-check,
Compliance registry, cross-product-parity, docker-rebuild-compare,
exact-debt-ledger, JS supply chain, security, sandbox-conformance, pr-base,
workflow-lint, Quality gate. `durable-events`, `object storage (MinIO)` and
`strike-ladder` conclude skipped — that is the documented path-scoped policy
for a frontend-manifest-only change (the same classifier output as above), not
a failure.

## The integration-scope failure verdict is stale

Check-run 141604735615 (job log fetched read-only) resolved the required set
to exactly `["docker-build", "hive-conductor-e2e", "hive-conductor-e2e-ui",
"wheel-imports"]` and failed at 03:06:20Z with "docker-build is required by
integration scope but concluded cancelled": at push time 03:05:46Z all four
producers were cancelled by the workflow-level re-run race (completed_at <=
started_at), and the aggregator fail-closed on its first poll. All four
producers then concluded success on attempt 2 (wheel-imports 03:10:24Z,
e2e-ui 03:14:29Z, e2e 03:20:21Z, docker-build 03:26:33Z). The underlying
evidence set is therefore fully green; the failure verdict is a stale
aggregator artifact that clears on a workflow re-run or merge-queue entry — a
GitHub mutation this lane is prohibited from performing.

## Residual risks

- The stale integration-scope failure verdict until re-run (infra-only).
- "Coverage gate (publish-set floor + diff coverage)" was still in_progress at
  capture time (~38 min after the last coverage producer finished); its inputs
  are the coverage producer jobs, all of which concluded success. Its verdict
  is independent of this bump's surfaces (no Python coverage-affecting change).

inventory-delta note: recorded as +0 for the two hive-conductor suites because
the verified commit cannot move pytest collection — it touches only
`package.json`/`package-lock.json` under `packages/hive-conductor/frontend/`.
