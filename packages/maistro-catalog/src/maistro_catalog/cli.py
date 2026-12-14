"""Command-line inspection surface for the maistro-catalog package.

``maistro-catalog`` renders the loaded catalog in a terminal shell: templates
with their typed variables and wizard steps, formats with their physical and
pricing specs, and the widget manifests with the canonical capability refs they
declare. All data comes from the package's YAML catalog and Pydantic models —
the same surface a pattern shell (BookMaker, hive workspaces) consumes.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from maistro_catalog import (
    create_widget_manifests,
    load_all_formats_from_dir,
    load_all_templates_from_dir,
)
from maistro_catalog.types import ProductFormat as ProductFormatModel
from maistro_catalog.types import ProductTemplate as ProductTemplateModel
from maistro_catalog.types import WidgetManifest as WidgetManifestModel


def _template_summary(template: ProductTemplateModel) -> dict[str, Any]:
    return {
        "slug": template.slug,
        "title": template.display_title,
        "version": template.version,
        "page_count": template.page_count,
        "required_variables": [v.id for v in template.required_variables],
        "optional_variables": [v.id for v in template.optional_variables],
        "wizard_steps": [s.id for s in template.wizard_steps],
        "compatible_products": list(template.compatible_products),
    }


def _template_detail(template: ProductTemplateModel) -> dict[str, Any]:
    detail = _template_summary(template)
    detail["variables"] = [
        {
            "id": var.id,
            "label": var.label,
            "type": var.type,
            "required": var.required,
            "validation": var.validation.model_dump() if var.validation else None,
        }
        for var in template.all_variables()
    ]
    detail["wizard_steps"] = [
        {"id": step.id, "title": step.title, "fields": list(step.fields)}
        for step in template.wizard_steps
    ]
    return detail


def _format_summary(fmt: ProductFormatModel) -> dict[str, Any]:
    return {
        "id": fmt.id,
        "name": fmt.name,
        "trim": f"{fmt.trim_width_in}x{fmt.trim_height_in} in",
        "binding": fmt.binding,
        "page_bounds": [fmt.min_pages, fmt.max_pages],
        "retail_price_usd": fmt.retail_price_usd,
        "is_active": fmt.is_active,
    }


def _widget_summary(manifest: WidgetManifestModel) -> dict[str, Any]:
    return {
        "widget_id": manifest.widget_id,
        "widget_type": manifest.widget_type,
        "label": manifest.label,
        "capabilities": list(manifest.capabilities),
    }


def _emit(rows: list[dict[str, Any]], *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(rows, indent=2))
        return
    for row in rows:
        print(json.dumps(row, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="maistro-catalog",
        description="Render the maistro-catalog product catalog in a shell.",
    )
    parser.add_argument("--json", action="store_true", help="emit JSON documents")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("templates", help="list all templates")
    show_template = sub.add_parser("template", help="render one template in full")
    show_template.add_argument("slug")

    sub.add_parser("formats", help="list all formats")
    show_format = sub.add_parser("format", help="render one format in full")
    show_format.add_argument("format_id")

    sub.add_parser("widgets", help="render the catalog-contributed widget manifests")
    return parser


def _cmd_templates(args: argparse.Namespace) -> int:
    """Render every catalog template as its summary row."""
    _emit([_template_summary(t) for t in load_all_templates_from_dir()], as_json=args.json)
    return 0


def _cmd_template(args: argparse.Namespace) -> int:
    """Render one template in full; exit 1 when the slug matches nothing."""
    slug = args.slug
    matches = [t for t in load_all_templates_from_dir() if t.slug == slug]
    if not matches:
        print(f"no template with slug {slug!r}", file=sys.stderr)
        return 1
    _emit([_template_detail(matches[0])], as_json=args.json)
    return 0


def _cmd_formats(args: argparse.Namespace) -> int:
    """Render every catalog format as its summary row."""
    _emit([_format_summary(f) for f in load_all_formats_from_dir()], as_json=args.json)
    return 0


def _cmd_format(args: argparse.Namespace) -> int:
    """Render one format's summary; exit 1 when the id matches nothing."""
    format_id = args.format_id
    format_matches = [f for f in load_all_formats_from_dir() if f.id == format_id]
    if not format_matches:
        print(f"no format with id {format_id!r}", file=sys.stderr)
        return 1
    _emit([_format_summary(format_matches[0])], as_json=args.json)
    return 0


def _cmd_widgets(args: argparse.Namespace) -> int:
    """Render the widget manifests the catalog contributes."""
    _emit([_widget_summary(w) for w in create_widget_manifests()], as_json=args.json)
    return 0


_COMMANDS = {
    "templates": _cmd_templates,
    "template": _cmd_template,
    "formats": _cmd_formats,
    "format": _cmd_format,
    "widgets": _cmd_widgets,
}


def main(argv: list[str] | None = None) -> int:  # noqa: vulture - console-script entry point ([project.scripts] maistro-catalog), the maistro_registry.cli precedent
    args = build_parser().parse_args(argv)
    handler = _COMMANDS.get(args.command)
    if handler is None:
        return 2
    return handler(args)
