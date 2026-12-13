# ATTEMPT-RETRO — issue #2865 (CI repair round)

## What I tried
- Finished the paused develop merge (`78980f73d2`) resolving `ATTEMPT-RETRO.md`, merged `origin/develop` (`a60f19490e`), and preserved the salvaged inline-rig face-protection edits in `page.py`/`rig.py` (backed up to `../incoming-2865.patch`).
- Bumped migration chain-head pins `076` -> `077` in `tests/migrations/{test_capability_invocation_effect_index_migration,test_goal_installed_base_upgrade,test_legacy_principal_ownership_live}.py`.
- Refactored `_deser_instance` (`asset_tool.py`), `_coerce_instance`, and `upsert_instance` (`asset_store.py`) to cyclomatic complexity <= B (10) via small serialization/deserialization helpers.
- Added `pytestmark = [pytest.mark.contract("behavioral"|"boundary")]` in `test_rig.py`, `test_layered_page.py`, `test_page_routes.py` for ADR-121326-2865.
- Eliminated all 10 new vulture findings via production wiring (no grant needed): typed `AssetStorePageService` on `CharacterRigService`, invoked `resolve_pose` before egress in `regenerate_layer` (registered + inline), routed registered `refine_layer` through `self._rigs.assert_face_protection` while preserving inline `assert_face_protection_for_rig`, added `POST /v2/canvas/canvases/{canvas_id}/layers/{instance_id}/refine`, renamed route handlers `layered_page`/`composite_page`/`export_page` to `page`/`composite`/`export_snapshot`, updated `quality/shipped-surface-truth.json`, and pruned the 2 fixed rows (`layers.py::'FX'`, `schemas.py::'transforms'`) from `quality/vulture-baseline.json`.
- Added 7 targeted tests (inline face-protection, rig-binding pre-egress pose validation, refine route + error paths, PG param/rig-binding helpers) and updated `docs/testing/inventory-notes/2865-canvas-layered-page-character-rig.md` (+52 -> +59).

## What worked
- Real PostgreSQL 18 (`pgvector/pgvector:pg18`): `test_goal_installed_base_upgrade` 8/8, `test_legacy_principal_ownership_live` 3/3, `test_migration_chain` 18/18, `test_capability_invocation_effect_index_migration` 2/2, `test_single_migration_head` 3/3; `alembic upgrade head` / `downgrade 076` / `upgrade head` -> `077 (head)`; `packages/maistro-canvas/tests` 740 passed / 3 skipped (`MAISTRO_REQUIRE_PG_LEGS=1`).
- Diff coverage (`scripts/check-diff-coverage.py coverage.xml --base origin/develop`): OK on all 12 measured files (>=90% lines / >=80% branch arcs).
- All CI quality/ratchet gates exit 0: `check-ratchet-provenance`, `check-shipped-surface-truth --require-clean`, `check-vulture-baseline` (1196 -> 1194, 0 new), `check-radon-baseline` (124 == 124, 0 C+ blocks in changed files), `check-contract-markers`, `check-reachability`, `check-route-permissions`, `check-durable-table-inventory`, `check-model-egress`, `check-doc-links`, `check-backlog-consistency`, `check-suite-inventory` (`maistro-canvas` 743, `maistro-server` 909, `tests/` 7379), `ruff check`, `ruff format --check`, `mypy` (1040 files).

## What didn't
- `uv run interrogate` is not installed in the locked dev venv (`No such file or directory`); CI installs it separately.
- Initial real-PG run failed 3 asyncpg tests because `MAISTRO_TEST_PG_DSN` had `postgresql+asyncpg://` instead of `postgresql://`; fixed DSN scheme and all 8/8 passed.
- Issue checklist item 4 (widget manifest contributions) and the BookMaker shell-rendering DoD remain deferred to open dependency #2861 (`ExtensionManifest.ui` / `WidgetRegistry`) and #2866 per ADR-121326-2865.

## What might work next
- Re-run hosted merge-queue CI (`exact-debt-ledger`, `test`, `postgres (pg17)/(pg18)`, `integration-scope`, `Quality / Radon`, `Quality / Xenon`, `Quality / Contract markers`, `Coverage gate`) against this commit.
- After #2861 lands `ExtensionManifest.ui` + `WidgetRegistry`, contribute the layer panel, storyboard, composite viewport, and refine panel widgets backed by `/v2/canvas/.../page` and `/layers/{id}/refine`.
