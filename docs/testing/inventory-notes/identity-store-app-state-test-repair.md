---
inventory-delta:
  packages/maistro-server/tests/api: +0 tests, +2 support files, 12 restored-to-green files
---
# identity-store-app-state-test-repair

Mechanical test repair accompanying the production change in
`packages/maistro_server/api/auth.py` / `api/ws.py`: `verify_api_key` (and the
WS gate) now canonicalize principals against the container's User store
(`app.state.user_store`), failing closed with 503 when absent. Tests that
built bare `FastAPI()` apps (or used the production `app` outside its
lifespan) had no store and 503'd.

- New `packages/maistro-server/tests/api/_identity_test_support.py`: shared
  `install_user_store(app)` test double attaching an `InMemoryUserStore`.
- New `packages/maistro-server/tests/api/conftest.py`: path bootstrap so the
  sibling import resolves under `--import-mode=importlib` (no `__init__.py`
  added; conftest loads by path before any test module).
- 25 bare-app test files: `install_user_store(app)` after every `FastAPI()`
  construction (58 sites), imports ruff-canonicalized.
- 5 production-app-importing files (`test_a2a_api.py`, `test_runs_api.py`,
  `test_task_workspace_scope.py`, `test_cancellation_receipts_1242.py`,
  `test_tasks_run_identity.py`): store installed in the `client` fixture.
- `test_cookie_csrf_2315.py`: fabricated `_request()` scopes now carry a
  store-bearing app, mirroring `test_auth.py`'s precedent.

No test functions added or removed; no assertions changed. Verification:
full API suite `pytest packages/maistro-server/tests/api -q -x --timeout=120`
→ 827 passed, 14 skipped; `ruff check` and `ruff format --check` clean on
`tests/api/`.
