# ATTEMPT-RETRO — issue #2865 (canvas protocols: LayeredPage, CharacterRig, AssetSheet)

## What I tried
- Implemented the canvas protocol surfaces per the issue body: `layers.py` (+`LoraRef`/`HeadRegion`/`CharacterRig`/`RigBinding`; `AssetInstance.ip_adapter_refs`/`lora_stack`/`rig_binding`; `AssetDefinition.rig`), new `rig.py` (`CharacterRigService` + `AssetRigService` with identity guard), new `page.py` (`LayeredPageService` + `AssetStorePageService`: occlusion/z paint order, isolate-regenerate with append-only history, governed conditioning forward, flat-only export), new runtime-checkable protocols in `protocols.py`, new errors in `types.py`.
- Wired SerDes + SQL for both asset stores, migration `077` (catalog-probe-guarded per 071's convention), asset_tool/routes wire models, rig+page routes (page routes 503 when unwired), `GovernedGatewayImageClient` accepts conditioning (ADR-041 §9 ignore, documented), `__init__` exports.
- Tests: `test_rig.py` (21), `test_layered_page.py` (19), `test_page_routes.py` (11), store round-trip +1, server boundary test +1; inventory note `2865-canvas-layered-page-character-rig.md` (canvas +52, server +1); ADR `ADR-121326-2865` + index row; 5 shipped-surface-truth rows.
- Validation: `ruff check .` / `format --check .` clean; mypy (CI arg set) clean; canvas suite 721 passed incl. real-PG legs (ephemeral pgvector container + `alembic upgrade head`/downgrade/upgrade of 077); server canvas tests 106 passed; suite-inventory, shipped-surface-truth, durable-tables, model-egress, direct-effects, doc-links, route-permissions, reachability, ADR gates all green.

## What worked
- Riding the canonical stores: rig on `AssetDefinition`, pages over `CanvasStore`+`AssetStore` — no parallel authority; the scope-conformance PG legs caught a missing test-DDL column and the migration-reapply test caught non-idempotent `ADD COLUMN` (fixed with catalog probes; up/down/up verified on real PG).
- `git stash push -u`/`pop` for base-vs-candidate comparison proved all 11 PG failures were mine (base was clean at 669).

## What didn't
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exits 1: 5 NEW `protocol-and-adapter-port` identities, 3 NEW `runtime-plugin-entrypoint` identities, 2 prunes (`layers.py::'FX'`, `core/agents/spec/schemas.py::'transforms'` — both no longer flagged). Lane brief prohibits ledger amendments outside an explicit exact-debt-ledger CI-repair round, so this stays red by rule, not by accident.
- Widget manifest contributions (checklist item 4) unimplementable: `ExtensionManifest.ui`/`WidgetRegistry` belong to open dependency #2861; building them here would create a parallel contribution authority. Documented in the ADR reconciliation section.

## What might work next
- Authorized vulture-ledger round: append the 8 identities (listed in `check-vulture-baseline.py` output) to `protocol-and-adapter-port` and `runtime-plugin-entrypoint` findings, prune the 2 stale rows — land that first, then this change per the two-merge rule.
- #2861 lands `ExtensionManifest.ui` + `WidgetRegistry`; then the layer panel/storyboard/composite-viewport/refine-panel widgets consume the `/v2/canvas/.../page` routes shipped here.
- If BookMaker needs anisotropic scale, extend `AssetStorePageService._layer_records` (currently refuses sx≠sy) and the pixel pipeline together.
