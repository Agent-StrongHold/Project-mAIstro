"""Concrete Pydantic models for ProductTemplate and ProductFormat.

These models implement the protocols defined in `protocols.py` and provide
validation, serialization, and YAML loading capabilities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ValidationRule(BaseModel):
    """Validation rule for a variable field."""

    model_config = ConfigDict(frozen=True, extra="forbid")  # noqa: vulture - pydantic model configuration, consumed by the framework

    type: str  # "text", "number", "photo", "select", "boolean", etc.
    required: bool = True
    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    min_value: float | None = None
    max_value: float | None = None
    options: list[str] | None = None
    placeholder: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests


class VariableSpec(BaseModel):
    """Specification for a template variable (required or optional)."""

    model_config = ConfigDict(frozen=True, extra="forbid")  # noqa: vulture - pydantic model configuration, consumed by the framework

    id: str
    label: str
    type: str  # "text", "number", "photo", "select", "boolean", etc.
    required: bool = True
    validation: ValidationRule | None = None
    placeholder: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests
    default: Any = None
    help_text: str | None = None  # noqa: vulture - declarative payload, populated by the loader and read by tests

    @field_validator("validation", mode="before")  # noqa: vulture - public catalog API exercised by tests
    def _coerce_validation(v: Any) -> ValidationRule | None:
        if v is None:
            return None
        if isinstance(v, ValidationRule):
            return v
        if isinstance(v, dict):
            return ValidationRule(**v)
        raise TypeError(
            f"validation must be a dict, ValidationRule, or None, got {type(v).__name__}"
        )


class WizardStep(BaseModel):
    """A single step in the template configuration wizard."""

    model_config = ConfigDict(frozen=True, extra="forbid")  # noqa: vulture - pydantic model configuration, consumed by the framework

    id: str
    title: str  # noqa: vulture - declarative payload, populated by the loader and read by tests
    description: str  # noqa: vulture - declarative payload, populated by the loader and read by tests
    fields: list[str] = Field(default_factory=list)  # Variable IDs included in this step
    condition: str | None = None  # Optional expression to show/hide step  # noqa: vulture - declarative payload, populated by the loader and read by tests


class ProductTemplate(BaseModel):
    """A product template — a parameterized product pattern.

    Defines variables, wizard flow, compatible formats, and content generation
    prompts for a class of products (e.g., "personalized picture book").
    """

    model_config = ConfigDict(  # noqa: vulture - pydantic model configuration, consumed by the framework
        frozen=True,
        extra="forbid",
        validate_by_name=True,
        validate_by_alias=True,
    )

    # Identity
    slug: str = Field(..., description="Unique slug identifier")  # noqa: vulture - public catalog API exercised by tests
    display_title: str = Field(..., description="Human-readable title")  # noqa: vulture - public catalog API exercised by tests
    title_pattern: str = Field(..., description="Template string for product title")  # noqa: vulture - public catalog API exercised by tests

    # Audience & content
    age_range: list[int] = Field(default_factory=list, min_length=0, max_length=2)
    page_count: int = Field(default=32, ge=1)
    illustration_style: str = Field(default="full_color")  # noqa: vulture - public catalog API exercised by tests
    compatible_products: list[str] = Field(default_factory=list)  # noqa: vulture - public catalog API exercised by tests

    # Variables & wizard
    required_variables: list[VariableSpec] = Field(default_factory=list)
    optional_variables: list[VariableSpec] = Field(default_factory=list)
    wizard_steps: list[WizardStep] = Field(default_factory=list)

    # Content generation
    story_prompt: str = Field(default="")  # noqa: vulture - public catalog API exercised by tests
    scene_structure: list[dict[str, Any]] = Field(default_factory=list)  # noqa: vulture - public catalog API exercised by tests
    max_characters: int = Field(default=1, ge=1)  # noqa: vulture - public catalog API exercised by tests

    # Metadata
    description: str = Field(default="")  # noqa: vulture - declarative payload, populated by the loader and read by tests
    themes: list[str] = Field(default_factory=list)  # noqa: vulture - public catalog API exercised by tests
    etsy_tags: list[str] = Field(default_factory=list)  # noqa: vulture - public catalog API exercised by tests
    preview_image_url: str = Field(default="")  # noqa: vulture - public catalog API exercised by tests
    sample_product_url: str = Field(default="")  # noqa: vulture - public catalog API exercised by tests

    # Versioning & lineage
    version: int = Field(default=1, ge=1)  # noqa: vulture - public catalog API exercised by tests
    parent_template_id: UUID | str | None = Field(default=None)  # noqa: vulture - public catalog API exercised by tests
    is_active: bool = Field(default=True)  # noqa: vulture - public catalog API exercised by tests

    # Creator attribution
    creator_id: UUID | str | None = Field(default=None)  # noqa: vulture - public catalog API exercised by tests

    @field_validator("parent_template_id", mode="before")  # noqa: vulture - public catalog API exercised by tests
    def _coerce_parent_id(v: Any) -> UUID | None:
        if v is None or v == "":
            return None
        if isinstance(v, UUID):
            return v
        return UUID(str(v))

    @field_validator("creator_id", mode="before")  # noqa: vulture - public catalog API exercised by tests
    def _coerce_creator_id(v: Any) -> UUID | None:
        if v is None or v == "":
            return None
        if isinstance(v, UUID):
            return v
        return UUID(str(v))

    @model_validator(mode="after")  # noqa: vulture - public catalog API exercised by tests
    def _validate_age_range(self) -> ProductTemplate:
        if self.age_range and len(self.age_range) == 2 and self.age_range[0] > self.age_range[1]:
            raise ValueError("age_range[0] must be <= age_range[1]")
        return self

    @model_validator(mode="after")  # noqa: vulture - pydantic model validator, exercised by tests
    def _validate_wizard_step_fields(self) -> ProductTemplate:
        """Fail closed when a wizard step references a variable that does not exist.

        ``render_wizard_step`` resolves step field IDs to variable specs and
        drops the ones that match nothing; without this check a typo'd field ID
        would silently vanish from the render and a step naming only ghost
        fields would report ``is_complete=True`` while never collecting the
        field it claims to present.
        """
        known = {var.id for var in self.all_variables()}
        for step in self.wizard_steps:
            unknown = [field_id for field_id in step.fields if field_id not in known]
            if unknown:
                raise ValueError(
                    f"wizard step {step.id!r} references unknown variable(s): " + ", ".join(unknown)
                )
        return self

    def get_variable_spec(self, var_id: str) -> VariableSpec | None:
        """Get the variable spec by ID (searches required + optional)."""
        for var in self.required_variables:
            if var.id == var_id:
                return var
        for var in self.optional_variables:
            if var.id == var_id:
                return var
        return None

    def all_variables(self) -> list[VariableSpec]:  # noqa: vulture - public catalog API exercised by tests
        """Get all variables (required + optional)."""
        return self.required_variables + self.optional_variables

    def validate_input(self, data: dict[str, Any]) -> ValidationResult:  # noqa: vulture - public catalog API exercised by tests
        """Validate user input against this template's variable specs."""
        errors: dict[str, list[str]] = {}
        warnings: dict[str, list[str]] = {}
        validated_data: dict[str, Any] = {}

        # Check required variables
        for var in self.required_variables:
            self._process_variable(
                var, data.get(var.id), errors, warnings, validated_data, required=True
            )

        # Check optional variables (only validate if provided)
        for var in self.optional_variables:
            self._process_variable(
                var, data.get(var.id), errors, warnings, validated_data, required=False
            )

        return ValidationResult(
            is_valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            validated_data=validated_data,
        )

    def _process_variable(
        self,
        var: VariableSpec,
        value: Any,
        errors: dict[str, list[str]],
        warnings: dict[str, list[str]],
        validated_data: dict[str, Any],
        required: bool,
    ) -> None:
        """Process a single variable (required or optional)."""
        if value is None or value == "":
            if required:
                errors.setdefault(var.id, []).append(f"{var.label} is required")
            elif var.default is not None:
                validated_data[var.id] = var.default
            return

        if var.validation:
            errs, warns = self._validate_value(var, value)
            if errs:
                errors.setdefault(var.id, []).extend(errs)
            if warns:
                warnings.setdefault(var.id, []).extend(warns)

        validated_data[var.id] = value

    def _validate_value(self, var: VariableSpec, value: Any) -> tuple[list[str], list[str]]:
        """Validate a single value against variable's validation rules."""
        errors: list[str] = []
        warnings: list[str] = []

        if var.validation is None:
            return errors, warnings

        vr = var.validation

        # Dispatch to type-specific validators
        if vr.type in ("text", "photo"):
            self._validate_text_like(vr, value, errors)
        elif vr.type == "number":
            self._validate_number(vr, value, errors)
        elif vr.type == "select":
            self._validate_select(vr, value, errors)
        elif vr.type == "boolean":
            self._validate_boolean(vr, value, errors)

        return errors, warnings

    def _validate_text_like(self, vr: ValidationRule, value: Any, errors: list[str]) -> None:
        """Validate text or photo field."""
        if isinstance(value, str):
            if vr.min_length is not None and len(value) < vr.min_length:
                errors.append(f"Must be at least {vr.min_length} characters")
            if vr.max_length is not None and len(value) > vr.max_length:
                errors.append(f"Must be at most {vr.max_length} characters")
            if vr.pattern:
                import re

                if not re.match(vr.pattern, value):
                    errors.append("Does not match required pattern")
        elif vr.required:
            errors.append("Must be a string")

    def _validate_number(self, vr: ValidationRule, value: Any, errors: list[str]) -> None:
        """Validate number field."""
        try:
            num_val = float(value)
            if vr.min_value is not None and num_val < vr.min_value:
                errors.append(f"Must be at least {vr.min_value}")
            if vr.max_value is not None and num_val > vr.max_value:
                errors.append(f"Must be at most {vr.max_value}")
        except (ValueError, TypeError):
            errors.append("Must be a number")

    def _validate_select(self, vr: ValidationRule, value: Any, errors: list[str]) -> None:
        """Validate select field."""
        if vr.options and value not in vr.options:
            errors.append(f"Must be one of: {', '.join(vr.options)}")

    def _validate_boolean(self, vr: ValidationRule, value: Any, errors: list[str]) -> None:
        """Validate boolean field."""
        if not isinstance(value, bool):
            errors.append("Must be true or false")

    def render_wizard_step(self, step_id: str, data: dict[str, Any]) -> WizardStepRender:  # noqa: vulture - public catalog API exercised by tests
        """Render a wizard step with current data, validating each field."""
        step = next((s for s in self.wizard_steps if s.id == step_id), None)
        if step is None:
            raise ValueError(f"Wizard step not found: {step_id}")

        fields_render: list[FieldRender] = [
            self._render_field(var, data.get(var.id, var.default))
            for var in self._step_variables(step)
        ]

        # Step is complete when every required field has a value and no
        # field-level validation errors (required or optional) remain.
        is_complete = not any(fr.error for fr in fields_render) and (
            self._required_fields_filled(step, data)
        )
        can_advance = is_complete

        return WizardStepRender(
            step=step,
            fields=fields_render,
            is_complete=is_complete,
            can_advance=can_advance,
        )

    def _step_variables(self, step: WizardStep) -> list[VariableSpec]:
        """Resolve a step's field IDs to their variable specs, in step order."""
        return [var for f in step.fields if (var := self.get_variable_spec(f)) is not None]

    def _required_fields_filled(self, step: WizardStep, data: dict[str, Any]) -> bool:
        """True when every required field of the step has a non-empty raw value."""
        return all(
            data.get(var.id) not in (None, "") for var in self._step_variables(step) if var.required
        )

    def _render_field(self, var: VariableSpec, value: Any) -> FieldRender:
        """Validate one field value and attach the resulting error/warning."""
        error: str | None = None
        warning: str | None = None
        if value in (None, ""):
            if var.required:
                error = f"{var.label} is required"
            return FieldRender(spec=var, value=value, error=error, warning=warning)
        if var.validation is not None:
            errs, warns = self._validate_value(var, value)
            if errs:
                error = "; ".join(errs)
            if warns:
                warning = "; ".join(warns)
        return FieldRender(spec=var, value=value, error=error, warning=warning)


