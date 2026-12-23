# sigterm-drain-identity-store

Front-matter note: this change moved no collected counts (0 tests added,
0 removed — a driver-fixture repair inside an existing test), so per the
ledger's grammar it records no `inventory-delta` block. The earlier prose
delta line violated `DELTA_LINE_RE` and made
`scripts/check-suite-inventory.py` exit 2 before the ledger could load;
repaired in the #3196 production-wiring change.

Follow-on to `identity-store-app-state-test-repair.md`: the one #3196 fixture
gap that repair could not reach. The drain test in
`packages/maistro-server/tests/test_sigterm_shutdown.py` does not build a
`FastAPI()` app in-process — its driver spawns a real server subprocess
(`python -c`, uvicorn serving `maistro_server.main:app` with the in-memory
spine, auth off, an API key in `API_KEYS`) — so neither the `tests/api`
conftest path bootstrap nor an `install_user_store(app)` call after app
construction applies. Under #3196 `verify_api_key` resolves the API-key
principal through `app.state.user_store` and fails closed with 503 when the
store is absent (`api/auth.py`, `_user_store_from_app`), so the test's
`_submit_task` POST `/v1/tasks` — the call that puts the task in flight
*before* SIGTERM — died with `HTTP Error 503` and the drain contract was
never exercised.

- The drain test's driver now bootstraps the same shared double the API suite
  uses: `sys.path.insert(0, <tests/api>)`, then
  `from _identity_test_support import install_user_store` and
  `install_user_store(main.app)` before serving. The path is
  `_IDENTITY_TEST_SUPPORT_DIR` in the test module (the subprocess runs from
  `-c`, so no conftest applies). The real `ensure_canonical_user` door still
  runs — no mock bypasses identity resolution; the principal is minted into
  an `InMemoryUserStore` exactly as in `tests/api`.
- The other two tests in the file are untouched: the shutdown-callback test
  makes no principal-bearing request, and the sandbox-orphan test's
  `/health/startup` probe is unauthenticated.

No test functions added or removed; no assertions changed. The 503 was not a
drain race: it fired at `_submit_task`, before any signal was sent.
Verification: the drain test passes 3× consecutively
(`test_sigterm_drains_bounded_marks_failure_and_exits`, 7.4s / 7.4s / 7.4s);
`ruff check` and `ruff format --check` clean on the file.
