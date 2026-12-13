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
- `_artifact_store` and `_preflight_root` removals fix 2 vulture unused-code findings
- Vulture baseline updated with `commerce-unused-function` rule

## What didn't
- Two mypy errors remain due to `maistro.types.errors` missing py.typed marker (pre-existing, not caused by this work)
- The `FulfillmentProvider.is_configured` property was missing from protocol initially, fixed by adding it
- 2 vulture findings remain in `commerce/types.py` (`validate_order_status_transition`, `validate_shipping_address`) — these are API helpers used in tests but flagged by vulture scanning only `src`
- Vulture baseline comparison shows 68 new/changed identities against the trusted base (commerce package additions)
- Vulture gate requires baseline update before merge (two-merger process: land grant first, then change)

## What might work next
- Land vulture baseline grant (update quality/vulture-baseline.json to trust new commerce findings)
- Add commerce package to workspace members in root pyproject.toml (per `packages/*` already covers it)
- Integrate with hive-conductor UI for widget registration
- Add more fulfillment provider implementations (custom, other POD services)
- Add payment processing integration (out of scope per issue #2864)