class ProductFormat(BaseModel):
    """A product format — physical or digital specification.

    Defines the concrete production specification for a product:
    dimensions, materials, binding, pricing, and page constraints.
    """

    model_config = ConfigDict(  # noqa: vulture - pydantic model configuration, consumed by the framework
        frozen=True,
        extra="forbid",
        validate_by_name=True,
        validate_by_alias=True,
    )

    # Identity
    id: str = Field(..., description="Unique format identifier")
    name: str = Field(..., description="Human-readable name")  # noqa: vulture - public catalog API exercised by tests
    description: str = Field(default="")  # noqa: vulture - declarative payload, populated by the loader and read by tests

    # Physical specification
    trim_width_in: float = Field(..., gt=0)
    trim_height_in: float = Field(..., gt=0)
    bleed_in: float = Field(default=0.125, ge=0)
    safety_margin_in: float = Field(default=0.5, ge=0)  # noqa: vulture - public catalog API exercised by tests
    gutter_margin_in: float = Field(default=0.125, ge=0)  # noqa: vulture - public catalog API exercised by tests
    binding: str = Field(default="Perfect")  # noqa: vulture - public catalog API exercised by tests
    paper: str = Field(default="80# Coated White")  # noqa: vulture - public catalog API exercised by tests
    color_mode: str = Field(default="Full Color")  # noqa: vulture - public catalog API exercised by tests
    print_quality: str = Field(default="Premium")  # noqa: vulture - public catalog API exercised by tests
    cover_finish: str = Field(default="Matte")  # noqa: vulture - public catalog API exercised by tests

    # Page constraints
    page_count: int = Field(default=32, ge=1)
    min_pages: int = Field(default=2, ge=1)
    max_pages: int = Field(default=800, ge=1)

    # Pricing
    base_price_usd: float = Field(default=0.0, ge=0)
    per_page_price_usd: float = Field(default=0.0, ge=0)
    retail_price_usd: float = Field(default=0.0, ge=0)
    pod_package_id: str = Field(default="")  # noqa: vulture - public catalog API exercised by tests

    # Optional extensions
    weight_oz: float = Field(default=0.0, ge=0)  # noqa: vulture - public catalog API exercised by tests
    art_styles: tuple[str, ...] = Field(default_factory=tuple)  # noqa: vulture - public catalog API exercised by tests
    interest_themes: tuple[str, ...] = Field(default_factory=tuple)  # noqa: vulture - public catalog API exercised by tests
    interest_pages_per_theme: int = Field(default=0, ge=0)  # noqa: vulture - public catalog API exercised by tests

    # Status
    is_active: bool = Field(default=True)  # noqa: vulture - public catalog API exercised by tests

    @model_validator(mode="after")  # noqa: vulture - public catalog API exercised by tests
    def _validate_page_bounds(self) -> ProductFormat:
        if self.min_pages > self.max_pages:
            raise ValueError("min_pages must be <= max_pages")
        if not (self.min_pages <= self.page_count <= self.max_pages):
            raise ValueError("page_count must be between min_pages and max_pages")
        return self

    @property  # noqa: vulture - public catalog API exercised by tests
    def trim_size_in(self) -> tuple[float, float]:
        return (self.trim_width_in, self.trim_height_in)

    @property  # noqa: vulture - public catalog API exercised by tests
    def bleed_size_in(self) -> tuple[float, float]:
        b = self.bleed_in
        return (self.trim_width_in + 2 * b, self.trim_height_in + 2 * b)

    def print_cost(self, quantity: int = 1) -> float:
        """Calculate print cost for a quantity."""
        unit = self.base_price_usd + (self.page_count * self.per_page_price_usd)
        return round(unit * quantity, 2)

    def margin(self, retail: float | None = None, quantity: int = 1) -> float:  # noqa: vulture - public catalog API exercised by tests
        """Calculate margin (retail - print cost)."""
        r = retail or self.retail_price_usd
        return round(r - self.print_cost(quantity), 2)

    def spine_width_in(self) -> float:
        """Calculate spine width in inches based on page count."""
        # Standard formula: page_count / pages_per_inch + cover_thickness
        # Using 444 pages per inch for coated paper + 0.06" cover
        return (self.page_count / 444) + 0.06

    def trim_width_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return self.trim_width_in * 72

    def trim_height_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return self.trim_height_in * 72

    def bleed_width_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return (self.trim_width_in + 2 * self.bleed_in) * 72

    def bleed_height_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return (self.trim_height_in + 2 * self.bleed_in) * 72

    def cover_width_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return (
            self.bleed_in
            + self.trim_width_in
            + self.spine_width_in()
            + self.trim_width_in
            + self.bleed_in
        ) * 72

    def cover_height_pt(self) -> float:  # noqa: vulture - public catalog API exercised by tests
        return (self.bleed_in + self.trim_height_in + self.bleed_in) * 72


