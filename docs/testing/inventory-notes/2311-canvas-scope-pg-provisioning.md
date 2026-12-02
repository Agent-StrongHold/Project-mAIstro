---
inventory-delta:
  tests/: +0
---

# #2311 recert — `test_canvas_scope_postgres.py` fixture repairs the #2525 fence fallout

No new test nodes. One PG-backed suite that CI never executes with a database
(the server-tests CI step does not set `MAISTRO_TEST_PG_DSN`; only
`test_canvas_supported_path.py` gets a PG service) had gone silently red
against a real PostgreSQL since #2525 (`cc6776f03`, 2026-11-27) added the
Workspace authority fence to `PgProjectScopeStore.create_root`.

## The break

`packages/maistro-server/tests/api/test_canvas_scope_postgres.py` is the
dedicated #2464 evidence — the Run → NodeRun → Attempt → Binding → Invocation
chain carrying one authorized Workspace/Project, tenant separation, and the
foreign-scope refusal — that issue #2311's acceptance cites ("Asset and
Run/Invocation refer to one authorized Workspace and Project, with #2464").
Its `_Tenant.admit_scope()` minted a scratch Workspace id and called
`create_root` directly. After the fence, every `admit_scope()` raised
`WorkspaceNotFound` (`pg_scope_store.py` — `SELECT 1 FROM canonical_workspaces
... FOR UPDATE` finds no row), failing all four tests of the suite against a
migrated PG, while CI kept passing because the suite skips without a DSN.
#2525's own commit message prescribes the canonical repair: "PG-backed
fixtures provision the canonical Workspace through the idempotent
`maistro.testing.postgres.provision_workspace` helper" — core and
hive-conductor fixtures were updated; this server-side suite was missed.

## The repair

`_Tenant.admit_scope()` now provisions the Workspace through
`provision_workspace(self._pool, workspace_id)` before `create_root` — the
same row production composition writes, per #2525's pattern. Test-only; no
production module changed.

## Verification (real PostgreSQL, pgvector:pg18, root alembic chain to head)

- Before: 4 failed (`WorkspaceNotFound` at `pg_scope_store.py:227`).
- After: 4 passed (`test_canvas_scope_postgres.py`, `MAISTRO_TEST_PG_DSN` set),
  including restart reuses the persisted Binding, two tenants hold distinct
  Bindings/scope-qualified ids, and a foreign-scope Run is refused before
  provider dispatch (no Invocation row, gateway sees no request).
- Without the DSN: 4 skipped — unchanged CI parity.
- `test_canvas_supported_path.py` with PG: 10 passed (generate → persist →
  retrieve → render → accept over a PG restart; foreign principal and guessed
  blob id read absence).
- Full `packages/maistro-server/tests` (CI env): 776 passed, 18 skipped.
- Full `packages/maistro-canvas/tests`: 610 passed, 79 skipped.
- ruff check / format: clean. Vulture ratchet (CI args): base == candidate,
  1210 identities. Reachability + dispositions gates: green.
