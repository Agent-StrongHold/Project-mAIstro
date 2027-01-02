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

## The shell path (DoD)

A finalized artifact reaches a sandbox fulfillment order from the shell. The
`commerce` console script (or `python -m commerce`) drives the package's
production composition root — session stores, the preflight service, the
provider registry (Lulu sandbox by default), and the widgets. No canvas, no
database, no HTTP unless a provider is configured; a non-book pattern takes
orders without canvas.

```bash
# a non-book pattern defines its own product format and takes orders
commerce format-add POSTER.SQUARE --name "Square poster" --trim-w 12 --trim-h 12 \
    --min-pages 1 --max-pages 2 --binding saddle_stitch --paper "100# gloss" \
    --cover-finish gloss --interior-color full_color --print-quality standard \
    --base-cents 500 --per-page-cents 0

commerce customer-create --email reader@example.com --name "Reader"
commerce order-create --customer reader@example.com \
    --format 0750X0750.FC.STD.PB.060UW444.MXX --title "My Book" --price 19.99

# attach the finalized PDFs, confirm, and run the real preflight gate
commerce order-attach ORDER_ID --interior interior.pdf --cover cover.pdf
commerce order-confirm ORDER_ID
commerce order-preflight ORDER_ID        # refuses honestly on failure

# submit: local artifacts are uploaded, then the sandbox print job is created
# (set LULU_CLIENT_KEY / LULU_CLIENT_SECRET for the sandbox; sandbox by default)
commerce order-submit ORDER_ID --street1 "1 Main St" --city "SF" \
    --postcode "94102" --name "Reader"

commerce order-status ORDER_ID --timeline
commerce providers                        # sandbox=... configured=...
```

Session state persists in a JSON document (`--state`, default
`./commerce-state.json`); every read is scoped to the session workspace.
Local artifacts must sit under `--artifact-root` (default: the working
directory) — the same containment posture the preflight service enforces.
Credentials resolve explicit args > SecretBackend (injected by hosts) > env
vars; they are never read from config literals.

## Development

```bash
uv sync --extra dev
uv run pytest packages/commerce/tests -x -q
uv run ruff check packages/commerce/src
uv run mypy packages/commerce/src
```
