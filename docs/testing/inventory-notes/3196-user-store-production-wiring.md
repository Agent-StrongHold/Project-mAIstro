---
inventory-delta:
  packages/maistro-server/tests: +1
---
# 3196-user-store-production-wiring

Regression guard for the #3196 production bug confirmed on `16d1e3c90`:
`verify_api_key` resolves every principal through
`maistro_server.api.auth._user_store_from_app`, which reads
`app.state.user_store` — an attribute nothing in production ever set. The
lifespan wired only `app.state.container`, while the container it builds
always carries a real User store (`create_container` → `wire_user_store`,
memory the no-database fallback), so every authenticated request on the real
app died at `_canonicalize_principal` with 503 "User store is not
configured". The suite stayed green only because tests install the attribute
themselves (`_identity_test_support.install_user_store`).

- `main.py` now bridges `app.state.user_store = container.user_store`
  immediately after `app.state.container = container`, wherever the container
  is set, so both accessors (auth's app-state attribute, session_auth's
  `app.state.container.user_store`) name the one store the container
  selected. Bridging, not an accessor rewrite: the accessor change would have
  broken every test-side installer — including the formal model's bare
  `FastAPI()` fixture (`3196-formal-identity-store-repair.md`) whose app has
  no container at all.
- New `packages/maistro-server/tests/test_user_store_production_wiring.py`
  (+1 test, 0 removed): enters the REAL lifespan
  (`main.app.router.lifespan_context(main.app)`) with auth on and one
  `principal:secret` entry, installs nothing, and asserts (a) the bridge
  (`app.state.user_store is app.state.container.user_store`), (b) an
  authenticated `GET /v1/tasks` returns 200 with the empty page — 503 before
  the fix, reproduced red-then-green — and (c) the API-key principal owns a
  canonical `maistro.users` row in the bridged store afterwards.

Hygiene: the test module resets `app.state.container` and
`app.state.user_store` to `None` around itself (same shape as
`test_worker_yaml_config_startup.py`) so bare-app 503 assertions in
neighboring files keep their precondition.

Verification: `uv run pytest packages/maistro-server/tests -q -p
no:cacheprovider -k "not postgres"` → 901 passed; the same command on the
un-fixed tree fails the new test at the 503 state. Manual repro on a real
uvicorn subprocess (auth on, valid bearer, `POST /v1/tasks`): 503 before,
202 with `user_id` resolved after.
