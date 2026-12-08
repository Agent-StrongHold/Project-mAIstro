# Issue #2686 — JS supply-chain gate repair at head 0739ec3eb6

PR #2686 (`Build(deps-dev): bump @types/react from 19.3.0 to 19.3.3 in
/packages/maistro-canvas/frontend`) is mergeable on content: its diff is two
files, `packages/maistro-canvas/frontend/package.json` (`@types/react`
`^19.2.14` -> `^19.3.3`) and the matching `package-lock.json` resolution
(`19.3.0` -> `19.3.3`). One required check was red.

## The failing check (measured, not inferred)

| Item | Value |
|------|-------|
| Check run | `JS supply chain (npm audit + GuardDog + policy gate)` (job 146080226447, run 47648920034) |
| Conclusion | `failure`, 2026-12-06T12:23:13Z -> 12:31:35Z |
| Scan steps | all three `npm audit --package-lock-only` reports parsed; GuardDog produced three merged reports, zero scanner errors |
| Verdict line | `::error::js dependency gate found policy violations:` |

```
- packages/maistro-canvas/frontend: GuardDog exception for '@types/react' /
  'threat-npm-http-dependency' covers ('19.2.14', '19.3.0') but the lockfile
  resolves ['19.3.3'] — a new version is a new finding
