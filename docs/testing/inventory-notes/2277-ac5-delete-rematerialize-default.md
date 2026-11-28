---
inventory-delta:
  packages/hive-conductor/backend/tests: +1
---
# 2277 AC-5 delete + re-materialize default

Focused re-validation of merged #2277 / PR #2292: pin the AC-5 flow — after a
Workspace delete (whose cascade removes the Workspace Agent row outright) and a
later re-materialization for a successor Workspace, the fresh Agent row is born
with the default `program_manager` persona, a swapped persona never ghosts onto
the successor, and the successor swaps like any other.

## packages/hive-conductor/backend/tests: +1

- `test_workspace_agent_identity.py` (+1)
  `test_after_delete_and_re_materialization_the_default_persona_returns`:
  resolve → swap to `delivery` → delete workspace (row gone) → new Workspace
  resolves a fresh row (`program_manager`, different id) → swap again holds.
  Red-checked: mutating the fresh-materialization default makes the test fail.

## Local re-validation evidence (2026-11-28, head 8432a338f2ac)

- `uv run pytest test_workspace_agent_identity.py test_workspace_agent_persona_routes.py -q`
  → 26 passed.
- Red-check reproduced: swapping the materialization default
  (`DEFAULT_PERSONA_TEMPLATE_ID` → `pm_fleet` at the insert site) fails exactly
  this test; revert restored a 0-diff tree.
- `uv run pytest packages/hive-conductor/backend/tests -q` → 4657 passed,
  120 skipped (service-backed), 0 failed.
- `uv run ruff check .` / `uv run ruff format --check .` → clean.
- `uv run python scripts/check-suite-inventory.py` → ok (this note's +1 delta
  reconciles the suite).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → exit 0 (1217 = 1217).
- `uv run python scripts/check-shipped-surface-truth.py` → exit 0.

## Independent re-validation (2026-11-28, head 561bfba207ef, post develop-sync)

- Worktree re-synced (`uv sync --locked --extra dev`) before any gate.
- `uv run pytest tests/test_workspace_agent_identity.py
  tests/test_workspace_agent_persona_routes.py -q` → 26 passed.
- Red-check reproduced independently at this head: mutating
  `DEFAULT_PERSONA_TEMPLATE_ID` (`program_manager` → `pm_fleet` in
  `services/workspace_agent.py`) fails exactly
  `test_after_delete_and_re_materialization_the_default_persona_returns`;
  reverted by hand, `git status` clean (0-diff).
- `uv run pytest tests -q` (full hive backend suite) → 4657 passed,
  120 skipped (service-backed), 0 failed.
- `uv run ruff check .` / `uv run ruff format --check .` → clean.
- `uv run python scripts/check-suite-inventory.py` → ok (21 suites match).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → exit 0 (1217 = 1217).
- `uv run python scripts/check-shipped-surface-truth.py` → exit 0.
- UI/API parity gates: `check-frontend-api-routes` (177 frontend call sites
  resolve to 262 registered routes), `check-frontend-typed-client`,
  `check-api-route-contracts`, `check-route-permissions`,
  `check-public-routes` → all exit 0, none new.

## CI repair (2026-11-28, head 20a57105d628): invented marker broke the AC-state ratchet

CI at this head failed exactly one check, `Quality / Acceptance state`; the
`Quality gate (Pillars 1–4, 7, 8)` failure was its dependency cascade. Cause:
the pin test carried `@pytest.mark.ac("#2277/AC-5")`, an id no spec/ADR
declares (`#2277` has no AC corpus entry), so `markers_without_criterion`
rose 2 → 3 above its ceiling. Reproduced locally with CI-exact arguments:

- `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  547eb70afd64...` → `FAIL: the repository moved away from its recorded
  state — markers_without_criterion: 3 exceeds the ceiling of 2`.
