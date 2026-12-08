---
inventory-delta:
  tests/: +3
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

## Second repair round: the re-triage shipped no evidence

That claim was true but unreachable from the tree.
`tests/fixtures/guarddog/README.md` records the convention #2696 established:
the PR that appends a version to a `versions` tuple ships the scan that version
was read out of, and `TestGuardDogExceptionsBindToScanEvidence` replays the gate
over it offline. The first round appended `"5.1.2"` with the rationale written
into the row's prose and **no committed report**, and the binding class was
hardcoded to `VITE_RECORDED = ("8.3.8", "8.4.0")` — so nothing local could
re-measure the vitest re-triage, and a vitest bump could not be checked the way
a vite bump can.

Measured again here, at head `5892b4f1cd7dabafd94a21624671a3e4b1c47eac` on
develop base `b6fde2b834d134ec7bdbce3a3afd770bcdcf6c25`, GuardDog 3.2.0 with the
scanner's exact flags:

- `guarddog npm scan vitest -v 5.1.1 --no-sandbox --output-format json`, and the
  live `scripts/js_guarddog_scan.py` pass over this checkout's lockfiles (53
  direct dependencies, zero scan errors), both fire exactly one threat rule —
  `threat-filesystem-read`, 5 hits — with an equal rule/hit multiset and equal
  `risk_score`, and the five (match, code, message) triples are identical; only
  the hashed chunk names move (`cli-api.D6E8EtSi.js` -> `cli-api.9v9AxcPO.js`,
  `index.ER9afepi.js` -> `index.6pLw0FLK.js`), the same shape #2696 recorded for
  vite.
- The committed 5.1.2 report replayed through `check_guarddog_report` is clean
  against this branch's ledger and produces one finding against the pre-repair
  ledger at `b6fde2b8` — `GuardDog exception for 'vitest' /
  'threat-filesystem-read' covers ('5.0.5', '5.1.0', '5.1.1') but the lockfile
  resolves ['5.1.2'] — a new version is a new finding` — CI's red, reproduced
  from a committed artifact.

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
- `tests/fixtures/guarddog/vitest-5.1.1.json`, `vitest-5.1.2.json` (second
  round): the verbatim GuardDog 3.2.0 reports the re-triage above was read out
  of, wrapped in the merged per-surface shape with `path` redacted.
- `tests/test_js_dependency_gate.py` (second round,
  `TestGuardDogExceptionsBindToScanEvidence`): driven by `RECORDED` /
  `RECORDED_SURFACE` tables instead of vite-only constants, so every recorded
  `(package, version)` gets the four existing bindings; plus two new node IDs —
  `test_table_and_committed_reports_agree` (fixture directory and table match in
  both directions, so evidence cannot be dropped while the other assertions loop
  over nothing) and `test_version_append_without_evidence_is_a_finding` (the
  committed scan against a row lacking `5.1.2` yields CI's exact finding, so the
  suite is provably red against the regression it names).
- `tests/fixtures/guarddog/README.md`: vitest provenance and the table step for
  the next bump.

## Writer-executed validation

- `uv run pytest tests/test_js_dependency_gate.py -q` — 48 passed (46 before
  this round; +2 node IDs).
- Red-proof: moving `vitest-5.1.2.json` out of the fixtures directory fails the
  six fixture-dependent node IDs in `TestGuardDogExceptionsBindToScanEvidence`
  (the seventh, `test_no_row_names_a_package_no_surface_installs`, reads only
  the ledger); restoring it turns them green again.
- `scripts/js_dependency_gate.py` with CI's exact arguments and freshly
  generated audit + GuardDog reports — exit 0.
- `uv run ruff check .` and `uv run ruff format --check .` — clean.
- `uv run python scripts/check-suite-inventory.py --suite tests/` — ok: 7352
  collected node IDs against baseline plus this note's `+3`.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — exit 0, 1201 reviewed
  identities -> 1201 findings; no Python `packages/*/src` surface touched, no
  ledger amendment needed (exact-debt-ledger was already success at this head).
- Bump functional proof, re-run here at `5892b4f1` with CI's canvas-frontend
  steps (`npm config set audit-level=high && npm ci && npm run test:ci`, then
  `npm run lint`, `npm run build`, `scripts/npm_audit_gate.py`): `npm ci` added
  396 packages on linux/x64 and vitest resolved to **5.1.2**; `npm run test:ci`
  printed `RUN v5.1.2` with 6 files / 84 tests passed (exit 0); `npm run lint`
  clean; `npm run build` succeeded; `npm audit --json` reported 0 advisories and
  `scripts/npm_audit_gate.py` exited 0. (Node 24.23.0 / npm 11.21.3 here, CI uses
  Node 22; the first round recorded 405 packages on that toolchain.)
- Re-verified at the develop-synced head: `npm audit --package-lock-only --json`
  exits 0 with zero advisories on all three surfaces, `python3
  scripts/js_guarddog_scan.py --output-dir <dir>` scans 53 direct dependencies
  with no errors, and `python3 scripts/js_dependency_gate.py` with the
  workflow's exact `--audit-report`/`--guarddog-report` arguments exits 0
  (`ok: every tracked JS surface passes inventory, lock, license, provenance,
  typosquat, install-script, vulnerability, and malicious-package policy`).

inventory-delta: `tests/` +3 — the lockfile-binding regression test (first
round) and the two scan-evidence binding tests (second round). No other suite's
collection moves: the remaining edits are a scripts/ ledger row, the committed
GuardDog reports, the fixtures README, and this note.
