## What I tried
- Audited branch `auto-2724-2724-certify-external-interaction-production` at `ab66d5d1d9` (base `e8bc35e646` already ancestor; clean working tree; prior jobs `15fc6d0d...` failed on provider 403/rate-limit, no `check-*.log` in current job dir).
- Ran the full local CI-gate battery (`check-vulture-baseline.py`, `check-radon-baseline.py`, `check-suite-inventory.py`, `check-promotion-surface.py`, `check-durable-table-inventory.py`, `check-public-routes.py`, `check-route-permissions.py`, `check-api-route-contracts.py`, `check-principal-identity.py`, `check-cross-package-imports.py`, `check-wiring-reads.py`, `check-model-egress.py`, `ruff`, `mypy`, `check-external-interaction-certification.py`).
- Discovered a real blocking CI failure missed by prior rounds: `scripts/check-promotion-surface.py` (`.github/workflows/ci.yml:273`) failed with 20 unprotected promotion-surface gaps because `ExternalOidcProviderSettings.resolve()` in `packages/maistro-core/src/maistro/config/settings.py` imported `maistro.interactions.oidc` (and transitively `maistro.graph.durable_runs.*` and `maistro.graph.*`), and `settings.py` is on `maistro_rsi.autorun`'s AST import closure.
- Moved `resolve_oidc_provider_settings` into `packages/maistro-core/src/maistro/interactions/oidc.py`, updated `packages/maistro-server/src/maistro_server/main.py:_compose_principal_verifier`, removed the `maistro.interactions` import from `settings.py`, added 4 unit/regression tests in `packages/maistro-core/tests/interactions/test_oidc_principal_verifier.py` and inventory note `docs/testing/inventory-notes/2724-a10-oidc-promotion-surface-boundary.md` (`+4` in `packages/maistro-core/tests`).
- Re-ran CI gates, non-PG suites, internal HITL regression, and real PG18 (`maistro-2724-fe241628-pg`, alembic 077, `MAISTRO_REQUIRE_PG_LEGS=1`, stopped afterward).

## What worked
- `uv run python scripts/check-promotion-surface.py`: repaired from 20 gaps (exit 1) to `promotion surface: ok` (exit 0).
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0 (`1196 -> 1196`, `unclassified: 0`, no ledger edit needed).
- `uv run python scripts/check-radon-baseline.py` (`124 -> 124`), `uv run ruff check .`, `uv run ruff format --check .` (8036 files), `uv run mypy` (1039 source files), `uv run python scripts/check-suite-inventory.py` (21 suites, 41291 nodes): all exit 0.
- Real PG18 pack (`MAISTRO_REQUIRE_PG_LEGS=1`, alembic 077): 41 passed, 0 skipped across `test_pg_invite_store.py`, `test_pg_external_settlement_replicas.py`, `test_pg_external_human_branch_requirements_2724.py`, `test_pg_external_continuation_2724.py`, `test_external_oidc_door_2724.py`.
- Certification/vectors/interactions suites: 326 passed, 1 xfailed; hive-conductor HITL regression: 90 passed; `oidc.py` coverage 93% (100% of `resolve_oidc_provider_settings` and `settings.py` diff lines).
- `uv run python scripts/check-external-interaction-certification.py`: ADMISSIBLE `landed=9/9` (exit 0). Fail-closed ledger `docs/testing/issue-2724-certification-evidence.json` kept honest (`exit_ready: false`, `claims: {}`).

## What didn't
- `uv run python scripts/check-external-interaction-certification.py --gate`: exit 1 (`ADMISSIBLE`, `certified=False`) because `exit_ready` is honestly `false` and AC4 (hosted CI at a pinned candidate SHA and deployed Entra ID + Google UAT over real email/browser/signing) is unreachable from a local no-push lane.
- Current job dir `/home/dev/maistro/jobs/4b3c1d52e5304979885d48e57c77855b` had no `check-*.log`; historical `a4641f06.../check-1.log` (`C901 lifespan`) is already resolved and not reproduced.

## What might work next
- Owner/release operator: push this promotion-surface-repaired branch, verify all hosted CI legs (including `check-promotion-surface.py` and diff-coverage) are green at the pinned candidate SHA, and execute deployed Entra ID + Google UAT (email delivery, scoped UI, policy-required signing, restart/replay/race/revoked/forwarded links, cancellation, canonical Run continuation).
- Only after hosted CI + deployed UAT evidence exist at that exact SHA, flip `docs/testing/issue-2724-certification-evidence.json` (`exit_ready: true`, `candidate_sha`, `claims`) and pass `scripts/check-external-interaction-certification.py --gate`.
