# Commerce Package

Reusable commerce protocols for the mAIstro's Workshop platform.

## Protocols

- **Order** — Status lifecycle, variables, artifact refs, price and cost
- **FulfillmentProvider** — Print-on-demand implementation with cost estimate, preflight, and submission; sandbox by default; secrets via secret backend
- **Preflight** — Validates interior and cover artifacts against product format before submission; refuses honestly

## Widgets

- Order table
- Fulfillment status

## Installation

```bash
uv add commerce
```

## Usage

```python
from commerce.protocols import OrderStore, FulfillmentProvider, PreflightService
from commerce.types import OrderRecord, OrderStatus, ProductFormat

# Use protocols via DI container
```

## Development

```bash
uv sync --extra dev
uv run pytest packages/commerce/tests -x -q
uv run ruff check packages/commerce/src
uv run mypy packages/commerce/src
```
