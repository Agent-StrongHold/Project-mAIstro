# maistro-server

> **Owner direction (2026-12-28):** [Core, server and Workshop](../../docs/architecture/CORE-SERVER-WORKSHOP.md) defines the product layers. `maistro-core` holds functionality a CLI or API can use, `maistro-server` holds the full API surface and UI-enabling functionality, and `packages/maistro-workshop` is the UI. Hive Conductor is the checklist of capabilities to reimplement.

FastAPI HTTP service wrapping `maistro-core`.

## Dashboards

- **Knights / Armory / etc.** — HTML under `dashboard/` at **`/dashboard/`** (existing Maistro web UI).
- **Hive Conductor shell** — `src/maistro_server/static/hive/` at **`/conductor/`**
  (health + tasks against the same origin: `GET /health`, `GET /health/live`,
  `GET /health/startup`, `GET /health/ready`, `GET`/`POST /tasks`).

The upstream `HiveConductor` Git repo currently has **no commits**; the Conductor shell is maintained here.
