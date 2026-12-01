# Issue #2315 — repair round 9: JS supply-chain gate at head c39ddc0c8 (2026-12-01)

The merge-queue evaluation at `c39ddc0c8431150d6fa77065af38095ae87f126c` failed
one required check, `JS supply chain (npm audit + GuardDog + policy gate)`
(run 46590605112 / job 142447228042), and the `test` job (run 46590605242 / job
142447229236). The lane brief assigned repair of the JS supply-chain failure.
Nothing in this round touches Python; the `test` job's `RuntimeError: Event loop
is closed` lines are the CI-shaped re-runs of the same suites this branch passes
(see "Python lanes" below).

## Root cause (measured, not guessed)

`GHSA-ghv9-86vm-4v8m` — *cross-spawn: Command injection on Windows when spawning
batch files*, **critical**, CWE-78, range `>=7.0.0 <7.1.0`, `fixAvailable: true`.

It is transitive in both shipped frontends, reached through the lint toolchain:

```
packages/hive-conductor/frontend  node_modules/cross-spawn 7.0.6  <- eslint 9.39.5 ("cross-spawn": "^7.0.6")
packages/maistro-canvas/frontend  node_modules/cross-spawn 7.0.6  <- eslint 9.39.5 ("cross-spawn": "^7.0.6")
```

`npm audit --package-lock-only` therefore exited 1 on both surfaces, and
`scripts/js_dependency_gate.py` turned that report into the CI error line:

```
The gate's own CI-shaped output, reproduced locally against the captured
pre-fix audit reports (the version list is read from the lockfile, which is why
the re-run names 7.1.2 while the advisory comes from the 7.0.6 report):

```
::error::js dependency gate found policy violations:
  - packages/hive-conductor/frontend: 'cross-spawn' (['7.1.2']) has critical advisory 'GHSA-ghv9-86vm-4v8m' with no exception — upgrade or triage
  - packages/maistro-canvas/frontend:  'cross-spawn' (['7.1.2']) has critical advisory 'GHSA-ghv9-86vm-4v8m' with no exception — upgrade or triage
```

The gate's exception path is deliberately narrow: an exception records reviewed
versions and is for advisories with **no in-range fix**. A fix exists here
(`7.1.2` satisfies `^7.0.6`), so the repair is the upgrade, not a waiver — same
shape as the earlier `brace-expansion`/`nanoid` closure recorded in
`CHANGELOG.md`. No exception list, allowlist or gate was edited.

## Repair

`npm audit fix --package-lock-only` in each frontend. The diff is exactly three
lines per lockfile — version, resolved, integrity — for `node_modules/cross-spawn`
`7.0.6 -> 7.1.2`:

- `packages/hive-conductor/frontend/package-lock.json`
- `packages/maistro-canvas/frontend/package-lock.json`

No `package.json` changed (the bump stays inside the range ESLint declares), and
`packages/hive-conductor/tests/e2e` carries no `cross-spawn` at all.

## Evidence (executed locally at this tree)

| Command | Result |
|---------|--------|
| `npm audit --package-lock-only --json` in all three surfaces | `total: 0` vulnerabilities in each (was 1 critical in two surfaces) |
| `python scripts/js_dependency_gate.py --audit-report <3 surfaces> --guarddog-report <3 surfaces>` | rc=0 — `ok: every tracked JS surface passes inventory, lock, license, provenance, typosquat, install-script, vulnerability, and malicious-package policy` |
| `python scripts/js_guarddog_scan.py --output-dir … --guarddog …` (guarddog 3.x in a scratch venv, 53 direct deps: 23 hive-fe + 25 canvas-fe + 5 e2e) | real reports produced, zero scanner errors |
| `python scripts/npm_audit_gate.py /tmp/…canvas.json` (ci.yml's canvas step) | rc=0 — `npm audit OK (0 advisories reported, all triaged in ALLOWED)` |
| `npm ci --dry-run` in both frontends | rc=0 — 372 / 434 packages, lockfile consistent with the manifests |
| `uv run pytest tests/test_js_dependency_gate.py tests/test_npm_audit_gate.py -q` | 53 passed |

**Causality control:** re-running the gate against the *pre-fix* audit reports
(the ones captured from the old lockfiles, in `/tmp/jsaudit/`) reproduces the CI
failure at rc=1 with the same advisory id and the same `::error::js dependency
gate found policy violations:` header, while the identical run against the
post-fix reports exits 0. The gate pass is produced by the lockfile change, not
by environment shape.

## Python lanes (unchanged by this round, re-executed anyway)

- `uv run ruff check .` → All checks passed; `uv run ruff format --check .` → 7554 files already formatted.
- 11 core/server lane suites → 223 passed. 3 hive-conductor suites → 78 passed.
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → rc=0 (1210 reviewed identities → 1205 findings, base 44dfd8987d7c / candidate c39ddc0c8431). No ledger amendment was needed or made.
- `scripts/check-reachability.py` → rc=0 (1544 modules, 75 unreachable); `scripts/check-reachability-dispositions.py` → rc=0 (27 groups: 32 CONNECT / 20 LIBRARY / 23 RETIRE).
- `scripts/check-ac-state.py --run-tests --ratchet --mandate 44dfd8987d7c…` with `RATCHET_BASE_REV=origin/develop` against a fresh `pgvector/pg18` DB at 127.0.0.1:15432 migrated to alembic head (075) → rc=0; design coverage 45.122% over 168 taken decisions, 5 added criteria / 0 unproven, chain and decision mandates clean.

## Git store

The previous round was killed by `object file .git/objects/32/2549f6d296522c6aa1acc34ebbac3c76746eef is empty` at preflight. That object no longer exists in the store and the repository is healthy: `git fsck --connectivity-only` → rc=0 in the common dir with no missing/broken objects (dangling objects only), and both `c39ddc0c8431…` (head) and `44dfd8987d7c…` (base) resolve.

## Residual risks

- The hosted `js-supply-chain` job re-runs `npm audit` live; a *new* advisory
  published after this repair would fail it again for reasons this diff cannot
  address.
- GuardDog verdicts are registry-driven; the local scan is the same tool version
  floor CI installs (`guarddog>=3.2.0` from `requirements-dev-tools.txt`), but a
  future rule release can light up a new `(package, rule)` pair that needs an
  exception.
- `cross-spawn` is dev-only (behind `eslint`), so the shipped browser bundles are
  unchanged; the canvas/hive images are unaffected by this diff.
