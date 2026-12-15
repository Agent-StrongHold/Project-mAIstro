---
inventory-delta:
  tests/: +3
---

# Workshop host-deploy packaging continuity

Production packaging continuity for the actual Workshop app (core.host +
core.shell): the physical extraction had already moved the root compose
`core-host` service onto `packages/core.host/Dockerfile`, but the deploy
tooling, installer docs and active runbooks still referenced the retired
`hive-conductor` app — `deploy/staging/docker-compose.staging.yml` extended a
service that no longer existed, so every staging render failed, and
`staging-deploy.sh` built/smoked container names that no longer exist.

## Production changes

- `deploy/staging/docker-compose.staging.yml` — the app service extends the
  trunk `core-host` (inherited container `maistro-core-host`); the retired
  `hive-conductor` service is gone (single-app stack, no dual rollout); the
  canonical volume vocabulary (`pgdata`, `workspace-data`, `conductor-data`)
  is unchanged, with `conductor-layout-check` still guarding the legacy
  `/data` layout.
- `docker-compose.yml` — the Workshop UI port is now bound via
  `CORE_HOST_UI_BIND_HOST` (loopback default), independent of the engine's
  `MAISTRO_BIND_HOST`; unset falls back to the legacy variable so existing
  .env files keep prior behavior. No auth-off override and no tunnel service
  exist (the app always requires login).
- `deploy/staging/staging-deploy.sh` — builds/rolls `maistro-server` +
  `core-host`; backfill inspects `maistro-core-host`; smoke probes the app's
  `/health/ready` inside `maistro-core-host` (same probe the trunk compose
  healthcheck uses — honest readiness, real endpoint).
- `deploy/staging/README.md`, `docs/install/deployment-topology.md`,
  `docs/install/default-installer.md`, `docs/install/resolver-matrix.md`,
  `docs/install/comparisons/observability.md`, `.env.example`, `install.sh`
  — stale app names and deleted `packages/hive-conductor` paths point at the
  real app; image-vocabulary text matches what
  `packages/maistro-bootstrap` pins (`ghcr.io/agent-stronghold/core-host`).

## Test changes

- `tests/test_staging_deploy_tooling.py`:
  - `test_staging_compose_renders_the_ratified_vocabulary` — rendered
    service list now `{conductor-layout-check, core-host, langfuse, litellm,
    maistro-server, postgres, postgres-layout-check}`; asserts the app's
    container name, bridge URL, and engine-healthy dependency through the
    real `docker compose config` renderer.
  - +3 tests (and one `_published_host_ips` helper) round-trip the UI-only
    bind through the real renderer: loopback default with no overrides,
    independence in both directions (engine 0.0.0.0 with the UI pinned to
    loopback; UI on a LAN address with the engine on loopback), and the
    legacy `MAISTRO_BIND_HOST` fallback for existing .env continuity.
  - The merged-env scenario `match` gained an exhaustive `case _` arm so
    `proc` is definitely bound (static-analysis fix, no behavior change).

## Validation evidence

- `docker compose -f deploy/staging/docker-compose.staging.yml config
  --format json` and `docker compose -f docker-compose.yml config --format
  json` both exit 0 with dummy env (placeholder values only).
- `uv run pytest tests/test_staging_deploy_tooling.py -q` — see the commit
  message for the exact counts.
