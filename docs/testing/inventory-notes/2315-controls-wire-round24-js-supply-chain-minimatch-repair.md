---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 24: JS supply-chain gate repaired at its evidence (CI repair lane)

CI at `62ab207ad69b` (run 47462729584, job 145491956145): all 85 check-runs
green except **`JS supply chain (npm audit + GuardDog + policy gate)` = failure**.
The same brief's "develop sync conflict" block was already resolved in round 21
(`fad39d9a58`): `origin/develop` is `a8d0eb89c566`, the merge base, and this
branch is 72 ahead / 0 behind — no re-merge was needed this round.

## Root cause (read from the job log, not guessed)

`gh api .../actions/jobs/145491956145/logs` — the npm audit step itself is
clean (all three surfaces report `audit exit 0`); the failure is the gate's
verdict step:

```
##[error]js dependency gate found policy violations:
  - packages/hive-conductor/frontend: 'minimatch' (['11.0.9', '3.1.5', '5.1.9'])
    has low advisory 'GHSA-3924-r96c-gp9w' with no exception — upgrade or triage
```

`GHSA-3924-r96c-gp9w` (minimatch ReDoS, low) began reporting against the
locked `11.0.9` after the last green evaluation; a patched `11.0.10` exists
and satisfies the declaring range, so per the gate's own contract the repair
is the upgrade, not a waiver (same shape as the round-9 `cross-spawn`
closure). Only `packages/hive-conductor/frontend` is affected — the canvas
and e2e surfaces audit clean.

## Repair

Lockfile-only bump `node_modules/minimatch` `11.0.9 -> 11.0.10` in
`packages/hive-conductor/frontend/package-lock.json` (version, resolved,
integrity — three lines). No `package.json` change, no gate, exception or
ledger edit.

## Evidence (executed locally at this tree)

| Command | Result |
|---------|--------|
| `npm audit --package-lock-only --json` in all three surfaces (post-fix) | exit 0, `total: 0` vulnerabilities in each |
| `git show HEAD:…frontend/package-lock.json` + `npm audit` on the committed state | exit 1, exactly 1 low: `minimatch GHSA-3924-r96c-gp9w` — the advisory CI reported |
| `js_dependency_gate.py` with the pre-fix audit report + live GuardDog reports | rc=1, byte-identical `::error::js dependency gate found policy violations:` header and minimatch/GHSA line — CI's failure reproduced |
| `js_dependency_gate.py` with post-fix audit reports (CI's exact 6-arg invocation) | rc=0 — `ok: every tracked JS surface passes inventory, lock, license, provenance, typosquat, install-script, vulnerability, and malicious-package policy` |
| `js_guarddog_scan.py --output-dir …` (guarddog per `requirements-dev-tools.txt`, 53 direct deps) | real reports, `"errors": {}` (empty) on every package, zero threat-rule findings |
| registry `dist.integrity` for `minimatch@11.0.10` vs the lockfile line | identical `sha512-L3/cjhQ5E6lft0VCp/2mO3Ic74RnutKy3rz7iGwp/…` |
| `npm ci --dry-run` in both frontends | rc=0 — lockfiles consistent with manifests post-bump |
| `npm audit --json` + `scripts/npm_audit_gate.py /tmp/npm-audit.json` (ci.yml's canvas step, exact commands) | rc=0 — `npm audit OK (0 advisories reported, all triaged in ALLOWED)` |
| `uv run pytest tests/test_js_dependency_gate.py tests/test_npm_audit_gate.py -q` | 55 passed |
| `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / already formatted (no Python changed) |

**Causality control:** the gate pass is produced by the lockfile change — the
identical gate run against the *pre-fix* audit report (captured from the
committed lockfile) fails with the same advisory id and header CI showed.

## Residual risks

- The hosted job re-runs `npm audit` live; a new advisory published after this
  repair fails it again for reasons this diff cannot address.
- GuardDog verdicts are registry-driven; a future rule release can light up a
  new `(package, rule)` pair that needs triage.
