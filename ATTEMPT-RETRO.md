## What I tried
- Froze scope to issue #2864 at `8bc3a2b8825af92ee994512f08b112280a647892`; verified clean tree and merge base `330ca84812cf0ec04d6b28044772de45d4030ffd`.
- Read the issue acceptance criteria from `dispatch-context.json`, supplied `check-0.log` through `check-4.log`, the commerce inventory note, ADR-032, and the production widget/type code and tests.
- Re-ran `uv run pytest packages/commerce/tests -x -q` and the CI-exact vulture and execution-lifecycle gates.
- Did not change product or policy code: lifecycle gate requires authorization landed on trusted base, and changing its vocabulary/ledger would evade accepted ADR-032 rather than fix the blocker.

## What worked
- `uv run pytest packages/commerce/tests -x -q`: 128 passed; warning only. Driver logs independently report the same 128 tests and inventory match.
- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 0 unclassified, `commerce-unused-function: 0`.
- Shell integration tests are meaningful local stub-boundary evidence per `docs/testing/inventory-notes/auto-2864-commerce-package-order-fulfillmentprovider.md`; they do not prove live sandbox acceptance.

## What didn't
- `uv run python scripts/check-execution-lifecycles.py` exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Widget methods return action metadata (`packages/commerce/src/commerce/widgets/order_table.py`) but define no action invocation/authorization boundary; the widget tests assert metadata only (`packages/commerce/tests/test_widgets.py`). Server-side governed actions remain unproven.
- A finalized BookMaker artifact accepted by the live Lulu sandbox was not available or executed; inventory note explicitly limits evidence to stubbed HTTP.

## What might work next
- Ask the authorized policy owner to land the `OrderStatus` lifecycle authorization on trusted develop, then rerun the lifecycle gate unchanged.
- Implement widget action invocation only through the existing canonical server binding/authorization path, with explicit allowed/denied server-side tests and the required inventory delta.
- Run the documented real shell DOD with approved sandbox credentials and finalized BookMaker PDFs; do not treat the local HTTP stub as live sandbox evidence.