```

## Root cause

`scripts/js_dependency_gate.py` binds every GuardDog exception to the versions
the triage actually reviewed (`Exception.versions`), and a locked version
outside that tuple re-fails on purpose: "the same rule on a new version is a
new finding" (module docstring; the ledger's own version-provenance comment
records the same rule for the 2026-11-18 #2399 extensions). The dependabot bump
moved the canvas surface from a reviewed version to an unreviewed one, so the
gate asked for a re-read. Nothing in the tree, the lockfile or the scan
infrastructure is broken: `npm ci`, `npm run lint`, `npm run test:ci` and
`npm run build` all succeed at 19.3.3, and both npm-audit paths report zero
advisories.

## Repair

Re-read the finding against the new locked version, then extend the
reviewed-version tuple — the path the gate documents. No allowlist, threshold,
severity floor, retry, timeout or scanner argument was widened.

`scripts/js_dependency_gate.py`, `GUARDDOG_EXCEPTIONS[("@types/react",
"threat-npm-http-dependency")]`:

- `versions` `("19.2.14", "19.3.0")` -> `("19.2.14", "19.3.0", "19.3.3")`, with
  the measurement recorded beside it.
- `reason` corrected to what the rule actually matches. The old text said "the
  types repository URL"; the repository field is an **https** git URL. The
  measured match — identical at 19.2.14, 19.3.0 and 19.3.3 — is the
  contributor entry `"url": "http://www.assuresign.com"` at
  `react/package.json:14` of the published tarball. Same false-positive class
  (a documentation URL in the manifest read as an installable http source),
  now stated accurately so the next reviewer is not chasing the wrong field.
- `expires` unchanged (`2027-11-04`): the re-review cadence is untouched.

## Evidence (executed locally in this worktree, network live)

| Command | Result |
|---------|--------|
| `python scripts/js_dependency_gate.py --direct-deps` | 53 direct deps (23 hive-fe, 25 canvas-fe, 5 e2e) — the scan list is the gate's own, single source of truth |
| `guarddog npm scan @types/react -v {19.2.14,19.3.0,19.3.3} --no-sandbox --output-format json` | each `issues=1`; the one finding is byte-identical: rule `threat-npm-http-dependency`, `location react/package.json:14`, match `: "http://www.assuresign.com"`. No other `threat-*`/metadata rule fires on 19.3.3 |
| `curl registry.npmjs.org/@types/react/19.3.3` + `tar -xOzf react-19.3.3.tgz react/package.json` | `scripts: {}` (no install hook), `dependencies: {csstype: ^3.2.2}` (no http/git source), only `http://` literal is the contributor URL |
| `openssl dgst -sha512 -binary react-19.3.3.tgz \| openssl base64 -A` | `sha512-K8uWpJc4teiu…+vDlog==` — exactly `packages/maistro-canvas/frontend/package-lock.json:999`, so the locked integrity is the published artifact |
| `python scripts/js_guarddog_scan.py --output-dir …` (guarddog 3.2.0, the `requirements-dev-tools.txt` floor) | 3 merged reports, 8m43s, zero `errors` entries — matches CI's 8m20s |
| `npm audit --package-lock-only --json` in all three surfaces | `total: 0` vulnerabilities each |
| `python scripts/js_dependency_gate.py --audit-report … --guarddog-report …` (pre-fix ledger) | **rc=1**, the same single violation line as CI, same per-surface counts (`entries=373/435/36`, `licenses-missing-data=324/408/3`) |
| same command after the ledger amendment | **rc=0** — `ok: every tracked JS surface passes inventory, lock, license, provenance, typosquat, install-script, vulnerability, and malicious-package policy` |
| `uv run pytest tests/test_js_dependency_gate.py tests/test_npm_audit_gate.py -q` | 55 passed |
| `python scripts/npm_audit_gate.py <package-lock-only report>` and `<installed report>` | rc=0 both — `npm audit OK (0 advisories reported, all triaged in ALLOWED)` |
| `npm ci --dry-run`, `npm ci`, `npm run lint`, `npm run test:ci`, `npm run build` in `packages/maistro-canvas/frontend` | rc=0 — 405 packages installed at `@types/react 19.3.3`, 84 tests / 6 files passed, `Frontend ESLint clean; 53 baselined warning groups remain`, vite build succeeded |
| `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / 7763 files already formatted |
| `uv run python scripts/check-doc-links.py` | 3895 markdown files, 0 broken relative links |

**Causality control:** the pre-fix and post-fix gate runs consumed the *same*
captured scanner reports (byte-identical inputs, `/tmp/js-reports/`). The only
variable was the ledger tuple, and the verdict moved 1 -> 0. The pass is
produced by the reviewed-version amendment, not by a different environment or
a regenerated report.

## Lanes deliberately not touched

- `quality/*.json` ledgers: the only red gate was `js-supply-chain`;
  `exact-debt-ledger`, `Quality / Vulture`, `Quality / Radon` and the
  reachability lanes were green at this head, and this diff adds no Python
  identity (`packages/*/src` is untouched; the edit is a dict literal inside
  `scripts/`). No ledger amendment was needed or made.
- No test was added, so no `docs/testing/inventory-notes/` delta is due; the
  mechanism is already pinned by
  `tests/test_js_dependency_gate.py::TestScannerReports::test_guarddog_exception_version_binds`,
  the fail-closed `TestScannerReports::test_guarddog_unusable_scan_is_never_a_pass`,
  and `TestExceptionsAreOwnedExpiringAndVersionSpecific::test_every_exception_expires_and_says_why`
  (which keeps the amended row owned, dated and reasoned).
- `.github/workflows/security.yml`: unchanged. The gate's scanner arguments,
  retry counts and timeout are untouched, so this repair cannot reduce what the
  job measures.
- `@types/react-dom` stays at 19.3.0 in both frontends, so its own tuple needed
  no change; `19.3.0` remains a live lockfile resolution on
  `packages/hive-conductor/frontend`, which is why the older reviewed versions
  stay in the tuple (provenance, per the existing entries for `minimatch` and
  `vite`; only `LICENSE_EXCEPTIONS` carries a no-stale-rows pin, and it is
  satisfied).

## Residual risks

- The hosted job re-runs `npm audit` and GuardDog live. A new advisory or a new
  GuardDog rule released after this repair can redden the same check for
  reasons this diff cannot address; that is the gate working, not a regression.
- GuardDog's verdicts are registry-driven, so the local re-run and the hosted
  one can disagree if the registry view shifts mid-flight; the same tool floor
  (`guarddog>=3.2.0`) was used on both sides.
- `packages/maistro-canvas/frontend` has no `tsc` step in CI (no
  `tsconfig.json`; the surface is JSX + vitest), so `@types/react` is consumed
  by editor tooling and future TypeScript work rather than by the build. The
  bump's type-compatibility surface is therefore covered by
  `lint-and-type-check`, `Quality / Frontend typed client` and the canvas
  `npm run lint`/`test:ci`/`build` steps — all green or reproduced green above.
- The branch head is committed locally only. This lane does not push.

## Round 2 (merge-recovery + devskim repair), head fcff1bf33f

A later recovery attempt had left the branch mid-merge with develop
(157f1360dd2) and three unresolved conflicts after a local git object
corruption was repaired. This round completed that merge and fixed the
remaining red check.

**Develop sync (union resolution, both intents kept):**
- `packages/maistro-canvas/frontend/{package.json,package-lock.json}`:
  develop's `@eslint/js ^10.0.1` / `eslint ^10.16.0` (from #2690) AND this
  branch's `@types/react ^19.3.3`. The lockfile entry carries 19.3.3 plus
  develop's `dev: true` flag; `npm ci` installs 396 packages cleanly.
- `scripts/js_dependency_gate.py`: the `('19.2.14','19.3.0','19.3.3')`
  reviewed tuple is identical on both sides — develop reached it via the
  #2688 hive-conductor bump, this branch via the #2686 canvas bump — so the
  merged exception carries both re-review narratives verbatim, alongside
  develop's #2696 vite 8.4.0 comment block.

**devskim (the named red gate at c04b6c9):** code-scanning alert #4559,
DevSkim DS137138 "An HTTP-based URL without TLS was detected", fired on the
literal `http://` strings this branch's comment text added to the
`@types/react` GuardDog exception reason. Fixed by rewording the evidence
(host name and no-TLS fact preserved, scheme literal dropped) — no scanner,
allowlist, or rule change; `**/scripts/**` stays in the scan set. The final
diff vs develop contains zero added `http://` literals.

