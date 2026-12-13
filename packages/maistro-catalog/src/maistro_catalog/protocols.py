"""Catalog protocols — ProductTemplate and ProductFormat structural interfaces.

These protocols define the canonical shapes for product templates and formats.
Implementations (Pydantic models, SQLModels, etc.) must conform to these
protocols so that pattern shells can consume them without coupling to a
specific persistence layer.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable
from uuid import UUID

if TYPE_CHECKING:
    pass


@dataclass(frozen=True)
class ValidationRule:
    """Validation rule for a variable field."""

    type: str  # "text", "number", "photo", "select", "boolean", etc.
    required: bool = True
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    options: list[str] | None = None
    placeholder: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests


@dataclass(frozen=True)
class VariableSpec:
    """Specification for a template variable (required or optional)."""

    id: str
    label: str
    type: str  # "text", "number", "photo", "select", "boolean", etc.
    required: bool = True
    validation: ValidationRule | None = None
    placeholder: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests
    default: Any = None
    help_text: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests


@dataclass(frozen=True)
class WizardStep:
    """A single step in the template configuration wizard."""

    id: str
    title: str  # noqa: vulture - declarative payload, populated by the loader and read by tests
    description: str  # noqa: vulture - declarative payload, populated by the loader and read by tests
    fields: list[str]  # Variable IDs included in this step
    condition: str | None = None  # Optional expression to show/hide step  # noqa: vulture - declarative payload, populated by the loader and read by tests


@runtime_checkable
class ProductTemplate(Protocol):
    """Protocol for a product template — a parameterized product pattern.

    A template defines the variables, wizard flow, and compatible output
    formats for a class of products (e.g., "personalized picture book",
    "coloring book", "custom calendar"). Templates are versioned and can
    inherit from a parent template.
    """

    # Identity
    slug: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    display_title: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    title_pattern: str  # Template string, e.g., "{child_name} and the Dragon"  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Audience & content
    age_range: tuple[int, int] | list[int]
    page_count: int
    illustration_style: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    compatible_products: list[str]  # ProductFormat IDs  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Variables & wizard
    required_variables: list[VariableSpec]
    optional_variables: list[VariableSpec]
    wizard_steps: list[WizardStep]

    # Content generation
    story_prompt: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    scene_structure: list[dict[str, Any]]  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    max_characters: int  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Metadata
    description: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    themes: list[str]  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    etsy_tags: list[str]  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    preview_image_url: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    sample_product_url: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Versioning & lineage
    version: int  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    parent_template_id: UUID | str | None  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    is_active: bool  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Creator attribution
    creator_id: UUID | str | None  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    def validate_input(self, data: dict[str, Any]) -> ValidationResult:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Validate user input against this template's variable specs."""
        ...

    def get_variable_spec(self, var_id: str) -> VariableSpec | None:
        """Get the variable spec by ID (searches required + optional)."""
        ...

    def render_wizard_step(self, step_id: str, data: dict[str, Any]) -> WizardStepRender:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Render a wizard step with current data."""
        ...


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating input against a template."""

    is_valid: bool  # noqa: vulture - declarative payload, populated by the loader and read by tests
    errors: dict[str, list[str]]  # field_id -> list of error messages
    warnings: dict[str, list[str]] = field(default_factory=dict)
    validated_data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class WizardStepRender:
    """Rendered wizard step with field states."""

    step: WizardStep
    fields: list[FieldRender]
    is_complete: bool
    can_advance: bool


@dataclass(frozen=True)
class FieldRender:
    """A single field in a rendered wizard step."""

    spec: VariableSpec  # noqa: vulture - declarative payload, populated by the loader and read by tests
    value: Any = None
    error: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests
    warning: str | None = None


@runtime_checkable
class ProductFormat(Protocol):
    """Protocol for a product format — physical or digital specification.

    A format defines the concrete production specification for a product:
    dimensions, materials, binding, pricing, and page constraints.
    """

    # Identity
    id: str
    name: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    description: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Physical specification
    trim_size_in: tuple[float, float]  # (width, height) in inches  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    bleed_in: float
    safety_margin_in: float  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    gutter_margin_in: float  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    binding: str  # "Perfect", "Coil", "Saddle", "Hardcover", etc.  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    paper: str  # e.g., "80# Coated White", "60# Uncoated White"  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    color_mode: str  # "Full Color", "Black & White", "Grayscale"  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    print_quality: str  # "Standard", "Premium", etc.  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    cover_finish: str  # "Matte", "Gloss", "Soft Touch", etc.  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Page constraints
    page_count: int
    min_pages: int
    max_pages: int

    # Pricing
    base_price_usd: float
    per_page_price_usd: float
    retail_price_usd: float
    pod_package_id: str  # Print-on-demand vendor package ID  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Optional extensions
    weight_oz: float = 0.0  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    art_styles: tuple[str, ...] = ()  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    interest_themes: tuple[str, ...] = ()  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    interest_pages_per_theme: int = 0  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    # Status
    is_active: bool = True  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests

    def print_cost(self, quantity: int = 1) -> float:
        """Calculate print cost for a quantity."""
        ...

    def margin(self, retail: float | None = None, quantity: int = 1) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Calculate margin (retail - print cost)."""
        ...

    def spine_width_in(self) -> float:
        """Calculate spine width in inches based on page count."""
        ...

    def trim_width_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Trim width in points (1/72 inch)."""
        ...

    def trim_height_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Trim height in points."""
        ...

    def bleed_width_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Bleed width in points."""
        ...

    def bleed_height_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Bleed height in points."""
        ...

    def cover_width_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Full cover width in points (front + spine + back + bleed)."""
        ...

    def cover_height_pt(self) -> float:  # noqa: vulture - protocol contract, implemented in types.py and exercised by tests
        """Cover height in points."""
        ...


@runtime_checkable
class WidgetManifest(Protocol):
    """Protocol for a widget manifest entry.

    Widgets are contributed by the catalog package and consumed by
    pattern shells (BookMaker, etc.) via the extension/widget registry.
    """

    widget_id: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    widget_type: str  # "product_form", "wizard_step", "catalog_picker"  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    label: str
    description: str  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    capabilities: list[str]  # Canonical capability refs, e.g., "catalog.product.select"  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
    config_schema: dict[str, Any]  # JSON Schema for widget configuration  # noqa: vulture - protocol contract, satisfied by concrete models and read by tests
