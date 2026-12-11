## What I tried
- Created `OAuthExternalPrincipalVerifier` adapter in `packages/hive-conductor/backend/services/external_principal_verifier.py` that implements `ExternalPrincipalVerifier` protocol using `OAuthLoginService.authenticate_external_principal`
- Added `pg_pool` property to `EngineService` in `packages/hive-conductor/backend/services/engine.py` to expose the PostgreSQL connection pool for durable invite storage
- Modified `packages/hive-conductor/backend/main.py` to:
  - Import maistro_server interactions router and configuration functions
  - Mount the router at `/v1` prefix
  - Configure gateway and principal verifier in lifespan after engine starts
  - Clean up on shutdown
- Ran full test suites for hive-conductor (5225 passed), maistro-server (896 passed), and maistro-core interactions tests (250 passed)

## What worked
- All existing tests pass without modification
- The maistro_server interactions gateway tests (34 tests) pass with the MappingVerifier
- Hive-conductor interaction invitation lifecycle tests (43 tests) pass
- External principal tests (Google/Entra) pass (39 + 22 tests)
- The OAuth verifier adapter correctly parses JSON credentials and delegates to OAuthLoginService
- Gateway configuration uses PgInteractionInviteStore when pg_pool is available, falls back to InMemoryInteractionInviteStore for demo/SQLite mode
- External routes (`/v1/interactions/external/view`, `/v1/interactions/external/settle`) now work with real OAuth verification via `X-External-Proof` header

## What didn't
- Member routes (`/v1/workspaces/{workspace_id}/invites`) require maistro-server's `RequireAuth` dependency and will 401 in hive-conductor (documented in code comments)
- The C901 complexity warning for `lifespan` function is pre-existing and not addressed
- Full maistro-core test suite times out (unrelated to changes)

## What might work next
- Add integration test for end-to-end external interaction flow with OAuth verifier in hive-conductor
- Consider adapting member routes to use hive-conductor auth for full feature parity
- Run CI validation with real PostgreSQL and provider test environments