- Fix: dropped the invented decorator; the test keeps
  `ADR-092326-7ed7/AC-1` (declared; one stable Workspace Agent per
  Workspace — the test asserts the successor's resolved id is stable and
  differs from the predecessor's), and the docstring keeps the #2277/AC-5
  linkage. Test count unchanged; inventory delta above still holds.
- Same command after the fix → exit 0: `markers naming no criterion: 2`,
  ratchet/meter/mandate/chain all `OK`.
- Re-validation at the fix: targeted identity+routes suites 26 passed;
  red-check re-proven (materialization default `program_manager` →
  `pm_fleet` fails exactly
  `test_after_delete_and_re_materialization_the_default_persona_returns`;
  reverted, 0-diff); full backend suite 4739 passed / 38 skipped (Postgres
  backed); `ruff check .` + `ruff format --check .` clean;
  `check-suite-inventory.py --suite packages/hive-conductor/backend/tests`
  ok; vulture CI-exact args exit 0 (1217 = 1217); the six parity/truth
  gates above re-run, all exit 0.

## Re-validation (2026-11-28, head 74a3b8ade9, develop merged): the 40.1387 "floor undercut" was a DB-less artifact

The next verification round re-ran the CI-exact command *without Postgres*
and measured `design coverage: 40.1387% over 167 taken decisions (88 at
zero)` against the 44.7934 floor folded at the develop base, reporting the
required `acceptance-state ratchet + mandate` step as failed. That number is
not what CI judges: CI's `quality-acceptance` job runs the same command
against a `pgvector/pgvector:pg18` service with migrations applied
(`.github/workflows/quality.yml`, env `DATABASE_URL` /
`MAISTRO_TEST_PG_DSN`). Without a database the AC-marked persistence and
migration tests (`tests/migrations/*`, `packages/maistro-core/tests/persistence/*`,
and the rest of the service-backed leaves) error, every criterion they claim
drops back to `covered`, and the corpus under-measures — the same command in
the earlier CI-repair section measured 44.7934 and exited 0 in a
Postgres-backed environment.

Replicated CI's environment exactly and re-ran the gate at this head:

- Postgres up: `pgvector/pgvector:pg18`, `POSTGRES_USER=maistro`,
  `POSTGRES_PASSWORD=maistro`, `POSTGRES_DB=maistro_test`;
  `DATABASE_URL` and `MAISTRO_TEST_PG_DSN` pointed at it.
- The job's steps: `uv sync --locked --all-extras`,
  `uv pip install -e packages/maistro-evolve`, `uv pip install
  pytest-timeout`, then `uv run alembic upgrade head` (migrations to 074).
- `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  9496f96de4a18df5c7c794820953c518c90f7fe4` → **exit 0**:
  `design coverage: 44.7934% over 167 taken decisions (87 at zero)` —
  exactly on the folded floor; ratchet, acceptance mandate and chain mandate
  all `OK` (`markers naming no criterion: 2` at ceiling;
  `criteria added or newly claimed: 0`).
- Remote CI at this head agrees: PR #2562's status rollup (head
  74a3b8ade9) shows `Quality / Acceptance state` COMPLETED / SUCCESS among
  81 checks with none failed (four in progress at read time:
  integration-scope, coverage (PostgreSQL), test, docker-build).
- No tree change this round; also re-run locally: targeted
  `test_workspace_agent_identity.py` + `test_workspace_agent_persona_routes.py`
  → 26 passed; `ruff check .` / `ruff format --check .` clean;
  `check-suite-inventory.py` full tree ok (21 suites),
  `--suite packages/hive-conductor/backend/tests` ok (4781 identities).

Conclusion: the gate needs no tree change; the earlier exit 1 was an
environment artifact of measuring without the database CI provides. Future
local runs of this gate must bring Postgres up first.

## Independent verification (2026-11-28, head a77345676550, develop base b91a7fe9e5 merged in)

Executed by the independent verifier at the merged head; base for ratchet
folds and mandate is now b91a7fe9e5eb. No tree change was needed or made
except this note.

- `uv sync --locked --extra dev`; `uv run ruff check .` and
  `uv run ruff format --check .` → clean (CI-exact, exit 0).
- Targeted suites `test_workspace_agent_identity.py` +
  `test_workspace_agent_persona_routes.py` → 26 passed.
- AC-5 red-check re-proven without touching the tree: an out-of-tree pytest
  module monkeypatched `workspace_agent.DEFAULT_PERSONA_TEMPLATE_ID` to
  `pm_fleet` and asserted `AssertionError` from
  `test_after_delete_and_re_materialization_the_default_persona_returns`
  (passed = the test fails under the mutation); the unpatched control run of
  the same test passed. The pin is on the materialization default itself, not
  a fixture value.
