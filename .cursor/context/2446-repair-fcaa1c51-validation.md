# CR-2446 repair round — validation at exact head `ea72a71bc23a`

2026-11-30. Branch `dependabot/npm_and_yarn/packages/maistro-canvas/frontend/jsdom-31.0.1`, head `ea72a71bc23a68e9d5e1399fda571e6470af962c`, base `e8340489c10c1a8a285331eff9b8d185e1e5310b`. Prior round (job `0ca87dd9`) validated but committed nothing; this round re-executed every claim at this head and commits this note as the durable record. No production code was changed — the sole tree delta vs develop is the bump itself (`package.json` jsdom `^29.1.0` → `^31.0.1` + regenerated `package-lock.json`, `git diff e8340489c..ea72a71bc --stat`).

## Local CI-parity gates (all executed here, CI's exact commands from `ci.yml:695-729`)

- `npm ci` (canvas frontend) → OK; `npm ls jsdom` → `jsdom@31.0.1` installed, deduped under `vitest@5.1.1`; "found 0 vulnerabilities".
- `npm run test:ci` (`ci.yml:720`'s exact gate) → **6 files / 84 tests passed** under jsdom 31.
- `npm run lint` → "Frontend ESLint clean; 53 baselined warning groups remain."
- `npm run build` → vite build OK ("✓ built in 355ms").
- `npm audit --json` + `python3 scripts/npm_audit_gate.py /tmp/npm-audit.json` → "npm audit OK (0 advisories reported, all triaged in ALLOWED)".
- `python3 scripts/check-frontend-accessibility.py` → "Frontend accessibility floors and reviewed HTML sink checks passed".
- `uv run ruff check .` → "All checks passed!"; `ruff format --check .` → clean (driver logs check-1/check-2 in job `fcaa1c51` agree).

## Pre-existing failure isolation (re-proven, not inherited)

`tests/renderingPipeline.test.js` fails **10/11** under **both** jsdom versions, with byte-identical failing-test name sets and identical first assertion error ("expected … 'All Azure edit deployments failed' but got 'RateLimitReached on 1-5'"):

- head `ea72a71bc` @ jsdom 31.0.1: 10 failed | 1 passed (executed here).
- develop `e8340489c` @ jsdom 29.1.1 (fresh `git archive` copy in `/tmp/jsdom29-verify`, `npm ci`): 10 failed | 1 passed, same names (executed here).

CI deliberately excludes the file: `test:ci = vitest run --exclude '**/node_modules/**' --exclude 'tests/renderingPipeline.test.js'` (`packages/maistro-canvas/frontend/package.json:11`, unchanged by this diff; used at `ci.yml:720`). The `test` script (`npm test`) is not run by any workflow for this surface. Not a jsdom-31 regression; fixing it is out of scope for a dev-dep bump.

## Sole CI red on the head: `integration-scope` — documented fail-closed race, all legs green

Check-run data captured 03:44Z in job `fcaa1c51` `dispatch-context.json` (head SHA `ea72a71bc2`): two waves ran on this SHA. Wave 1 (03:05:42-44Z) was cancelled en masse. The `integration-scope` aggregator started 03:05:47Z and failed ~15s in — before any wave-2 producer had concluded — so its poll saw only wave-1 **cancelled** runs and failed closed per its documented design (`integration-scope.yml` header comment: "every required check later concluded success" after the aggregator already died, in four prior incidents). Wave-2 conclusions on this SHA:

- `docker-build` → **success** (03:08:22Z)
- `hive-conductor-e2e` → **success** (03:08:27Z)
- `hive-conductor-e2e-ui` → **success** (03:07:42Z)

Scope for this PR's changed paths, re-executed: `uv run python scripts/ci_merge_group_scope.py --json <changed files>` → `{"docker_build": true, "hive_e2e": true, others false}`; required names per `scripts/check-integration-scope.py` (`docker-build`, `hive-conductor-e2e`, `hive-conductor-e2e-ui`) — exactly the three legs above, all success. Every other gate listed red by earlier rounds has a wave-2 success/skip on this SHA (Compliance registry, lint-and-type-check, postgres pg17/pg18, docker-rebuild-compare, security, sandbox-conformance, pr-base, workflow-lint, JS supply chain, CodeQL, Quality/* …). Clearing the aggregator needs a re-run, which this lane is prohibited from doing; no code change addresses it.

## Ledger and inventory

- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 0, "1210 reviewed identities → 1210 findings"; `git diff --numstat e8340489c..HEAD -- quality/` → empty. No ledger amendment needed or made.
- `uv run python scripts/check-suite-inventory.py` → "ok: 21 suite(s) match the recorded inventory". The inventory tracks pytest node IDs only (`docs/testing/inventory/baseline.json` has no frontend entries); this change adds no tests, so no inventory delta note is required.

## Residual risks

- Final CI roll-up on the head (aggregator re-run, `test` job and `Coverage gate` still `in_progress` at 03:44Z capture) is UNVERIFIED from here — evidence above shows every required leg green on this SHA.
- The pre-existing `renderingPipeline.test.js` breakage remains tracked nowhere visible to CI (it is excluded); out of scope here.
