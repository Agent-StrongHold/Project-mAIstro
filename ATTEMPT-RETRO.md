## What I tried
- Created new `commerce` package (dropping `maistro-` prefix per epic #2860)
- Implemented protocols: `OrderStore`, `CustomerStore`, `ProductFormatStore`, `ArtifactStore`, `PreflightService`, `FulfillmentProvider`, `FulfillmentProviderRegistry`, `CommerceService`, `OrderTableWidget`, `FulfillmentStatusWidget`, `CommerceWidgetRegistry`
- Implemented types: `OrderRecord`, `OrderStatus`, `ProductFormat`, `ShippingAddress`, `Money`, `CostBreakdown`, `PreflightResult`, `PreflightIssue`, `CustomerRecord`, `ArtifactRef`, and domain errors
- Implemented Lulu print-on-demand provider: `LuluClient` (async HTTP), `LuluFulfillmentProvider` (sandbox by default, secrets via env), preflight validation (`preflight_interior`, `preflight_cover`)
- Implemented services: `CommerceServiceImpl` (orchestrates order lifecycle), `PreflightServiceImpl`, `FulfillmentProviderRegistryImpl`
- Implemented widgets: `OrderTableWidgetImpl` (table with filters/actions), `FulfillmentStatusWidgetImpl` (timeline + tracking), `CommerceWidgetRegistryImpl`
- Added 89 tests covering types, Lulu provider, services, and widgets
- Fixed all linting (ruff) and type checking (mypy) issues (except 2 pre-existing maistro.types.errors issues)

## What worked
- Package structure follows maistro-engine patterns (protocols, types, services, widgets)
- All 89 tests pass
- Ruff linting passes
- Mypy passes (except 2 pre-existing issues with maistro.types.errors missing stubs)
- Package imports correctly and key functionality works
- Lulu provider integrates with existing BookMaker POC models/constants

## What didn't
- Two mypy errors remain due to `maistro.types.errors` missing py.typed marker (pre-existing, not caused by this work)
- The `FulfillmentProvider.is_configured` property was missing from protocol initially, fixed by adding it

## What might work next
- Add the commerce package to the workspace members in root pyproject.toml
- Integrate with hive-conductor UI for widget registration
- Add more fulfillment provider implementations (custom, other POD services)
- Add payment processing integration (out of scope for #2864 per issue)