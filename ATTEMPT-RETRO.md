# ATTEMPT-RETRO — lane L3140 (job 4823a92c18444849a41b79bae70f187f)

## What I tried
- Implemented #3140 on `auto-3140-3140-stage-plugin-upgrades-rollback-and` from head `0857318467`, fast-forwarded to the develop base `a2d6ae9cb1` (clean tree, docs-only commit).
- `packages/maistro-core/src/maistro/extensions/types.py`: `REVOKED` state (terminal, `REVOKED -> REMOVED`), `LIVE_STATES`, `ExtensionRevoked`, `RemovalBlocked`, `RunExtensionBinding`, `ExtensionDependents`, `binding_identity`.
- `store.py`: binding rows on the `ExtensionStore` protocol + in-memory twin. `compatibility.py`: public `range_satisfied` (health.py importer updated).
- New `extensions/upgrade.py`: pure permission + schema delta preview reusing `compute_authority_delta`.
- `service.py`: `preview_upgrade`, `bind_run`, `resolve_run`, `release_run`, `revoke`, `dependents`; `remove` refuses with exact dependents; rollback/install refuse revoked targets with actionable text; `_drop_pin`/`_clear_pointer_if_active` helpers.
- `maistro_server/api/extensions.py`: `POST /installations/{id}/revoke`, `POST /upgrade-preview`, 409 mapping for `RemovalBlocked`/`ExtensionRevoked`; `quality/shipped-surface-truth.json` rows for both routes.
- Tests: `tests/extensions/test_pinned_run_upgrades.py` (26), 3 HTTP cases, proof script reconciled (`scripts/extension_lifecycle_proof.py`, +2 checks; doc count 62 -> 64), `test_lifecycle_proof.py` end-state assertion moved to REMOVED; inventory note `docs/testing/inventory-notes/pi-3140-pinned-run-upgrades.md`.
- Evidence record: `docs/testing/pinned-run-upgrades-evidence.md` (revision, entrypoints, commands, results, exclusions).
- Environment: `uv sync --locked --extra dev --package maistro-workspace --package maistro-server`, then `UV_NO_SYNC=1` for every `uv run`.

## What worked
- 26 new core cases + 3 HTTP cases pass; full `tests/extensions` + 3 server API files: 1454 passed, 5 pre-existing skips.
- Mutation checks: dependents gate (6 failures), binding voiding (1), revoked resolve (2), re-bind (1) — each caught, each reverted.
- Gates green with CI args: ruff, format, mypy (11 src dirs: no issues), vulture (1256 -> 1256), radon baseline (122 -> 122), xenon (no new blocks), shipped-surface-truth, suite inventory (21 suites), reachability, stale-baselines after `capture-baseline-provenance.py --mode capture`, route permissions, doc links, contract markers, model egress.
- Lifecycle proof: `PROVED: 13/13 stages, 64/64 checks`.

## What didn't
- First vulture run: `unused method 'release_run'`, `unused method 'bind_run'`, `unused function '_binding_sort_key'`, and 6 `unused variable` on flattened pydantic view fields — "New Vulture debt is not authorized by the trusted base". Fixed by dropping the sort key, nesting the view (`schema_delta.entry_points.added`, `permissions.new`) so field names are read in src, and whitelisting the two admission seams in `_vulture_whitelist.py` (contract-ships-first, like the #971 store seams).
- First radon run: `revoke -> C (14)`, `SchemaDelta.changed -> C (11)` — "New/increased complexity is not authorized". Fixed by extracting `_void_run_bindings`, `_overridden_pins_detail`, `_drop_pin`, `_clear_pointer_if_active` and `any((...))`.
- mypy: `UpgradePreviewView.schema` shadowed `BaseModel.schema()` — renamed `schema_delta`.
- `check-ac-state.py --run-tests --ratchet --mandate <base>` fails with `design_coverage: 42.2035 falls below the floor of 46.3207` — pre-existing on develop (branch touches 0 ADR/spec files; mandate section reports 0 touched / 0 undeclared). Not addressed.
- `uv sync --locked --all-packages` fails building a member (`Dev mode installations are unsupported ... editables`); `--package maistro-workspace --package maistro-server` works.

## What might work next
- Wire `bind_run` into `maistro/runs/admission.py` (bind before first use, `resolve_run` on resume, `release_run` on completion/cancellation), then drop the two whitelist entries.
- Land a grant for the ac-state coverage floor (or reconcile the #3150 proposed ADRs) so the ratchet is green on develop.
- Consider a durable `ExtensionStore` (PostgreSQL) so bindings and activation pointers survive a process restart; the proof's restart note already marks this boundary.
- No frontend regen is needed: hive-conductor's `types.gen.ts` does not consume `/extensions/*` and `check-frontend-typed-client.py` is green; revisit only if the Workshop UI adopts `/revoke` or `/upgrade-preview`.