**Re-validated on the merged tree (CI-exact commands):** `ruff check .` /
`ruff format --check .` clean; `tests/test_js_dependency_gate.py` 45 passed;
`tests/test_devskim_scan_scope.py` 22 passed;
`tests/test_hive_conductor_image_split.py` 4 passed;
`npm audit --package-lock-only` 0 vulnerabilities on all three surfaces;
fresh `js_guarddog_scan.py` run — `@types/react 19.3.3` fires only
`threat-npm-http-dependency` (issues=1, the documented false positive);
`js_dependency_gate.py` policy gate exit 0 with CI-exact arguments;
`check-vulture-baseline.py` exit 0 (1201 reviewed identities, no ledger
amendment needed); no test-count delta vs develop.

## Round 3 (CI repair: `coverage (MinIO)` cancelled + develop sync), head c6efb75810

At `ae3faf5678` the only non-green checks were `coverage (MinIO)` ->
`cancelled`, `Coverage gate (publish-set floor + diff coverage)` -> `failure`
("coverage-archive: dependency did not succeed") and the `gates-ran` commit
status ("Required execution evidence is missing or non-executed").
`JS supply chain (npm audit + GuardDog + policy gate)`, `exact-debt-ledger`,
`Quality / Vulture`, `devskim` and `DevSkim` were all `success` at that head,
so Rounds 1-2 hold in CI.

**The named gate (measured, not inferred).** Check run 147246433454 (run
47998139043): `cancelled`, 2026-12-08T05:56:21Z -> 06:21:21Z. Its only
annotation, verbatim: `The job has exceeded the maximum execution time of
20m0s`. The job's step list shows step 2 `Run actions/checkout@v7`
`in_progress` at the kill (started 05:56:23Z, never completed) and steps 3-10
(setup-go, Start MinIO, setup-python, setup-uv, `uv sync`, archive
conformance, stamp, upload) all `pending`, never started. No log blob exists
for the job (404): the runner never got far enough to upload one. The
`Coverage gate` and `gates-ran` results are the designed consequence of a
cancelled producer, not independent findings.

**Not this branch's.**

- The job's inputs are byte-identical to develop's:
  `git diff 157f1360dd HEAD -- packages/maistro-core/src
  packages/maistro-core/tests/archive .github/actions/stamp-coverage
  .github/workflows/quality.yml uv.lock pyproject.toml` is empty, and so is
  the same diff against `f45bb926`.
