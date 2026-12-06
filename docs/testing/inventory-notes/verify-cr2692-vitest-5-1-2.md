---
inventory-delta:
  tests/: +1
---

# verify-cr2692-vitest-5-1-2

CI-repair record for issue/PR #2692, branch
`dependabot/npm_and_yarn/packages/maistro-canvas/frontend/vitest-5.1.2`,
starting head `8c6fc8cc5b46545549306502ebf7930786052024` on develop base
`db31f602747f408e04e18e48485a75433bf3ddfe`. The dependabot commit bumps the
devDependency `vitest` from `^5.1.1` to `^5.1.2` in
`packages/maistro-canvas/frontend` (package.json one line; lockfile repins
vitest / @vitest/mocker / @vitest/spy with registry integrity hashes).

## The red gate and its measured cause

Check-runs at 8c6fc8cc show exactly one failure: **JS supply chain (npm audit
+ GuardDog + policy gate)**. Reproduced locally with CI's exact steps:

- `npm audit --package-lock-only --json` on all three tracked surfaces
  (hive-conductor/frontend, maistro-canvas/frontend, hive-conductor/tests/e2e)
  — all exit 0, zero advisories.
- `scripts/js_guarddog_scan.py` full direct-dependency scan (53 packages,
  GuardDog 3.2.0) — no scan errors.
- `scripts/js_dependency_gate.py` with the workflow's exact per-surface
  `--audit-report`/`--guarddog-report` arguments — exit 1 with the single
  finding: `GuardDog exception for 'vitest' / 'threat-filesystem-read' covers
  ('5.0.5', '5.1.0', '5.1.1') but the lockfile resolves ['5.1.2'] — a new
  version is a new finding`.

Re-triage evidence (not a guessed scanner finding): GuardDog scans of
vitest@5.1.1 and vitest@5.1.2 fire `threat-filesystem-read` on the identical
five benign literals — the `.env` serve deny-list (`VITE_DEFAULT_FS_DENY`)
and `process.env` define normalization — with a byte-identical match set and
no rule-set difference between the two versions.

## The repair

- `scripts/js_dependency_gate.py`: extend the owned, expiring
  `("vitest", "threat-filesystem-read")` exception's reviewed versions with
  `"5.1.2"` and record the measured re-review in its reason. Expiry unchanged
  (2027-11-04). The gate's version-binding mechanism is untouched — this is
  the ledger's designed re-triage path, not a weakening.
- `tests/test_js_dependency_gate.py`: new
  `TestVitestGuarddogExceptionBindsToRealLockfiles` (+1 test in `tests/`)
  binds the exception's reviewed versions to the versions the real lockfiles
  install, mirroring the license ledger's forward binding. Demonstrated red
  against the pre-repair ledger (fails with the 5.1.2 drift), green after.
  Scoped to vitest because other GuardDog exceptions are conditional
  (e.g. vite's `risky_new_dependency` only fires on vite@7's chain).

## Writer-executed validation

- `uv run pytest tests/test_js_dependency_gate.py -q` — full gate suite green
  (41 tests).
- `scripts/js_dependency_gate.py` with CI's exact arguments and freshly
  generated audit + GuardDog reports — exit 0.
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py` — green with this note.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — exit 0, 1201 reviewed
  identities -> 1201 findings; no Python `packages/*/src` surface touched, no
  ledger amendment needed (exact-debt-ledger was already success at this head).
- Bump functional proof: `npm ci` in `packages/maistro-canvas/frontend`
  (405 packages, vitest resolves to 5.1.2), then `npm run test:ci` —
  vitest 5.1.2 runs 6 files / 84 tests, all passed, exit 0.

inventory-delta: `tests/` +1 for the new lockfile-binding regression test;
no other suite's collection moves (the only other edits are a scripts/
ledger row and this note).