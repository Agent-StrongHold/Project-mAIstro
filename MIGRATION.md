# Migration notes

Breaking renames that touch images, container names, environment variables,
or on-disk paths ship here, with the operator steps or an explicit statement
that no automated migration is provided.

## 2026-12 — the engine is `maistro-server` (#2672)

The engine was renamed `maistro-engine` → `maistro-server`; the environment <!-- legacy-name: maistro-engine -->
prefix `MAISTRO_ENGINE_*` became `MAISTRO_SERVER_*`. The Python entrypoint <!-- legacy-name: maistro-engine -->
was already `python -m maistro_server.entrypoint`, so this aligns the shipped
name with the module that has always run. No data format, API contract,
database schema, or authentication credential changes — the rename is names
only. <!-- legacy-name: maistro-engine — this note documents the rename itself -->

What changed, and what each break means for an existing deployment:

| Surface | Before | After | Existing deployments |
|---|---|---|---|
| Compose service / container name | `maistro-engine` <!-- legacy-name: maistro-engine --> | `maistro-server` | A plain `up -d` on the new compose file only **adds** the new container: the still-running `maistro-engine` is not in the file anymore, so it lingers as an orphan still bound to the published API port. The shipped paths retire it automatically — `install.sh` and `maistro upgrade` run `up -d --remove-orphans`, which removes containers for services the file no longer defines. If you run Compose by hand, use `docker compose up -d --remove-orphans` (or `docker compose down` first). The named volumes (`pgdata`, `conductor-data`, `workspace-data`) are declared at the top level of the same compose project, so data carries over unchanged. The in-compose references (`http://maistro-engine:8000`, `depends_on`) are all updated in the same files, so nothing inside the shipped stack breaks. <!-- legacy-name: maistro-engine — the old in-stack URL --> <!-- legacy-name: maistro-engine --> |
| Compose network alias | `maistro-engine` <!-- legacy-name: maistro-engine --> | `maistro-server` | Only breaks a container outside the compose file that was joined to the stack's network and hardcoded the old alias — move it to the new name. |
| Image env var | `MAISTRO_ENGINE_IMAGE` <!-- legacy-name: maistro-engine --> | `MAISTRO_SERVER_IMAGE` | A `.env` that still sets the old spelling is silently ignored: compose falls back to its default (`ghcr.io/agent-stronghold/maistro-server` release pin or the local build). Rename the variable in your `.env`. |
| Published image (GHCR) | `ghcr.io/agent-stronghold/maistro-engine` <!-- legacy-name: maistro-engine --> | `ghcr.io/agent-stronghold/maistro-server` | Existing tags under the old repository keep working but stop receiving updates. Update `image:` pins / pull commands to the new repository. No automated redirect exists — GHCR does not support repository aliases. <!-- legacy-name: maistro-engine — the old GHCR repository --> |
| Local image tags | `maistro-engine:local`, `maistro-engine:test` <!-- legacy-name: maistro-engine --> | `maistro-server:local`, `maistro-server:test` | Scripts and workflows in this repository were renamed together; nothing of yours breaks unless you scripted the old tag yourself. |
| Structlog events | `maistro_engine_started`, `maistro_engine_stopped` <!-- legacy-name: maistro-engine --> | `maistro_server_started`, `maistro_server_stopped` | Dashboards / log greps keyed on the old event names must be updated. This is a log payload change; nothing else consumes these events. |
| Registry cross-references | `maistro-engine#ADR-030` <!-- legacy-name: maistro-engine --> | `maistro-server#ADR-030` | Docs/spec front matter (`repo:`, `substrate:`, `implements:`, `related:`) was renamed in the same change. The `maistro-registry` CLI validates the new form; references written in the old form now fail validation. |
| curl install directory | `~/.maistro/maistro-engine` <!-- legacy-name: maistro-engine --> | `~/.maistro/maistro-server` | An existing install keeps updating **in place at its old path**: `get.sh` detects it and never relocates it, because the Compose project name (and with it the `pgdata` / `conductor-data` / `workspace-data` volumes) derives from the directory name — a silent move would strand your data. Fresh installs use the new path. Moving an existing install yourself requires migrating the volumes (see below). A `.env` on an old-path install is preserved; no credential changes. <!-- legacy-name: maistro-engine — the old install path --> |
| Sandboxes (sbx) | image tags `maistro-engine-tests`, path `/opt/maistro-engine`, kit name `maistro-engine` <!-- legacy-name: maistro-engine --> | `maistro-server-tests`, `/opt/maistro-server`, `maistro-server` | Rebuild the sbx template after updating (`deploy/sbx/build.sh`); running sandboxes keep the old layout until recreated. |

### Moving an existing curl install to the new path (operator-driven)

Not automated, on purpose — the volume names ride on the compose project
name. If you want the new directory name:

1. `docker compose down` inside the old install directory (data stays in the
   named volumes).
2. Rename the directory (`mv ~/.maistro/maistro-engine ~/.maistro/maistro-server`). <!-- legacy-name: maistro-engine -->
3. Recreate the volumes under the new project name, e.g. for `pgdata`:
   `docker run --rm -v maistro-engine_pgdata:/from -v maistro-server_pgdata:/to alpine cp -a /from/. /to/` <!-- legacy-name: maistro-engine -->
   (repeat for `conductor-data` and `workspace-data` if present), then
   `./install.sh` (or `docker compose up -d`) inside the new directory.
4. Verify the stack is healthy before deleting the old volumes.

If you skip all of this, nothing breaks: the old path keeps updating in
place. <!-- legacy-name: maistro-engine --> <!-- legacy-name: maistro-engine — step 2 names the old path; step 3 names the old volume prefix -->
