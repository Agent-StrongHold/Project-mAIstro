# #2552 — repair round at sync head `a19f0a607f6f` (job 16e15a37b8b84b92a75389cf66cdb7d9)

Round type: **validation only** — the branch had already been develop-synced
(merge commit `a19f0a607` merging `2f462f5ce8da` into `auto-2552`); the prior
verify job (`a6625e1d2`, head `c8af19570`) passed 7/7 deterministic checks. This
round re-proves every acceptance criterion at the new head and confirms no
develop content invalidated the implementation. **No source changes were
needed**; the only commit here is this note.

## Snapshot processed

Exactly: issue #2552 at head `a19f0a607f6f436648cb1de302f40e67560bd595`,
base `2f462f5ce8dae720c495e8df25388e0bcd674653`, surfaces
`module_registry.py`, `home_layouts.py`, `test_module_registry.py`,
`contracts.py`, `test_governed_contracts.py`,
`docs/testing/inventory-notes/2552-module-registry.md`. Nothing else touched.

## Deterministic validation executed at `a19f0a607` (all green)

| Command | Result |
|---|---|
| `uv sync --locked --extra dev` | env matches lock; idempotent on re-run; pytest 9.2.0 **is** the locked version |
| `uv run ruff check .` | All checks passed |
| `uv run ruff format --check .` | 7667 files already formatted |
| `uv run pytest packages/hive-conductor/backend/tests/test_module_registry.py -q` | **65 passed** (matches the +65 inventory delta) |
| `uv run pytest packages/maistro-core/tests/tools/test_governed_contracts.py -q` | **53 passed** (matches the +2 inventory delta) |
| `uv run python scripts/check-suite-inventory.py --suite packages/hive-conductor/backend/tests` | ok — 4997 collected = baseline counts + all note deltas |
| `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` | ok — 19906 collected, 0 duplicates/byte-identical files |
| `REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 uv run pytest packages/hive-conductor/backend/tests -q --timeout=120` | **4876 passed, 121 skipped** in 266s (CI producer parity) |
| `uv run pytest packages/hive-conductor/backend/tests/test_home_layout_service.py packages/hive-conductor/backend/tests/test_home_routes.py -q` | **67 passed** — the registry seam did not perturb the shipped Home suites (inventory-note claim re-proven) |
| `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI's exact args) | rc 0 — 1208 reviewed identities = 1208 findings; no ledger edit needed or made |

## Acceptance criteria vs reachable production code (re-read at this head)

- **Typed versions/schemas; registration without routes** — `MODULE_DESCRIPTOR_VERSION = 1`
  with closed `_DESCRIPTOR_VERSIONS` (unknown envelope fails closed,
  `test_unknown_descriptor_envelope_version_fails_closed`); config/context
  validated through `maistro.tools.contracts.validate_tool_arguments`;
  `default_registry()` registers the eight first-party modules programmatically
  at import. `git diff 2f462f5ce..HEAD` touches no file under `routes/` — no
  install/discovery routes added.
- **Honest discovery** — `discover()` filters by host, resource type, caller
  scopes, release availability (`services.optional_modules` gate, recursive
  dependency availability) and reports the reason; unknown host/resource-type
  queries and unknown ids/versions raise typed errors
  (`IncompatibleHost`, `IncompatibleResourceType`, `UnknownModule`,
  `UnknownModuleVersion`), proven by the named tests at lines 325/370 of the
  test file.
- **Named governed actions; server re-authorizes** — actions carry
  `capability` (slot+provider resolved live against the canonical engine
  registry `services.engine.get_engine().capabilities` — no parallel
  capability registry is created) or a `service` seam from the closed
  `GOVERNED_SEAMS` table (method/path/handler facts live only in reviewed
  code; `test_action_smuggling_an_endpoint_field_is_rejected` line 198).
  `resolve_action` re-runs availability + resolution +
  `_reauthorize` (`services.authorization.principal_has_permission`) on every
  call — line 527 test proves refusal without the permission. Registration
  derives permissions from the shipped policy tables (`known_permissions()`).
- **User/Agent shared contract; no M9 dependency** — both Home doors
  (`save_layout` user route path and `compose_adaptive` Agent path) call the
  same `_validate_module_kinds` → `registry.validate_regions` seam
  (`home_layouts.py` diff); `test_public_save_path_consults_the_registry`
  proves the wiring by swapping in an empty registry. No marketplace/M9 import
  exists in `module_registry.py`.
- **Meaningful tests incl. real Goal/backlog registration** —
  `test_first_party_modules_instantiate_against_a_real_goal_and_backlog_item`
  (line 723) creates a canonical Goal via `maistro.goals.sqlite_store.SqliteGoalStore`
  on a real aiosqlite connection, a real backlog item via `services.backlog.create_item`,
  instantiates both representations and stores them through the real
  `home_layouts.save_layout`. No behavior mocks.

## Inventory notes

`docs/testing/inventory-notes/2552-module-registry.md` needed **no update**:
both suite gates pass against `baseline.json + sum(deltas)` including its
`+65 / +2` front-matter, and its per-criterion test map matches the executed
counts.

## Environment incident (self-inflicted, fully recovered)

Running `uv pip install -r packages/hive-conductor/backend/requirements.txt`
in parallel with the suite-inventory gate transiently corrupted collection
(pytest metadata race during the concurrent install); restored with
`uv sync --locked --extra dev`, re-ran the gate green, and confirmed sync is
idempotent. No repo file was touched by the incident.

## Residual risks

- Hosted diff-coverage gate (per-file 90/80) and the one-process combined run
  (`tests/ + backend/tests`) are green on the hosted merge-queue evaluation per
  the lane brief; not re-run locally (require full-tree coverage producers /
  very long runtime; this branch touches no root-tree file).
- The GH006 merge-queue block is a hosted-side condition; nothing local can
  clear it (no push is permitted from this lane).