@dataclass(frozen=True)
class ValidationResult:
    """Result of validating input against a template."""

    is_valid: bool  # noqa: vulture - public catalog API exercised by tests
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

    spec: VariableSpec  # noqa: vulture - public catalog API exercised by tests
    value: Any = None
    error: str | None = None  # noqa: vulture - public catalog API exercised by tests
    warning: str | None = None


class WidgetManifest(BaseModel):
    """Widget manifest entry for catalog-contributed widgets."""

    model_config = ConfigDict(frozen=True, extra="forbid")  # noqa: vulture - pydantic model configuration, consumed by the framework

    widget_id: str  # noqa: vulture - public catalog API exercised by tests
    widget_type: str  # "product_form", "wizard_step", "catalog_picker"  # noqa: vulture - public catalog API exercised by tests
    label: str
    description: str  # noqa: vulture - declarative payload, populated by the loader and read by tests
    capabilities: list[str] = Field(default_factory=list)  # noqa: vulture - public catalog API exercised by tests
    config_schema: dict[str, Any] = Field(default_factory=dict)  # noqa: vulture - public catalog API exercised by tests


def create_widget_manifests() -> list[WidgetManifest]:
    """Create the standard catalog widget manifests.

    Returns the three canonical widgets:
    1. Product form — renders a product configuration form
    2. Wizard step renderer — renders a single wizard step
    3. Catalog picker — product/template selection UI
    """
    return [
        WidgetManifest(
            widget_id="catalog.product_form",
            widget_type="product_form",
            label="Product Configuration Form",
            description="Renders a form for configuring a product format",
            capabilities=["catalog.product.configure"],
            config_schema={
                "type": "object",
                "properties": {
                    "format_id": {"type": "string", "description": "ProductFormat ID to configure"},
                    "readonly": {"type": "boolean", "default": False},
                },
                "required": ["format_id"],
            },
        ),
        WidgetManifest(
            widget_id="catalog.wizard_step",
            widget_type="wizard_step",
            label="Wizard Step Renderer",
            description="Renders a single wizard step from a ProductTemplate",
            capabilities=["catalog.template.wizard_step"],
            config_schema={
                "type": "object",
                "properties": {
                    "template_id": {"type": "string", "description": "ProductTemplate slug"},
                    "step_id": {"type": "string", "description": "Wizard step ID"},
                    "data": {"type": "object", "description": "Current form data"},
                },
                "required": ["template_id", "step_id"],
            },
        ),
        WidgetManifest(
            widget_id="catalog.catalog_picker",
            widget_type="catalog_picker",
            label="Catalog Picker",
            description="Product/template selection UI for browsing available options",
            capabilities=["catalog.browse", "catalog.select"],
            config_schema={
                "type": "object",
                "properties": {
                    "mode": {
                        "type": "string",
                        "enum": ["template", "format", "both"],
                        "default": "both",
                    },
                    "filter_active": {"type": "boolean", "default": True},
                },
            },
        ),
    ]
