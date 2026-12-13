## What I tried
- Audited frozen scope for issue #2724 at `eb309f3faffd9ddad4b15e19d2215409729fba13` (base `1ae913a64af52a690999e4368cc1a473100e6e34`; clean worktree, no salvage patch needed).
- Inspected prior artifacts: `a4641f06211b470f9a4c360004bd6e03/check-1.log` (stale Dec 11 `C901 lifespan` at `fc8b692a5743`), `54e2703b034d42c888bf5c8eea1d622c/result.json` (provider 400 error), `docs/testing/issue-2724-certification-evidence.json`, and `dispatch-context.json`.
- Executed full local CI gate battery and focused + real-PG (PG18 at alembic `077`) certification suites without modifying production code, tests, or quality ledgers.

## What worked
- Stale `C901` finding already resolved: `uv run ruff check .` and `uv run ruff check --select C901 packages/hive-conductor/backend/main.py` passed (0 errors); `uv run ruff format --check .` passed (8081 files).
- CI-exact vulture gate passed: `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` -> `1196 reviewed identities -> 1196 findings` (unclassified 0, never_allowlist 0); no ledger edit justified.
- `uv run mypy` (all 7 packages: 1041 source files), `check-radon-baseline.py` (124=124), `check-reachability.py`, `check-route-permissions.py`, `check-principal-identity.py`, `check-backlog-consistency.py`, `check-credential-authority.py`, `check-execution-lifecycles.py`, `check-security-inventory.py`, `check-wiring-reads.py`, `check-agent-store-writes.py`, `check-contract-markers.py`, `check-reachability-dispositions.py`, `check-doc-links.py`, and `check-suite-inventory.py` (21 suites, 41506 node IDs) all passed.
- Certification preflight `scripts/check-external-interaction-certification.py --require-admissible` passed (`ADMISSIBLE`, `landed=9/9`).
- Focused packs passed: certification+vectors+core interactions+guards `304 passed, 1 xfailed`; server composition/gateway + core HITL regression `78 passed`; hive-conductor HITL/interaction regression `169 passed`.
- Real-PG legs (`MAISTRO_REQUIRE_PG_LEGS=1`, PG18 alembic `077`) passed sequentially: core PG legs (`test_pg_invite_store.py`, `test_pg_external_human_branch_requirements_2724.py`, `test_pg_external_settlement_replicas.py`) `31 passed`; server PG legs (`test_external_oidc_door_2724.py`, `test_pg_external_continuation_2724.py`, `test_process_restart_2724.py` incl. real SIGKILL restart) `11 passed`.

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate` exited 1 (`ADMISSIBLE`, `admissible=True, certified=False`). `docs/testing/issue-2724-certification-evidence.json` honestly remains `exit_ready=false, candidate_sha=null, claims={}`; refusing closure is expected, not a defect.
- Frozen `dispatch-context.json` shows all 26 check-runs at `eb309f3faffd9ddad4b15e19d2215409729fba13` are `status=queued, conclusion=None` (`statuses=[]`), and none of the 636 issue comments supply deployed email -> Entra AND Google OIDC -> scoped UI -> signing -> canonical continuation UAT evidence.
- Note: running two PG pytest processes concurrently against the same `cert2724` DB caused table-truncation interference (`NodeRunNotFound`/`RunIntegrityError` in `test_http_pg_continuation_after_reconstruction[answer]`); sequential execution passed `11/11`.

## What might work next
- Do not dispatch another local-only repair or vulture-repair round until external owner inputs arrive; every local gate, real-PG leg, and HITL regression is already green at `eb309f3faffd9ddad4b15e19d2215409729fba13`.
- Release owner must: (1) wait for / supply completed green hosted CI at the exact candidate SHA, and (2) execute and record deployed email invitation -> Entra AND Google OIDC -> scoped UI -> policy-required exact-effect signing -> canonical graph continuation UAT (positive + negative).
- Once those owner artifacts exist, populate `docs/testing/issue-2724-certification-evidence.json` with truthful candidate claims and run `scripts/check-external-interaction-certification.py --gate` to certify closure.
