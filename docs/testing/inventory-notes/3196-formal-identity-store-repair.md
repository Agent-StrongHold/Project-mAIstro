# 3196-formal-identity-store-repair

Test-fixture repair for the formal conformance suite, same shape as
`identity-store-app-state-test-repair.md` applied to the one bare-app model
test that change missed.

`formal/models/test_server_middleware_and_auth_contracts.py::
test_real_maistro_server_asgi_middleware_and_auth_chain` built a bare
`FastAPI()` with only a `dependency_overrides[get_settings]` — a pre-identity
app. Under #3196, `verify_api_key` canonicalizes every principal through
`maistro_server.api.auth._user_store_from_app` (it reads `app.state.user_store`
and fails closed with 503 "User store is not configured" when absent), so the
test's two valid-key cases returned 503 instead of 200. Red on every #3196
head since `aecdc24c3`; CI surfaced it only once the gates above
formal-conformance cleared.

- The model now reuses the server suite's own shared double: a new
  `_load_identity_test_support()` loader imports
  `packages/maistro-server/tests/api/_identity_test_support.py` (the same
  `install_user_store(app)` the server's bare-app API tests use) and the
  setup block installs it right after `FastAPI()` — a real `InMemoryUserStore`,
  not a mock, so `ensure_canonical_user` runs for real and creates the
  `alice`/`ops` service-account rows idempotently on first sight.
- No test functions added or removed; no assertions changed (413/400/401/200
  cases and security-header checks are byte-identical). Collected node IDs are
  unchanged, so this note intentionally carries no `inventory-delta` block —
  per `scripts/check-suite-inventory.py`, a change that moved no count records
  no delta.

Verification: `uv run pytest formal/models/ -q -p no:cacheprovider` →
734 passed, 4 skipped; `uv run python scripts/check-formal-oracle-independence.py
--base ce6bfccf70b5` → exit 0 (a formal *model* changed, not the oracle
fixture).
