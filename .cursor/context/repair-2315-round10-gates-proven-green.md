# Issue #2315 — repair round 10: both blocked gates proven green at head bb29816f (2026-12-01)

Round 9 (commit `bb29816f46a2`) closed the cross-spawn advisory but its lane was
blocked before the full `test` job could be re-proven end-to-end. This round ran
**every step of both failed jobs locally, with CI's exact commands and env**, on
the unmodified tree at `bb29816f46a2`. No source, lockfile, ledger or gate file
was edited; the only venv change is the temporary `guarddog` install needed to
run the supply-chain scanner (not in `uv.lock`, not committed).

## CI gate 1 — `JS supply chain (npm audit + GuardDog + policy gate)`

Reproduced job-by-job (security.yml `js-supply-chain`):

| CI step | Local command | Result |
|---|---|---|
| npm audit ×3 surfaces | `npm audit --package-lock-only --json` in hive frontend, canvas frontend, hive tests/e2e | exit 0; `metadata.vulnerabilities.total = 0` for all three |
| GuardDog scan | `guarddog>=3.2.0` installed from `requirements-dev-tools.txt`; `.venv/bin/python scripts/js_guarddog_scan.py --output-dir … --guarddog .venv/bin/guarddog` | exit 0, merged reports written for all 3 surfaces |
| Policy gate | `uv run python scripts/js_dependency_gate.py` with the 3 real audit + 3 real GuardDog reports | exit 0 — "ok: every tracked JS surface passes inventory, lock, license, provenance, typosquat, install-script, vulnerability, and malicious-package policy" |

## CI gate 2 — `test` job (ci.yml), step by step

Env for every pytest step: `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1`.

| CI step | Result |
|---|---|
| `pytest packages/maistro-server/tests` | 806 passed, 18 skipped |
| turing + turing/backend + design + ext-sdk suites | 1287 passed, 1 skipped |
| `pytest packages/maistro-ext-harness/tests` | 273 passed |
| `pytest tests/ --ignore=tests/tools/registry` | 6788 passed, 141 skipped |
| `check-frontend-accessibility.py` | passed |
| hive frontend `npm ci && npm run lint && npm run build` | 0 vulnerabilities; lint clean; build ok |
| `dump-hive-openapi.py` + `gen:api` + `git diff --exit-code types.gen.ts` | in sync (no diff) |
| canvas frontend `npm ci && npm run test:ci`, lint, build | 84 passed; lint clean; build ok |
| canvas `npm audit` + `npm_audit_gate.py` | "npm audit OK (0 advisories reported, all triaged in ALLOWED)", exit 0 |
| `pytest packages/hive-conductor/backend/tests` | 4753 passed, 121 skipped |
| Cross-suite leakage proof: `pytest tests/ packages/hive-conductor/backend/tests packages/maistro-design/tests -q --timeout=60` (one process) | **12404 passed, 262 skipped — zero `Event loop is closed` anywhere** |
| `check-suite-inventory.py` (all suites) | 21 suites, 38727 node IDs, matches recorded inventory |
| `check-test-duplicates.py` | 0 byte-identical groups |

The round-9 hypothesis is confirmed: the `test` job's red was its canvas
`npm_audit_gate.py` step tripping over the same cross-spawn advisory (the step
sits in the `test` job at ci.yml, after the canvas frontend steps), not a Python
regression. The scattered `RuntimeError: Event loop is closed` lines were
teardown noise matched by the log scraper; the full suites — including the
one-process leakage proof — run clean.

## Quality ratchets re-run at this head (CI arguments)

- `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → exit 0 (1210 reviewed identities → 1205 findings)
- `check-reachability.py` → exit 0 (75 unreachable modules)
- `check-reachability-dispositions.py` → exit 0 (32 CONNECT / 20 LIBRARY / 23 RETIRE)
- `check-wiring-reads.py` → exit 0 (ledger matches unread set)
- `ruff check .` / `ruff format --check .` → clean (driver logs check-1/2)

## Acceptance state of issue #2315 (unchanged by this round)

- task_policy gates `TaskQueue.submit` before any claim/receipt/Run
  (`packages/maistro-core/src/maistro/tasks/queue.py` `_enforce_acceptance_policy`).
- trust_boundary PermissionGrants gate every sandbox tool op
  (`packages/maistro-core/src/maistro/tools/sandbox/server.py` via
  `check_permission`); expired grants deny fail-closed.
- ToolGuardrail is constructed per strategy execution on the Agent path
  (`packages/maistro-core/src/maistro/agents/base.py`).
- Auth selector is configuration-driven OIDC only; `auth_demo_cookie` is
  unreachable from `build_auth_providers`
  (`packages/maistro-server/src/maistro_server/api/auth.py`).
- #1202 coordination: no duplicate content scanner (round-5 note §4).
- Residuals (flag_response park, sandbox sidecar catalog seed) stay documented
  in `quality/reachability-dispositions.json` and round-6 note.

Both previously red required gates are locally green at `bb29816f46a2`.

## Develop sync (lane brief): merge origin/develop, post-merge re-validation

origin/develop had advanced 4 commits past this branch's merge-base
(`44dfd8987`), which is why PR #2590 showed CONFLICTING. Merged `origin/develop`
(`e32765e545`) into the branch; the only conflict was `docs/adr/ADR-INDEX.md`
(both sides appended an ADR row at the same position: this branch's
ADR-113026-c5ef vs develop's ADR-113026-8c41). Resolution keeps both rows in ID
order; `scripts/check-adr-index.py` passes.

Ledger integrity per the quality-gates rule (`git diff --numstat origin/develop
-- quality/` and vs the pre-merge head): develop's 17 new
`ac-state-notes/auto-1867.json` rows survive; this branch's intentional deltas
(reachability −4/+10/−14, vulture −5) are unchanged; no multiset row lost from
either side. The merge changes no `package.json`/`package-lock.json` (JS dep
surface unchanged, so the GuardDog reports above remain valid inputs).

Post-merge re-run of the whole battery on the merged tree (guards against
cross-coupling with develop's Python — evolution services, design loop host,
Attempt recovery):

- `ruff check` / `ruff format --check` — clean
- vulture / reachability / dispositions / wiring-reads — rc 0 each
- `check-suite-inventory.py` (all 21 suites) and `check-test-duplicates.py` — ok
- #2315 targeted set + full server suite — 827 passed, 18 skipped
- turing + design + ext-sdk + ext-harness — 1560 passed, 1 skipped
- root `tests/` — 6788 passed, 141 skipped (after pruning the temporary
  guarddog install: its unattributed distributions red
  `test_dependency_namespaces.py`; `uv sync --locked --extra dev` restored the
  locked env and the suite went green — a local-env artifact, not a code issue)
- hive backend — 4772 passed, 120 skipped (develop's 502-line evolution-charter
  and design-loop-host tests included)
- one-process leakage proof — 12422 passed, 262 skipped, zero event-loop errors
- hive frontend `npm ci` (0 vulns) + lint + build + gen:api types in sync;
  canvas OpenAPI untouched; a11y floors pass
- fresh `npm audit` on all three surfaces post-merge — 0 vulnerabilities each

Branch head after this round: `a20d453a0` (merge) on top of `1c663fd18`
(this note).
