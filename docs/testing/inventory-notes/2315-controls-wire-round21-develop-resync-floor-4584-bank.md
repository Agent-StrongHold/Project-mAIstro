---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 21: develop-tip resync (a8d0eb89c), conflict resolved, ac-state floor 45.8412 honored

No test added, no production edit, zero suite delta. This round (a) completes
the develop sync PR #2590 needed (merge of `origin/develop` at `a8d0eb89c566`,
resolving PR #2590's conflict state), and (b) re-banks `design_coverage` for
the corpus the sync moved, per the gate's own instruction.

## The merge (PR #2590 conflict state)

`git merge origin/develop` (a8d0eb89c566) into 3abaaf1a9d → merge commit
`fad39d9a58`. One conflict: `packages/maistro-server/tests/api/test_health.py`,
diff3 import block — the branch added `import asyncio` (used by the
`asyncio.run(_admin_diagnostics_authorized(...))` assertions at lines 498–511),
develop added `import os` (used by the `MAISTRO_BUILD_SHA` env tests at lines
71+). Union resolution keeps both; ruff clean.

Ledger reconciliation, multiset-aware (Counters, never `set()`), across
pre-merge head, develop tip, and merged tree:

- `quality/vulture-baseline.json`: merged keeps the branch's 1201 findings;
  `core-public-api-surface` keeps the branch's 526 rows — develop's 6 extra
  findings are `security/task_policy.py` + `security/trust_boundary.py`
  symbols this very issue wires onto production paths (used here, not dead);
  `pydantic-declarative-field` keeps 376 — develop's extra
  `trust_boundary.py::grant_id` unused-variable finding is eliminated by the
  same wiring. Nothing develop-side was lost that is dead on this tree.
- `quality/reachability-baseline.json`: merged keeps the branch's 75
  unreachable modules of 1572; develop's 4 extra rows
  (`security.task_policy`, `security.auth_cookie`, `security.auth_jwt`,
  `security.trust_boundary`) are reachable on this branch by construction.
- `quality/reachability-dispositions.json`: 28 groups both sides, preserved.
- `docs/testing/inventory/baseline.json`: develop's suite rows and the
  branch's converge cleanly; `check-suite-inventory.py` → 21/21 suites match.

## The ac-state floor moved with the sync — honored, not argued

Develop absorbed #2671's note (`auto-2671-...json`, `design_coverage`
45.8412), so the base fold's max rose from 45.122 to **45.8412**, above the
branch's banked 45.5716. The gate was re-run in CI's exact Postgres service
shape (`pgvector/pgvector:pg18` on 127.0.0.1:18500, `alembic upgrade head`
→ 075, `MAISTRO_TEST_PG_DSN`/`DATABASE_URL` exported, `uv sync --locked
--all-extras`, `uv pip install -e packages/maistro-evolve` — the job's exact
environment steps):

- `RATCHET_BASE_REV=origin/develop uv run python scripts/check-ac-state.py
  --run-tests --ratchet --mandate a8d0eb89c566` (CI-exact PR form,
  quality.yml `quality-acceptance`) → **exit 1 with exactly one finding**:
  "FAIL: unbanked improvement — design_coverage: 46.1598, floor still says
  45.8412". The true measured value at the merged tree is **46.1598% over
  170 taken decisions** — an *improvement* the sync brought (#2666–#2675
  corpus), above the new floor, but unbanked.
- Banked exactly as the gate instructs (`--run-tests --ratchet --bank
  --mandate a8d0eb89c566`, exit 0): only
  `quality/ac-state-notes/auto-2315-2315-wire-security-unenforced-controls-onto-the.json`
  changed, only upward (45.5716 → 46.1598). The fold is by maximum, so this
  tightens the floor for later branches; it loosens nothing.
- Re-run of the CI-exact form at the banked state → **exit 0**: "OK: 10 debt
  counters sit exactly on their ceilings and 1 progress counter sits exactly
  on its floor (folded from 58 note(s) at a8d0eb89c566)", criteria mandate OK
  (6 newly claimed, 0 unproven), chain mandate OK, decision mandate OK.
  Banked == measured, in CI's service shape — the round-14/19/20 measurement
  procedure (Postgres up or the DB-gated AC tests sink 54 criteria below
  `passing`) remains mandatory.

## Gates at merged head fad39d9a58 (CI-exact arguments)

- `scripts/check-ac-state.py --run-tests --ratchet --mandate a8d0eb89c566`
  (with PG service) → exit 0 (above).
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (base 1208 → candidate 1201).
- `RATCHET_BASE_REV=origin/develop scripts/check-ratchet-provenance.py` →
  exit 0 (0 lifecycle violations, no candidate-approved expansion; 56
  quality JSON consumers with explicit provenance).
- `scripts/check-shipped-surface-truth.py` → exit 0 (matrix complete).
- `scripts/check-promotion-surface.py` → exit 0 (ok).
- `scripts/check-reachability.py` → exit 0 (1572 modules, 75 unreachable).
- `scripts/check-reachability-dispositions.py` → exit 0 (28 groups).
- `scripts/check-security-inventory.py` → exit 0.
- `scripts/check-suite-inventory.py` → exit 0 (21 suites match).
- `uv run ruff check .` and `uv run ruff format --check .` → clean (7748
  files).
- `uv run mypy --strict packages/maistro-core/src` (quality.yml exact form)
  → exit 0, 882 source files. Note: this requires the job's
  `uv sync --locked --all-extras` venv shape — with only `--extra dev`,
  `maistro_bootstrap.cli` is import-not-found and the gate reports an
  environment gap, not a tree defect (the import sits in a graceful
  try/except at `cli/_install.py:20`). Multi-path AGENTS.md form → exit 0,
  999 source files.
- `uv run pyright --outputjson packages/maistro-core/src` +
  `check-pyright-report.py --baseline 23` → exit 0 (22 errors ≤ 23).
- `scripts/check-frontend-no-bee-theme.py` (gate absorbed from develop) →
  exit 0.

Pytest (PG service up, matching the job's env):

- Server API suites incl. the conflict-resolved `test_health.py`, auth,
  cookie-csrf, rate-limit, task-policy admission, webhooks, ws → **191
  passed**.
- Core 2315 security/sandbox/first-run suites → **110 passed**.
- Hive engine + task-acceptance-policy suites, plus the suites develop's
  merge added (`tests/test_check_frontend_no_bee_theme.py`,
  `tests/test_staging_deploy_tooling.py`) → **147 passed**.
