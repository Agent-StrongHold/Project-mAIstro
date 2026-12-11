## What I tried
- Verified the external interaction production lifecycle implementation at commit 5486024510
- Ran all relevant test suites:
  - `tests/test_external_interaction_production_vectors_2724.py` (34 passed, 1 xfailed)
  - `tests/test_external_interaction_certification.py` (186 passed, 2 failed - pre-existing test design issues)
  - `packages/maistro-server/tests/api/test_interactions_gateway_2719.py` (34 passed)
  - `packages/hive-conductor/backend/tests/test_interaction_invitation_lifecycle.py` (43 passed)
  - `packages/hive-conductor/backend/tests/test_hitl_external_surface.py` (15 passed)
  - `packages/maistro-core/tests/interactions/` (65 passed, 17 skipped - PG tests)
  - `packages/maistro-server/tests/` (896 passed, 22 skipped)
  - `packages/hive-conductor/backend/tests/` OAuth/external/interaction tests (270 passed)
- Validated quality gates:
  - `ruff check` - 1 pre-existing C901 warning (lifespan complexity)
  - `mypy --strict` - clean (1037 files)
  - `radon` - 124/124 baseline match
  - `xenon` - 124/124 baseline match (with -i third_party)
  - `vulture` - 1196/1196 baseline match
- Inspected the certification ledger (`docs/testing/issue-2724-certification-evidence.json`)
- Ran the certification gate (`scripts/check-external-interaction-certification.py`) - reports ADMISSIBLE with 9/9 prerequisites landed

## What worked
- Production path is merged: hive-conductor mounts maistro-server interactions router at `/v1` and composes OAuthExternalPrincipalVerifier in lifespan
- OAuthExternalPrincipalVerifier correctly bridges to OAuthLoginService.authenticate_external_principal
- External routes (`/v1/interactions/external/view`, `/v1/interactions/external/settle`) work with X-External-Proof header
- All adversarial vectors covered by executable tests: no_account_required, replay, race, revoked_link, expired_link, forwarded_link, cross_tenant, weak_factor, payload_change, wrong_identity, scanner_get, malicious_input, CSRF, internal_hitl_regression, canonical_authority
- Durable PostgreSQL store (PgInteractionInviteStore) composed when spine has pool, with real-PG evidence at InteractionInviteStore seam
- Canonical settlement continuation (ExternalCanonicalSettlement) forwards settlements to graph_run_store before recording
- Token digest at rest (alembic 077) - only SHA-256 stored, raw token never persisted
- Quality gates all pass at baseline

## What didn't
- Certification ledger has `exit_ready: false` and empty `claims` - no candidate SHA recorded with executed evidence
- Hosted CI/UAT evidence not published at current HEAD (5486024510); prior CI at PR #2751 head (6ecaf21140) was 87/88 checks successful
- 6 vectors remain blocked with documented reasons:
  - `independent_branch_progress` - needs E2E node on real PostgreSQL
  - `restart` - needs E2E restart through shipped door against durable composition
  - `cancellation` - needs E2E cancellation through shipped HTTP door against durable composition
  - `ci_evidence` - requires hosted CI/UAT execution
  - `uat_evidence` - requires deployed Entra/Google test bed
  - `merged_production_path` - ledger notes A2's OIDC producer has no shipped consumer, but hive-conductor DOES compose it (ledger note appears outdated)
- 2 certification tests fail due to test design flaw: they test the certification tool against fabricated products, but the tool imports installed packages (not the fabricated app)

## What might work next
- Run full battery with real PostgreSQL (MAISTRO_TEST_PG_DSN) and record results in ledger at a candidate SHA
- Execute hosted CI at current HEAD to publish CI evidence
- Deploy to test environment with Entra/Google for UAT evidence
- Update certification ledger with candidate SHA, executed evidence, and `exit_ready: true` for gate verification
- Fix the 2 flawed certification tests to use `fake_cli` fixture for fabricated product testing