- UI/API/agent parity gates re-run, all exit 0:
  `check-frontend-api-routes`, `check-frontend-typed-client`,
  `check-api-route-contracts`, `check-route-permissions`,
  `check-public-routes`, `check-shipped-surface-truth`.
- CI-exact acceptance-state gate against Postgres (pgvector:pg18,
  maistro/maistro/maistro_test on 127.0.0.1:15432 — same env as CI's service,
  local port differs): `uv run alembic upgrade head`, then
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  b91a7fe9e5eb9fa9b247e312bc6028d35670d1b8` → exit 0;
  `design coverage: 44.7934% over 167 taken decisions (87 at zero)` exactly on
  the folded floor; `markers naming no criterion: 2` at ceiling; criteria
  added or newly claimed: 0; chain and decision mandates OK.
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` → exit 0 (1217 = 1217,
  base b91a7fe9e5eb, candidate a77345676550).
- `uv run python scripts/check-suite-inventory.py` full tree → ok (21 suites;
  hive backend suite 4805 identities).
- Premature-closure scan: no fixes/closes/resolves keyword in any branch
  commit message (grep exit 1) and the PR body says "Refs #2277" only.
- Production surfaces re-read at this head: `services/workspace_agent.py`
  (one write door, validation before lock, insert-once adoption),
  `routes/workspaces.py` GET/PUT `/{workspace_id}/agent` (401/403/404/422
  fail-closed), agent tool `services/chat_completion.py`
  `_tool_set_workspace_agent_persona` (same service), UI
  `WorkspaceAgentPersona.tsx` on the same `/v1/workspaces/{id}/agent` path,
  mounted in `AppShell.tsx`.

## Independent verification (2026-11-28, head 6fe64448e7d5, develop base c07d15f31f merged in)

Executed by the independent verifier at the merged head; ratchet folds and
mandate base now c07d15f31fc2. No tree change beyond this note.

- Driver deterministic checks (job b6ccdd8392fd): `uv sync --locked --extra
  dev` ok; `ruff check .` / `ruff format --check .` clean;
  `test_workspace_agent_identity.py` 17 passed;
  `check-suite-inventory.py --suite packages/hive-conductor/backend/tests`
  ok (4850 identities).
- Targeted suites re-run here: `test_workspace_agent_identity.py` +
  `test_workspace_agent_persona_routes.py` → 26 passed.
- AC-5 red-check re-proven out-of-tree at this head: a temp-dir pytest plugin
  monkeypatched `workspace_agent.DEFAULT_PERSONA_TEMPLATE_ID` to `pm_fleet`;
  the pin test failed exactly at its default assertion
  (`assert 'pm_fleet' == 'program_manager'`,
  test_workspace_agent_identity.py:369); the unpatched control run passed.
- CI-exact acceptance-state gate against Postgres (pgvector:pg18,
  fresh `maistro_test` on 127.0.0.1:15432; `uv sync --locked --all-extras`,
  `maistro-evolve` editable, `pytest-timeout`, `alembic upgrade head` → 074):
  `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  c07d15f31fc2275739ef05e637f2826b33c70b91` → exit 0;
  `design coverage: 44.7934% over 167 taken decisions (87 at zero)` exactly on
  the folded floor; `markers naming no criterion: 2` at ceiling; acceptance,
  chain and decision mandates all OK; criteria added or newly claimed: 0.
- Full hive backend suite with the same Postgres env → 4812 passed,
  38 skipped (service-backed), 0 failed.
- UI/API/agent parity gates re-run at this head, all exit 0:
  `check-frontend-api-routes` (183 call sites → 262 routes),
  `check-frontend-typed-client`, `check-api-route-contracts` (312 handlers,
  0 canned), `check-route-permissions` (42 declared), `check-public-routes`
  (11 unauthenticated paths declared), `check-shipped-surface-truth`.
