# REPAIR-NOTES #564 round 4 — JS supply-chain policy gate red on GHSA-3924-r96c-gp9w (minimatch); lock refresh, no waiver

Branch `auto-564`, exact starting head
`76ab06f236a8edb8c2fbe5e611efa85a0ecd4b83` (worktree clean, confirmed by
`git status` and `git rev-parse HEAD`). 2026-12-05.

## The named failure and its actual root cause

The last merge-queue evaluation at this head failed
**JS supply chain (npm audit + GuardDog + policy gate)** — run 47455609088,
job 145468165524: `js dependency gate found policy violations` from
`scripts/js_dependency_gate.py`, after `npm audit` had exited **0** on all
three surfaces. Unlike round 1, the failing check is not the audit exit code:
`npm audit` was clean but the **policy gate's vulnerability-report half**
still had a finding.

Reproduced locally at this exact head (guarddog 3.2.0 from
`requirements-dev-tools.txt`, Python 3.12, the exact security.yml recipe):
fresh `npm audit --package-lock-only --json` reports for all three surfaces
(all exit 0), `scripts/js_guarddog_scan.py --output-dir …` (0 scan errors,
23/25/5 direct deps), then the exact policy-gate invocation — **exit 1** with
exactly one violation:

```
- packages/hive-conductor/frontend: 'minimatch' (['11.0.9', '3.1.5', '5.1.9'])
  has low advisory 'GHSA-3924-r96c-gp9w' with no exception — upgrade or triage
```

The advisory: `GHSA-3924-r96c-gp9w` — "Proto Key Bypasses Cache-Key Weighting
in minimatch's Shared Matcher Cache" (CWE-1321, prototype-pollution-flavored
cache-key bypass), **low**, CVSS 3.7, vulnerable range `>=11.0.6 <=11.0.9`.
The hive frontend lockfile resolved top-level `node_modules/minimatch` at
11.0.9 (dev-only, transitive via `@typescript-eslint/typescript-estree`'s
`^11.0.1`; minimatch appears in **no** `package.json`). `npm audit` reports
`fixAvailable: true` — a non-breaking fix exists inside the declared range —
and 11.0.10 is the first patched release.

Canvas and e2e audit reports carried **0 advisories**; the ci.yml `test` job's
audit gate covers the canvas surface only, so this gate was the sole blocker.

## Repair

`npm audit fix --package-lock-only` in `packages/hive-conductor/frontend`.
The resulting diff is exactly three lines — `minimatch` `11.0.9 -> 11.0.10`
(version, resolved URL, sha512 integrity) under `node_modules/minimatch`,
matching the unchanged `^11.0.1` requirement. No `package.json` changed, no
other lock entry moved. Per the round-1 precedent and both gates' written
policy (the waiver lists are for no-fix advisories only), the repair is the
lock refresh: `ALLOWED`, `VULNERABILITY_EXCEPTIONS` and `GUARDDOG_EXCEPTIONS`
gain nothing. minimatch is not a direct dependency of any surface, so the
GuardDog scan list and reports are unaffected by the bump.

## Validation (executed locally, not assumed)

- Fresh `npm audit --package-lock-only` on all three surfaces post-fix:
  **0 advisories at every severity**, exit 0 on each.
- The exact security.yml policy-gate invocation (audit + GuardDog reports,
  all three surfaces): **exit 0** — "ok: every tracked JS surface passes
  inventory, lock, license, provenance, typosquat, install-script,
  vulnerability, and malicious-package policy".
- `npm ci` in `packages/hive-conductor/frontend` against the updated lock:
  clean install, "found 0 vulnerabilities".
- `scripts/npm_audit_gate.py` over a fresh canvas `npm audit --json` report —
  the exact ci.yml `test`-job invocation — **exit 0**: "npm audit OK
  (0 advisories reported, all triaged in ALLOWED)".
- `uv run pytest tests/test_js_dependency_gate.py
  tests/test_npm_audit_gate.py tests/test_check_branch_protection.py -q`:
  **181 passed**. No test added or removed, so the suite inventory is
  untouched.
- `uv run ruff check .` / `uv run ruff format --check .`: pass.
- Vulture per-identity ledger, CI-exact arguments
  (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`):
  **exit 0** — 1208 reviewed → 1208 findings, nothing unbanked.

## Scope note

The #564 functional surface (branch-protection drift guard, apply-freeze
guard, required-checks verification) is unchanged by this round — all #564
acceptance evidence from rounds 1–3 stands at this head; this round only
clears the supply-chain gate that had gone red underneath it.
