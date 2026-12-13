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
    placeholder: str | None = None


@dataclass(frozen=True)
class VariableSpec:
    """Specification for a template variable (required or optional)."""

    id: str
    label: str
    type: str  # "text", "number", "photo", "select", "boolean", etc.
    required: bool = True
    validation: ValidationRule | None = None
    placeholder: str | None = None
    default: Any = None
    help_text: str | None = None


@dataclass(frozen=True)
class WizardStep:
    """A single step in the template configuration wizard."""

    id: str
    title: str
    description: str
    fields: list[str]  # Variable IDs included in this step
    condition: str | None = None  # Optional expression to show/hide step


@runtime_checkable
class ProductTemplate(Protocol):
    """Protocol for a product template — a parameterized product pattern.

    A template defines the variables, wizard flow, and compatible output
    formats for a class of products (e.g., "personalized picture book",
    "coloring book", "custom calendar"). Templates are versioned and can
    inherit from a parent template.
    """

    # Identity
    slug: str
    display_title: str
    title_pattern: str  # Template string, e.g., "{child_name} and the Dragon"

    # Audience & content
    age_range: tuple[int, int] | list[int]
    page_count: int
    illustration_style: str
    compatible_products: list[str]  # ProductFormat IDs

    # Variables & wizard
    required_variables: list[VariableSpec]
    optional_variables: list[VariableSpec]
    wizard_steps: list[WizardStep]

    # Content generation
    story_prompt: str
    scene_structure: list[dict[str, Any]]
    max_characters: int

    # Metadata
    description: str
    themes: list[str]
    etsy_tags: list[str]
    preview_image_url: str
    sample_product_url: str

    # Versioning & lineage
    version: int
    parent_template_id: UUID | str | None
    is_active: bool

    # Creator attribution
    creator_id: UUID | str | None

    def validate_input(self, data: dict[str, Any]) -> ValidationResult:
        """Validate user input against this template's variable specs."""
        ...

    def get_variable_spec(self, var_id: str) -> VariableSpec | None:
        """Get the variable spec by ID (searches required + optional)."""
        ...

    def render_wizard_step(self, step_id: str, data: dict[str, Any]) -> WizardStepRender:
        """Render a wizard step with current data."""
        ...


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating input against a template."""

    is_valid: bool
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

    spec: VariableSpec
    value: Any = None
    error: str | None = None
    warning: str | None = None


@runtime_checkable
class ProductFormat(Protocol):
    """Protocol for a product format — physical or digital specification.

    A format defines the concrete production specification for a product:
    dimensions, materials, binding, pricing, and page constraints.
    """

    # Identity
    id: str
    name: str
    description: str

    # Physical specification
    trim_size_in: tuple[float, float]  # (width, height) in inches
    bleed_in: float
    safety_margin_in: float
    gutter_margin_in: float
    binding: str  # "Perfect", "Coil", "Saddle", "Hardcover", etc.
    paper: str  # e.g., "80# Coated White", "60# Uncoated White"
    color_mode: str  # "Full Color", "Black & White", "Grayscale"
    print_quality: str  # "Standard", "Premium", etc.
    cover_finish: str  # "Matte", "Gloss", "Soft Touch", etc.

    # Page constraints
    page_count: int
    min_pages: int
    max_pages: int

    # Pricing
    base_price_usd: float
    per_page_price_usd: float
    retail_price_usd: float
    pod_package_id: str  # Print-on-demand vendor package ID

    # Optional extensions
    weight_oz: float = 0.0
    art_styles: tuple[str, ...] = ()
    interest_themes: tuple[str, ...] = ()
    interest_pages_per_theme: int = 0

    # Status
    is_active: bool = True

    def print_cost(self, quantity: int = 1) -> float:
        """Calculate print cost for a quantity."""
        ...

    def margin(self, retail: float | None = None, quantity: int = 1) -> float:
        """Calculate margin (retail - print cost)."""
        ...

    def spine_width_in(self) -> float:
        """Calculate spine width in inches based on page count."""
        ...

    def trim_width_pt(self) -> float:
        """Trim width in points (1/72 inch)."""
        ...

    def trim_height_pt(self) -> float:
        """Trim height in points."""
        ...

    def bleed_width_pt(self) -> float:
        """Bleed width in points."""
        ...

    def bleed_height_pt(self) -> float:
        """Bleed height in points."""
        ...

    def cover_width_pt(self) -> float:
        """Full cover width in points (front + spine + back + bleed)."""
        ...

    def cover_height_pt(self) -> float:
        """Cover height in points."""
        ...


@runtime_checkable
class WidgetManifest(Protocol):
    """Protocol for a widget manifest entry.

    Widgets are contributed by the catalog package and consumed by
    pattern shells (BookMaker, etc.) via the extension/widget registry.
    """

    widget_id: str
    widget_type: str  # "product_form", "wizard_step", "catalog_picker"
    label: str
    description: str
    capabilities: list[str]  # Canonical capability refs, e.g., "catalog.product.select"
    config_schema: dict[str, Any]  # JSON Schema for widget configuration


# Type aliases for convenience
VariableSpecDict = dict[str, Any]
WizardStepDict = dict[str, Any]
ValidationRuleDict = dict[str, Any]