- `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (1217 = 1217, base c07d15f31fc2,
  candidate 6fe64448e7d5).
- Premature-closure scan at this head: no fixes/closes/resolves keyword in
  c07d15f31f..HEAD commit subjects/bodies (grep exit 1); PR body "Refs
  #2277" only.
- Remote CI at head 6fe64448e7d5 (read-only `gh pr view 2562` refresh):
  81 checks, 70 SUCCESS (incl. `Quality / Acceptance state`, `Quality / Mypy
  strict`, `Quality / Vulture`), 3 SKIPPED, 0 FAILED, 7 IN_PROGRESS at read
  time (integration-scope, coverage x2, test, container scan, e2e,
  docker-build).

## Independent verification (2026-11-28, head b72f137eb4, repair round a251067d912e)

The previous round's evidence was rejected on process only: the verification
worktree changed mid-run when this note's docs commit moved the head
(6fe64448e7 → b72f137eb4). This round re-captured every piece of evidence AT
head b72f137eb4 with the head held stable; only this docs commit moves it
afterward. No code change was needed or made.

- Prior job's deterministic checks re-matched: `uv sync --locked --extra dev`
  ok; `ruff check .` / `ruff format --check .` clean; targeted
  `test_workspace_agent_identity.py` + `test_workspace_agent_persona_routes.py`
  → 26 passed; `check-suite-inventory.py --suite
  packages/hive-conductor/backend/tests` ok (4850 identities).
- Production surfaces re-read at this head: `services/workspace_agent.py`
  (`DEFAULT_PERSONA_TEMPLATE_ID = "program_manager"` read at call time in
  `_existing_or_materialized`; `set_workspace_agent_persona` validates before
  the lock and rewrites only `config.persona.template_id`),
  `routes/workspaces.py:450-497` GET/PUT `/{workspace_id}/agent`
  (404/403/422/409 fail-closed), agent tool
  `services/chat_completion.py:2213` calling the same service, UI
  `WorkspaceAgentPersona.tsx` on `/v1/workspaces/{id}/agent`, mounted in
  `AppShell.tsx:317`.
- AC-5 red-check re-proven out-of-tree at this head: a /tmp pytest plugin
  (`-p ac5_mutation_plugin`, lazy import after conftest) monkeypatched
  `workspace_agent.DEFAULT_PERSONA_TEMPLATE_ID` to `pm_fleet`; the pin test
  failed exactly at its default assertion (`assert 'pm_fleet' ==
  'program_manager'`, test_workspace_agent_identity.py:369); the unpatched
  control run passed; `git status` clean afterward.
- CI-exact acceptance-state gate against a **fresh** Postgres
  (`auto2277-pg18`, pgvector:pg18, maistro/maistro/maistro_test dropped and
  recreated, vector extension, `uv sync --locked --all-extras`,
  `maistro-evolve` editable, `pytest-timeout`, `uv run alembic upgrade head`
  → 074): `uv run python scripts/check-ac-state.py --run-tests --ratchet
  --mandate c07d15f31fc2275739ef05e637f2826b33c70b91` → **exit 0**;
  `design coverage: 44.7934% over 167 taken decisions (87 at zero)` exactly on
  the folded floor; `markers naming no criterion: 2` at ceiling; acceptance,
  chain and decision mandates all OK; criteria added or newly claimed: 0.
  (`quality/ac-state.json` is gitignored; tree stayed clean.)
- Full hive backend suite with the same Postgres env → 4812 passed,
  38 skipped (service-backed), 0 failed.
- Parity gates re-run at this head, all exit 0:
  `check-frontend-api-routes` (183 call sites → 262 routes),
  `check-frontend-typed-client`, `check-api-route-contracts` (312 handlers,
  0 canned), `check-route-permissions` (42 declared), `check-public-routes`
  (11 declared), `check-shipped-surface-truth`.
- `check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` → exit 0 (1217 = 1217, base c07d15f31fc2,
  candidate b72f137eb4f5).
- Premature-closure scan at this head: closure-keyword grep over
  c07d15f31f..HEAD subjects/bodies → exit 1 (none).
- Remote CI (read-only `gh pr view 2562`, at PR head 6fe64448e7d5 — the
  parent of this head, delta = this note series only): 77 SUCCESS,
  3 SKIPPED, 0 FAILED, 1 IN_PROGRESS (`Coverage gate (publish-set floor +
  diff coverage)`); `Quality / Acceptance state` COMPLETED / SUCCESS.
  Checks at b72f137eb4 itself remain UNVERIFIED remotely (no push from this
  lane); every gate was re-run locally at that head instead.
