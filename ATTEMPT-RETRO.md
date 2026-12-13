# Attempt retros (combined merge resolution)

## Lane L2864 — commerce package (branch HEAD side)

## What I tried
- Created new `commerce` package (dropping `maistro-` prefix per epic #2860)
- Implemented protocols: `OrderStore`, `CustomerStore`, `ProductFormatStore`, `ArtifactStore`, `PreflightService`, `FulfillmentProvider`, `FulfillmentProviderRegistry`, `CommerceService`, `OrderTableWidget`, `FulfillmentStatusWidget`, `CommerceWidgetRegistry`
- Implemented types: `OrderRecord`, `OrderStatus`, `ProductFormat`, `ShippingAddress`, `Money`, `CostBreakdown`, `PreflightResult`, `PreflightIssue`, `CustomerRecord`, `ArtifactRef`, and domain errors
- Implemented Lulu print-on-demand provider: `LuluClient` (async HTTP), `LuluFulfillmentProvider` (sandbox by default, secrets via env), preflight validation (`preflight_interior`, `preflight_cover`)
- Implemented services: `CommerceServiceImpl` (orchestrates order lifecycle), `PreflightServiceImpl`, `FulfillmentProviderRegistryImpl`
- Implemented widgets: `OrderTableWidgetImpl` (table with filters/actions), `FulfillmentStatusWidgetImpl` (timeline + tracking), `CommerceWidgetRegistryImpl`
- Added 89 tests covering types, Lulu provider, services, and widgets
- Removed unused `_artifact_store` attribute from `CommerceServiceImpl` and `ArtifactStore` import
- Removed unused `_preflight_root` parameter from `PreflightServiceImpl.__init__`
- Updated `commerce-unused-function` rule in vulture baseline for validation helper functions

## What worked
- Package structure follows maistro-engine patterns (protocols, types, services, widgets)
- All 89 tests pass
- Ruff linting passes (source code)
- Vulture findings reduced from 4 to 2 unclassified (in `commerce` package only)

## What didn't
- Two mypy errors due to `maistro.types.errors` missing py.typed marker (pre-existing)
- 2 vulture findings remained in `commerce/types.py` validation helpers (banked in baseline)

## What might work next
- Land vulture baseline grant, then the change (two-merge process)
- Integrate with hive-conductor UI for widget registration
- More fulfillment providers / payment processing (out of scope per issue)

## Develop-side retro (incoming 78980f73d2, pack-lanes #2826)

## What I tried
- Reproduced execution after sandbox spawn refusal in `packages/maistro-core/tests/factory/test_pack_lanes.py`. The regression calls `execute()` after catching the admission exception.
- In `packages/maistro-core/src/maistro/factory/pack_lanes.py`, cancel the created Run on spawn refusal and refuse dispatch without an active sandbox. CREATED → CANCELLED is a direct canonical transition; the child never ran.
- Updated the branch's existing `docs/testing/inventory-notes/auto-2826-2826-pack-driven-lanes-a-child-run-d821.md`.

## What worked
- `uv run pytest packages/maistro-core/tests/factory -x -q`: 101 passed; the regression now asserts the stored reason, sole transition, and zero runner requests.
- `uv run ruff check .` and `uv run ruff format --check .` passed. Scoped suite inventory matched 20912.
- CI-argument vulture scan: 1196 reviewed identities → 1196 findings, zero unclassified. No ledger edit justified.

## What didn't
- Before repair: `Failed: DID NOT RAISE PackLaneError`; the runner reported `termination_reason='pack execution completed'` despite spawn refusal.
- No production runner binds successful tool/model execution to a sandbox yet.

## What might work next
- Wire the governed child Attempt runner at the builders execution root to the selected sandbox backend, reusing the existing execution authority and ADR-093 mode floors.
