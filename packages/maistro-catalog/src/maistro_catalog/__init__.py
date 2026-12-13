"""maistro-catalog — Product catalog protocols for reusable patterns.

Exports:
- ProductTemplate: Parameterized product pattern with typed variables, wizard steps, versioning
- ProductFormat: Physical/digital product specification with pricing and specs
- Widget manifests: Product form, wizard-step renderer, catalog picker
- YAML loading utilities for template definitions
"""

from __future__ import annotations

from maistro_catalog.loader import (
    load_all_formats_from_dir,
    load_all_templates_from_dir,
    load_format_from_yaml,
    load_template_from_yaml,
)
from maistro_catalog.protocols import (
    ProductFormat,
    ProductTemplate,
    ValidationRule,
    VariableSpec,
    WidgetManifest,
    WizardStep,
)
from maistro_catalog.types import (
    create_widget_manifests,
)

__all__ = [
    "ProductFormat",
    "ProductTemplate",
    "ValidationRule",
    "VariableSpec",
    "WidgetManifest",
    "WizardStep",
    "create_widget_manifests",
    "load_all_formats_from_dir",
    "load_all_templates_from_dir",
    "load_format_from_yaml",
    "load_template_from_yaml",
]
