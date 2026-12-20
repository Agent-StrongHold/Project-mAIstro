# maistro-catalog

Product catalog protocols for reusable patterns — `ProductTemplate` and `ProductFormat`.

## Overview

This package provides the core protocols and data models for defining product templates and formats that can be used across different patterns (BookMaker, coloring books, custom print products, etc.). It extracts the reusable catalog logic from the BookMaker POC into a standalone package that any pattern can consume.

## Key Concepts

### ProductTemplate

A `ProductTemplate` defines a parameterized product pattern with:

- **Typed variables** — Required and optional variables with validation rules (type, pattern, min/max, etc.)
- **Wizard steps** — Multi-step configuration UI with field grouping
- **Compatible products** — Links to `ProductFormat` IDs that this template can produce
- **Versioning & lineage** — Semantic version, parent template reference for inheritance

### ProductFormat

A `ProductFormat` defines a physical or digital product specification with:

- **Physical specs** — Trim size, bleed, binding, paper, color mode
- **Page bounds** — Min/max pages, page count
- **Pricing inputs** — Base price, per-page price, retail price
- **Active flag** — Whether the format is available for new orders

### Widgets

The package contributes UI widgets via manifest:

- **Product form** — Renders a product configuration form
- **Wizard-step renderer** — Renders individual wizard steps
- **Catalog picker** — Product/template selection UI

## Usage

```python
from maistro_catalog import load_template_from_yaml
from maistro_catalog.types import ProductFormat  # concrete Pydantic model

# The package root re-exports the runtime_checkable protocols (ProductTemplate,
# ProductFormat, ...) — use those for isinstance conformance checks only. To
# construct or load catalog data, use the concrete models in
# maistro_catalog.types; Protocols cannot be instantiated.

# Load a template from YAML (e.g., BookMaker's dragons-new-friend)
template = load_template_from_yaml("templates/dragons_new_friend.yaml")

# Define a product format (trim is given as separate width/height fields;
# `trim_size_in` is a computed read-only property on the model)
format = ProductFormat(
    id="picture-book-7.5",
    name="Picture Book (Small Square)",
    trim_width_in=7.5,
    trim_height_in=7.5,
    bleed_in=0.125,
    binding="Perfect",
    paper="80# Coated White",
    color_mode="Full Color",
    page_count=32,
    min_pages=32,
    max_pages=800,
    base_price_usd=2.07,
    per_page_price_usd=0.2065,
    retail_price_usd=24.99,
    is_active=True,
)

# Validate user input against template (child_photo is required by this template,
# so omitting it yields is_valid=False with an error keyed by field id)
result = template.validate_input(
    {"child_name": "Emma", "child_age": 5, "child_photo": "base64_photo_data"}
)
assert result.is_valid
```

## DoD

- BookMaker's `dragons-new-friend` template loads from YAML into the package and renders in the shell
- A non-book pattern (e.g., coloring book, custom calendar) uses the same package unchanged
