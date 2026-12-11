# REPAIR-NOTES #564 round 3 — the cancelled `test` job reproduced green at 594f253b2, step by step

Branch `auto-564`, exact starting head `594f253b2206c00fca54c1128e9ae25bdb36db59`
(worktree clean, confirmed by `git status` and `git rev-parse HEAD`; merge-base
with `origin/develop` is `a8d0eb89c5` — the branch is fully caught up with
develop, zero files of drift beyond the #564 surface). 2026-12-04.

## What was actually blocking

The last merge-queue evaluation at this exact head reported
**`test` = cancelled** and **`gates-ran` = failure** (aggregator verdict over
the cancelled job). The job log shows the run was killed externally mid-flight
(`##[error]The operation was canceled.`) while the hive-conductor backend step
was starting — *after* the canvas npm-audit step had already printed
`npm audit OK (0 advisories reported, all triaged in ALLOWED)`, i.e. after the
round-1 supply-chain repair had passed the very gate that failed this job in
round 1. ci.yml's own `concurrency` block
(`cancel-in-progress: true` for `pull_request`/`merge_group`) cancels an
in-flight run whenever the queue re-evaluates the head, and the cancelled job
is what `gates-ran` then reports. Nothing in the branch's changed surface
(`scripts/check-branch-protection.py`, `tests/test_check_branch_protection.py`,
`.github/workflows/branch-protection-drift.yml`, docs, inventory JSONs) is on
the cancelled job's execution path.

The `RuntimeError('Event loop is closed')` `##[error]` lines in that log are
the known-benign teardown noise already dispositioned in
`REPAIR-NOTES-35-ci-gate-repair.md` §4 and
`REPAIR-NOTES-2304-python-315-base-bump.md` (they precede PASSED lines; no
verdict keys off them). They did not reproduce in the local runs below.

Since cancellation is not a content failure, the only possible repair is
proof: reproduce the `test` job's steps locally at this head and show each one
green. That is what this round did, and it is committed this time.

## The `test` job, step by step, at 594f253b2 (executed, exit codes checked)

Environment: `uv sync --locked --extra dev --extra bootstrap` (the job's exact
extras; node v22.22.1, npm 9.2.0), `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1` where
the job sets them.

| Step (ci.yml `test` job) | Result |
|---|---|
| `uv run pytest packages/maistro-server/tests` | 788 passed, 18 skipped |
| `uv run pytest packages/maistro-turing/tests` | 245 passed |
| `uv run pytest packages/maistro-turing/backend/tests` | 138 passed |
| `uv run pytest packages/maistro-design/tests` | 772 passed, 1 skipped |
| `uv run pytest packages/maistro-ext-harness/tests` | 273 passed |
| `uv run pytest packages/maistro-ext-sdk/tests` | 147 passed |
| `uv run pytest tests/ --ignore=tests/tools/registry` | **7110 passed, 141 skipped**, 32 subtests, exit 0, 10m27s |
| `python3 scripts/check-frontend-accessibility.py` | pass |
| hive frontend `npm ci && npm run lint && npm run build` | clean install, lint clean (keyboard check passed), vite build ok |
| `dump-hive-openapi.py` + `gen:api` + `git diff --exit-code types.gen.ts` | exit 0 — generated types match the commit (#1048 gate) |
| canvas frontend `npm ci && npm run test:ci` | 84 passed (6 files) |
| canvas frontend `npm run lint` | clean (53 baselined warning groups) |
| canvas frontend `npm run build` | ok |
| canvas `npm audit --json` + `python scripts/npm_audit_gate.py` | **`npm audit OK (0 advisories reported, all triaged in ALLOWED)`** — the exact line the cancelled CI log printed before cancellation; GHSA-ghv9-86vm-4v8m stays fixed |
| hive-conductor backend `pytest packages/hive-conductor/backend/tests` | **5019 passed, 120 skipped**, exit 0, 4m24s |
| One-process leakage run: `pytest tests/ packages/hive-conductor/backend/tests packages/maistro-design/tests -q --timeout=60` | **12994 passed, 262 skipped**, exit 0, 15m22s |
| `python scripts/check-suite-inventory.py` | ok: 21 suites match the recorded inventory (39664 collected node IDs, unique) |
| `python scripts/check-test-duplicates.py` | ok: 0 byte-identical groups |

The two steps that ran *after* the cancelled job's death point (one-process
leakage run, suite inventory, test duplicates) are therefore proven, not
extrapolated.

Fidelity caveats, stated rather than hidden:

- The hive backend step runs in CI with system python + `requirements.txt`;
  locally it ran under the uv workspace env (system python here is 3.14, the
  project pins 3.12, and the branch touches no hive backend file). 5019
  collected tests passed with 120 skips — same shape as CI.
- The job's apt/age/bubblewrap provisioning step was not reproduced (no sudo
  need locally): the sandbox tests that depend on those tools skip correctly
  (the 141 skips in the root suite include them), which is the documented
  non-passing-but-skipping state, identical to a runner where the sysctl
  relaxation fails.
