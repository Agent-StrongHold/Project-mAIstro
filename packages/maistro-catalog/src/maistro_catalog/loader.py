"""YAML loading utilities for ProductTemplate and ProductFormat."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from maistro_catalog.types import (
    ProductFormat,
    ProductTemplate,
    ValidationRule,
    VariableSpec,
    WizardStep,
)


def load_yaml(path: str | Path, subdir: str = "templates") -> dict[str, Any]:
    """Load a YAML file and return the parsed dict."""
    path = Path(path)
    if not path.is_absolute():
        # Package root is 3 levels up from this file: src/maistro_catalog/loader.py -> packages/maistro-catalog/
        package_root = Path(__file__).parent.parent.parent
        # If path already starts with subdir/, don't prepend it again
        path_str = str(path)
        if path_str.startswith(f"{subdir}/"):
            path = package_root / path
        else:
            path = package_root / subdir / path
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
        return data if isinstance(data, dict) else {}


def load_template_from_yaml(path: str | Path) -> ProductTemplate:
    """Load a ProductTemplate from a YAML file."""
    path = Path(path)
    if path.is_absolute():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    else:
        data = load_yaml(path, subdir="templates")
    return _yaml_to_product_template(data)


def load_format_from_yaml(path: str | Path) -> ProductFormat:
    """Load a ProductFormat from a YAML file."""
    path = Path(path)
    if path.is_absolute():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    else:
        package_root = Path(__file__).parent.parent.parent
        path_str = str(path)
        if path_str.startswith("formats/"):
            path = package_root / path
        else:
            path = package_root / "formats" / path
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f)
    return _yaml_to_product_format(data)


def load_all_templates_from_dir(dir_path: str | Path = "") -> list[ProductTemplate]:
    """Load all ProductTemplate YAML files from a directory."""
    dir_path = Path(dir_path)
    if not dir_path.is_absolute():
        # If dir_path is empty or just "templates", use the default templates dir
        path_str = str(dir_path)
        if path_str == "" or path_str == "templates":
            dir_path = DEFAULT_TEMPLATE_DIR
        elif path_str.startswith("templates/"):
            dir_path = DEFAULT_TEMPLATE_DIR.parent / dir_path
        else:
            dir_path = DEFAULT_TEMPLATE_DIR.parent / "templates" / dir_path

    templates = []
    for p in sorted(dir_path.glob("*.yaml")):
        try:
            templates.append(load_template_from_yaml(p))
        except Exception as e:
            # Log but continue loading other templates
            import structlog

            log = structlog.get_logger()
            log.warning("Failed to load template", path=str(p), error=str(e))
    return templates


def load_all_formats_from_dir(dir_path: str | Path = "") -> list[ProductFormat]:
    """Load all ProductFormat YAML files from a directory."""
    dir_path = Path(dir_path)
    if not dir_path.is_absolute():
        # If dir_path is empty or just "formats", use the default formats dir
        path_str = str(dir_path)
        if path_str == "" or path_str == "formats":
            dir_path = DEFAULT_FORMAT_DIR
        elif path_str.startswith("formats/"):
            dir_path = DEFAULT_FORMAT_DIR.parent / dir_path
        else:
            dir_path = DEFAULT_FORMAT_DIR.parent / "formats" / dir_path

    formats = []
    for p in sorted(dir_path.glob("*.yaml")):
        try:
            formats.append(load_format_from_yaml(p))
        except Exception as e:
            import structlog

            log = structlog.get_logger()
            log.warning("Failed to load format", path=str(p), error=str(e))
    return formats


def _build_variable_spec(v: dict[str, Any]) -> VariableSpec:
    """Build a VariableSpec from raw YAML dict."""
    validation = None
    if "validation" in v:
        val_dict = dict(v["validation"])
        # Ensure type is present in validation (from variable level)
        if "type" not in val_dict and "type" in v:
            val_dict["type"] = v["type"]
        # Map YAML field names to model field names
        if "min" in val_dict:
            val_dict["min_value"] = val_dict.pop("min")
        if "max" in val_dict:
            val_dict["max_value"] = val_dict.pop("max")
        validation = ValidationRule(**val_dict)
    return VariableSpec(**{k: v for k, v in v.items() if k != "validation"}, validation=validation)


def _yaml_to_product_template(data: dict[str, Any]) -> ProductTemplate:
    """Convert raw YAML dict to ProductTemplate model."""
    # Convert variable specs
    required_vars = [_build_variable_spec(v) for v in data.get("required_variables", [])]
    optional_vars = [_build_variable_spec(v) for v in data.get("optional_variables", [])]

    # Convert wizard steps
    wizard_steps = [WizardStep(**s) for s in data.get("wizard_steps", [])]

    # Build template
    template_data = {
        "slug": data["slug"],
        "display_title": data["display_title"],
        "title_pattern": data["title_pattern"],
        "age_range": data.get("age_range", []),
        "page_count": data.get("page_count", 32),
        "illustration_style": data.get("illustration_style", "full_color"),
        "compatible_products": data.get("compatible_products", []),
        "required_variables": required_vars,
        "optional_variables": optional_vars,
        "wizard_steps": wizard_steps,
        "story_prompt": data.get("story_prompt", ""),
        "scene_structure": data.get("scene_structure", []),
        "description": data.get("description", ""),
        "themes": data.get("themes", []),
        "etsy_tags": data.get("etsy_tags", []),
        "preview_image_url": data.get("preview_image_url", ""),
        "sample_product_url": data.get("sample_book_url", data.get("sample_product_url", "")),
        "max_characters": data.get("max_characters", 1),
        "version": data.get("version", 1),
        "parent_template_id": data.get("parent_template_id"),
        "is_active": data.get("is_active", True),
        "creator_id": data.get("creator_id"),
    }

    return ProductTemplate(**template_data)


def _yaml_to_product_format(data: dict[str, Any]) -> ProductFormat:
    """Convert raw YAML dict to ProductFormat model."""
    # Handle both trim_size_in (list) and separate width/height
    trim_width = data.get("trim_width_in")
    trim_height = data.get("trim_height_in")
    if trim_width is None or trim_height is None:
        trim_size = data.get("trim_size_in", [7.5, 7.5])
        trim_width = trim_size[0]
        trim_height = trim_size[1]

    bleed = data.get("bleed_in", data.get("bleed_size_in", [0.125, 0.125]))
    bleed_in = bleed[0] if isinstance(bleed, list) else bleed

    format_data = {
        "id": data["id"],
        "name": data["name"],
        "description": data.get("description", ""),
        "trim_width_in": trim_width,
        "trim_height_in": trim_height,
        "bleed_in": bleed_in,
        "safety_margin_in": data.get("safety_margin_in", 0.5),
        "gutter_margin_in": data.get("gutter_margin_in", 0.125),
        "binding": data.get("binding", "Perfect"),
        "paper": data.get("paper", "80# Coated White"),
        "color_mode": data.get("color_mode", "Full Color"),
        "print_quality": data.get("print_quality", "Premium"),
        "cover_finish": data.get("cover_finish", "Matte"),
        "page_count": data.get("page_count", 32),
        "min_pages": data.get("min_pages", 32),
        "max_pages": data.get("max_pages", 800),
        "base_price_usd": data.get("base_price_usd", 0.0),
        "per_page_price_usd": data.get("per_page_price_usd", 0.0),
        "retail_price_usd": data.get("retail_price_usd", data.get("price_usd", 0.0)),
        "pod_package_id": data.get("pod_package_id", ""),
        "weight_oz": data.get("weight_oz", 0.0),
        "art_styles": tuple(data.get("art_styles", [])),
        "interest_themes": tuple(data.get("interest_themes", [])),
        "interest_pages_per_theme": data.get("interest_pages_per_theme", 0),
        "is_active": data.get("is_active", True),
    }

    return ProductFormat(**format_data)


# Default template/format directories (package-root relative)
_PACKAGE_ROOT = Path(__file__).parent.parent.parent
DEFAULT_TEMPLATE_DIR = _PACKAGE_ROOT / "templates"
DEFAULT_FORMAT_DIR = _PACKAGE_ROOT / "formats"