- The same job on develop at this branch's merge-base (run 47703406692, job
  146252344916) succeeded in 2m31s: checkout 3s, setup-go 7s, Start MinIO
  112s, `uv sync` 2s, archive suite 17s. That is roughly 8x headroom under the
  20-minute ceiling.
- Every other job in run 47998139043 checked out the same SHA and completed
  (`coverage (PostgreSQL)` and `test` among them), so the commit is checkable.
- This PR's diff is four files: a JS devDependency spec, its lockfile entry, a
  comment block in `scripts/js_dependency_gate.py`, and these notes. None is
  read by `actions/checkout`.

**Resolution.** There is nothing in the tree or the workflow to repair. Raising
`timeout-minutes` would be the wrong fix: the `coverage-postgres` 20 -> 40
precedent was a suite arc outgrowing its ceiling, whereas here the ceiling is
8x the measured arc and the step that hung contains no repository work at all.
The correct action is a re-run of the job on a fresh runner, which is a GitHub
mutation this lane does not perform. The develop sync below produces a new
head, so a push re-executes the whole CI, this job included, through the
normal path.

**Previous block (git object corruption).** `fe3b7a7196` (the konva bump,
#2687) resolves as a valid commit again (the loose object has been repacked);
`git fsck --connectivity-only` exits 0 with only dangling objects.

**Develop sync.** `origin/develop` `f45bb926` is one commit ahead of the
branch's merge-base (`157f1360dd`): #2727, two `docs/planning` files.
`git merge-tree --write-tree HEAD origin/develop` reported no conflicts and
the two sides touch no common file, so it was merged as `c6efb75810` with the
default message. The diff against develop is still exactly the four files above.

**Re-validated on `c6efb75810` (CI-exact commands, network live).**

| Command | Result |
|---------|--------|
| `npm audit --package-lock-only --json` in the three CI surfaces | `total: 0` vulnerabilities each |
| `python3 scripts/js_guarddog_scan.py --output-dir …` (guarddog 3.2.0, the `requirements-dev-tools.txt` floor) | exit 0, 9m33s, three reports, 0 `errors`; `@types/react` 19.3.3 reports exactly one issue on each frontend surface (the reviewed `threat-npm-http-dependency` row) |
| `python3 scripts/js_dependency_gate.py` with the six `--audit-report`/`--guarddog-report` arguments from `security.yml` | exit 0 — `entries=368/426/36`, `ok: every tracked JS surface passes … policy` |
| The `coverage (MinIO)` job's own steps: `go install github.com/minio/minio@v0.0.0-20250422221226-0d7408fc9969` -> MinIO on 127.0.0.1 -> `MAISTRO_REQUIRE_S3_LEGS=1 uv run coverage run --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/archive -v --tb=short` | build 65s, ready in 2s, **128 passed** in 13.0s (about 85s for the arc CI killed at 20 minutes) |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0 — 1201 reviewed identities -> 1201 findings, base `f45bb9266a95`, candidate `c6efb75810b2`; no ledger amendment |
| `uv run ruff check .` / `uv run ruff format --check .` | All checks passed / 7768 files already formatted |
| `uv run pytest tests/test_js_dependency_gate.py tests/test_devskim_scan_scope.py tests/test_npm_audit_gate.py -q` | 82 passed |
| `npm ci` in `packages/maistro-canvas/frontend` | 396 packages, `@types/react` 19.3.3 installed; lockfile entry `19.3.3`, `dev: true`, integrity `sha512-K8uWpJc4teiu…+vDlog==` equals the registry `dist.integrity` for 19.3.3 |
| `git diff f45bb926 HEAD -U0 -- scripts packages \| grep '^+' \| grep -c 'http://'` | 0 (DevSkim DS137138 stays quiet) |
| `uv run python scripts/check-suite-inventory.py` | exit 0, 21 suites match; `git diff f45bb926 HEAD -- tests docs/testing` is empty, so no inventory note is due |

No test was added and no ledger, scanner argument, retry count or timeout was
changed.

**Residual risks.**

- A hung `actions/checkout` is a runner-class event that can recur on any PR;
only a re-run clears it, and nothing in this diff prevents it.
- `npm audit` and GuardDog are registry-live in CI; a new advisory or rule
  after this round can redden `JS supply chain` for reasons outside this diff.