- A live `--verify-rulesets` needs a token; tokenless it exits 0 with
  `SKIP: --verify-rulesets needs GH_TOKEN or GITHUB_TOKEN`, and the scheduled
  workflow (AC-4) performs the live comparison in CI with
  `secrets.GITHUB_TOKEN`. The round-1 note records the 2026-12-01 read-only
  live run.

## Acceptance criteria re-proven at 594f253b2

- **AC-1** — `.github/live-merge-boundary.json` (`read_at`
  2026-11-25T07:35:10Z) records the live Rulesets read: develop **25**
  live-required contexts, `autonomous-merge-admissibility` **not** required;
  main **31** live-required contexts, `autonomous-merge-admissibility`
  **required live** (and undeclared — recorded as known drift). The offline
  gate re-verified the record matches the generated document: `OK: the
  recorded live read-back in .github/live-merge-boundary.json matches the
  generated document; recorded divergences are NOT approval of the live
  policy` (exit 0).
- **AC-2** — `.github/branch-protection.json` declares 21 required contexts on
  develop and 35 on main, with `autonomous-merge-admissibility` in **neither**
  (JSON-inspected and gate-confirmed), matching the owner's recorded 2026-08-29
  decision (#564 comment) documented at `docs/ci/BRANCH-PROTECTION.md:27-28`.
  The main-side live-required residue sits in `known_live_drift` with reason
  and owner, not blessed.
- **AC-3** — `uv run pytest tests/test_check_branch_protection.py -q` → **126
  passed**, including the named `TestApplyFreezeGuard` suite (12 passed): the
  guard refuses `--apply` naming each (PR, context) freeze pair, counts
  pending heads, ignores already-required-red, scopes to the applied branch,
  walks check-run pagination, and `--allow-freeze` is the explicit override.
- **AC-4** — `.github/workflows/branch-protection-drift.yml` runs
  `--verify-rulesets` on schedule (`41 4 * * 1`) plus `workflow_dispatch`,
  schedule-only so it produces no PR check name;
  `python3 scripts/check-required-checks.py` → exit 0 (`83 PR checks match
  docs/ci/REQUIRED-CHECKS.md`); `--help` exposes
  `--verify-rulesets`/`--apply BRANCH`/`--allow-freeze`.
- **AC-5** — `docs/ci/BRANCH-PROTECTION.md` carries the ● / ○ / `adv` legend
  (`:45`) with the per-context table and the #564 advisory paragraph
  (`:27-28`).

## Other gates re-run (CI-exact arguments)

- `uv run ruff check .` → all checks passed; `uv run ruff format --check .` →
  7725 files already formatted (driver battery re-confirmed at this head).
- Vulture per-identity ledger (CI-repair battery, CI-exact arguments):
  `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → exit 0, base
  `a8d0eb89c566` → candidate `594f253b2206`, **1208 reviewed identities →
  1208 findings**, nothing unbanked, no ledger amendment needed.
- `python3 scripts/check-workflow-inventory.py` → clean (35 workflows
  dispositioned) — covers the `quality/workflow-inventory.json` rewrite the
  develop-sync merge brought in; `git diff --numstat origin/develop HEAD --
  quality/` shows that file and nothing else, so no ledger rows were lost in
  the merge.

## Incidental note

`npm config set audit-level=high` (executed inside the two frontend
directories, as ci.yml does) rewrote the tracked project `.npmrc` files
(`min-release-age = 7` → `min-release-age=7`); the whitespace was reverted by
hand and the tree is clean again — in CI this is invisible because the
checkout is fresh.

No test was added or removed (suite inventory still matches), no `quality/*.json`
ledger edited, no gate weakened, and no GitHub mutation of any kind was
performed.
