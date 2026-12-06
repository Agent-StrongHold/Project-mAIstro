# CR-2694: eslint 9→10 bump is BLOCKED by plugin peer dependencies

## Summary

Dependabot PR #2694 bumps `eslint` from 9.39.5 to 10.16.0 in
`packages/hive-conductor/frontend`. This is a **semver-major** bump and the
frontend ESLint plugin ecosystem does not yet support ESLint 10.

## Evidence

```
$ npm ci
npm ERR! peer eslint@"^3 || ^4 || ^5 || ^6 || ^7 || ^8 || ^9" from eslint-plugin-jsx-a11y@6.10.2
npm ERR! Conflicting peer dependency: eslint@9.39.5
npm ERR! Fix the upstream dependency conflict, or retry with --force or --legacy-peer-deps
```

### Plugin compatibility matrix (queried 2026-12-06)

| Package | Latest | eslint 10 in peerDeps? |
|---------|--------|------------------------|
| eslint-plugin-jsx-a11y | 6.10.2 | ❌ `^3‥^9` |
| eslint-plugin-react | 7.37.5 | ❌ `^3‥^9.7` |
| eslint-plugin-no-unsanitized | latest | ✅ `^9 ‖ ^10` |
| eslint-plugin-react-hooks | latest | ✅ `^3‥^10` |
| eslint-plugin-react-refresh | latest | ✅ `^9 ‖ ^10` |
| typescript-eslint | 8.74.0 | ✅ `^8.57 ‖ ^9 ‖ ^10` |
| @eslint/js | 10.0.1 | ✅ `^10` (but package.json still pins `^9.39.5`) |

### Two independent blockers

1. **eslint-plugin-jsx-a11y** and **eslint-plugin-react** have no published
   version with `eslint@^10` in their peerDependencies. `npm ci` fails
   ERESOLVE before any lint or build step can run.
2. **@eslint/js** is pinned at `^9.39.5` in package.json; the ESLint 10-compatible
   version is `10.0.1` (different major). Even if the plugins were fixed, the
   `@eslint/js` bump was not included in this dependabot PR.

## Prior attempt diagnosis

Job `54d46063bfc5482bb22d161ac4102d02` ran only Python validation checks
(`uv sync`, `ruff check`, `ruff format`) — all trivially passed since this is a
JS-only change. It never tested `npm ci` or the frontend CI gate
(`npm ci && npm run lint && npm run build` in `.github/workflows/ci.yml:727`),
and exited without emitting a `MAISTRO_RESULT`.

## Recommended action

Close this PR with `@dependabot ignore this major version`. Re-open the ESLint 10
upgrade only after:
- `eslint-plugin-jsx-a11y` publishes a version supporting eslint 10
- `eslint-plugin-react` publishes a version supporting eslint 10
- `@eslint/js` is simultaneously bumped to `^10.0.1`

## Affected CI gate

`.github/workflows/ci.yml` line 727:
```yaml
- run: npm config set audit-level=high && npm ci && npm run lint && npm run build
  working-directory: packages/hive-conductor/frontend
```

Gate C (`gate-c.yml`) is **unaffected** — it builds the Python-only
`maistro-engine` Docker image and never touches the frontend.
