# REPAIR-NOTES #564 round 1 — both JS audit gates red on GHSA-ghv9-86vm-4v8m (cross-spawn); lock refresh, no waiver

Branch `auto-564`, head before this round `bcb171ef7153` (worktree clean at
the exact starting head — the prior block's `.git/objects/32/2549… is empty`
corruption was repaired by the driver before this round started; `git status`
and `git rev-parse HEAD` confirm it). The previous attempt
(`aa8974b4…`) died on a provider 404 before making any edit. 2026-12-01.

## Named CI failures and their actual root cause

Both named failures from the last merge-queue evaluation are the same
advisory:

- **JS supply chain (npm audit + GuardDog + policy gate)** — run 46590234534,
  job 142446002687: `js dependency gate found policy violations` after
  `npm audit` exited 1 on `packages/hive-conductor/frontend` and
  `packages/maistro-canvas/frontend` (exit 0 on `packages/hive-conductor/tests/e2e`).
- **test** — run 46590234936, job 142446003519:
  `npm audit found advisories outside the triaged allowlist:
  GHSA-ghv9-86vm-4v8m (critical) cross-spawn` from
  `scripts/npm_audit_gate.py` over the canvas frontend.

The advisory: `GHSA-ghv9-86vm-4v8m` — "cross-spawn: Command injection on
Windows when spawning batch files", **critical**, CWE-78, vulnerable range
`>=7.0.0 <7.1.0`. Both frontends' lockfiles resolved `cross-spawn 7.0.6`
(transitive dev-only dependency of `eslint`, which declares `^7.0.6`).
`npm audit` reports `fixAvailable: true` — a non-breaking fix exists inside
the declared range — so per both gates' written policies
(`npm_audit_gate.py`: "Fix by upgrading the affected dependency"; the
waiver list is only for no-fix advisories) the repair is the lock refresh,
not a waiver. No waiver was added anywhere; `ALLOWED` stays empty and
`VULNERABILITY_EXCEPTIONS` gains nothing.

This is a **develop-borne** supply-chain landmine, not branch-borne: the
develop base (`44dfd8987`) carries the identical 7.0.6 pins, and lane
auto-1867 hit it independently and fixed it in `08099a72d` ("fix(1867):
upgrade cross-spawn 7.0.6 -> 7.1.2 in both npm locks"). That commit is not
in this branch's base; this round applies the same repair so the two lanes
converge on byte-identical lockfiles.

The `RuntimeError('Event loop is closed')` `##[error]` lines in the `test`
job log are the known-benign teardown noise already dispositioned in
`REPAIR-NOTES-35-ci-gate-repair.md` and `REPAIR-NOTES-2304-python-315-base-bump.md`
(log-scan annotations, not the failure — the failing verdict in that job is
the audit gate's exit 1).

## Repair

`npm audit fix --package-lock-only` in both frontends. The resulting diff is
exactly six lines per lockfile — `cross-spawn` `7.0.6 -> 7.1.2` (version,
resolved URL, sha512 integrity) under `node_modules/cross-spawn`, matching
`eslint`'s unchanged `^7.0.6` requirement. No `package.json` changed, no
other entry moved, and the hunks are byte-identical to auto-1867's
`08099a72d`, so the eventual cross-lane merge is a no-op.

## Validation (executed locally, not assumed)

- `npm audit --package-lock-only` on all three surfaces: **0 advisories at
  every severity** (hive exit 0, canvas exit 0, e2e exit 0 — e2e was already
  clean).
- `scripts/js_guarddog_scan.py --output-dir …` (guarddog>=3.2.0 installed
  from `requirements-dev-tools.txt`, Python 3.12 as in security.yml): all
  three surfaces scanned, **0 scan errors**, 23 direct deps on the hive
  surface; then `scripts/js_dependency_gate.py` with the full report set —
  the exact security.yml policy-gate invocation — **exit 0**: "ok: every
  tracked JS surface passes inventory, lock, license, provenance, typosquat,
  install-script, vulnerability, and malicious-package policy".
- `scripts/npm_audit_gate.py` over a fresh canvas `npm audit --json`
  report — the exact ci.yml `test`-job invocation — **exit 0**: "npm audit
  OK (0 advisories reported, all triaged in ALLOWED)".
- `npm ci` in both frontends against the updated locks: clean installs,
  "found 0 vulnerabilities"; `npm run lint` passes in both (exercising
  eslint, cross-spawn's consumer).
- `uv run ruff check .` / `uv run ruff format --check .`: pass (driver
  battery re-run at the new head).
- `uv run pytest tests/test_js_dependency_gate.py tests/test_npm_audit_gate.py
  tests/test_check_branch_protection.py -q`: **179 passed** — the #564
  surfaces stay green; no test was added or removed, so the suite
  inventory is untouched (`scripts/check-suite-inventory.py`: "ok: 21
  suite(s) match the recorded inventory").
- Vulture per-identity ledger (this round's CI-repair battery):
  `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — **exit 0**, 1210
  reviewed identities -> 1210 findings, nothing unbanked, so
  `quality/vulture-baseline.json` needed no amendment.
- `uv run python scripts/check-branch-protection.py` (offline): OK — 21
  declared contexts on develop, 35 on main, `autonomous-merge-admissibility`
  absent from both required sets per the recorded #564 decision.

## Live ruleset read-back re-confirmed (read-only, 2026-12-01)

`check-branch-protection.py --verify-rulesets` was run with a read-only
token against production GitHub — the same call `branch-protection-drift.yml`
makes on schedule. It exits 1 naming every residual declared/live
divergence, which is the detector's designed behavior ("a red run here is
the reconcile signal"), and every line it named is already recorded:

- the develop context deltas (9 live-required-but-undeclared, 6
  declared-but-not-live) and the merge-queue parameter drift
  (HEADGREEN vs ALLGREEN, 10/15 vs 3/3, wait 5 vs 2, timeout 90 vs 60)
  match `.github/live-merge-boundary.json` (read_at 2026-11-25) and
  `known_live_drift` entry-for-entry;
- `main`'s `autonomous-merge-admissibility` (live-required, undeclared,
  no producer) is recorded with reason and owner;
- on the trap #564 was filed about, the declared file and the live develop
  ruleset AGREE: `autonomous-merge-admissibility` is in neither required
  set.

The remaining live-policy reconciliation belongs to the policy owner (the
  issue thread's own disposition: "do not blindly apply the checked-in
  file") and requires live ruleset mutation — outside this branch's and
  this round's authority. No GitHub mutation was performed; the only
  network calls were the script's read-only Rulesets API GETs.

## Disposition

No gate was weakened and no ledger edited: the advisory is gone because the
vulnerable version is gone, which is what both gates' error messages asked
for. cross-spawn 7.1.2 is a dev-toolchain-only leaf (eslint), never shipped
in an image. No inventory-note delta: this round changes lockfiles and adds
no tests.
