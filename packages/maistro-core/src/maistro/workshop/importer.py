"""Workspace template ("pattern") import (#2861).

A template arrives as canonical JSON bytes and either becomes governed state
or is refused with the reason attached — an import that cannot be governed is
never admitted. The validation order is the honesty order:

1. **Envelope.** UTF-8 JSON object, ``schema_version`` equal to the one this
   contract serializes, no unknown keys (an ignored key is a permission or a
   constraint the operator never saw — the manifest pipeline's rule, reused).
2. **Template shape.** Pydantic models with ``extra="forbid"``: ids, semver,
   closed host/resource vocabularies, bounded layout.
3. **Registry.** Every widget id the template names — worksurfaces and layout
   defaults alike — must resolve against the populated registry. Missing ids
   are an honest refusal naming them, never a silent drop: a pattern the
   host cannot render is not stored as if it imported cleanly.
4. **Persistence.** The template is stored, and its layout defaults are
   materialized into the workspace's Home composition through the runtime —
   the same write path a user save takes, revision-checked and read back.

The canonical serializer at the bottom of this module is the one byte-stable
form of a template document; the exporter reuses it so an import/export round
trip does not drift.
"""

from __future__ import annotations

import json
from typing import Any

from maistro.protocols.workshop import CompositionRuntime, WidgetRegistry, WorkspaceTemplateStore
from maistro.workshop.model import (
    SCHEMA_VERSION,
    CompositionScope,
    ImportResult,
    TemplateRejected,
    WorkspaceTemplate,
)

_ALLOWED_DOCUMENT_KEYS = frozenset({"schema_version", "template"})


class WorkspaceTemplateImporter:
    """Reference implementation of the ``WorkspaceImporter`` protocol."""

    def __init__(
        self,
        template_store: WorkspaceTemplateStore,
        runtime: CompositionRuntime,
        registry: WidgetRegistry,
    ) -> None:
        self._template_store = template_store
        self._runtime = runtime
        self._registry = registry

    async def import_workspace(self, document: bytes, *, workspace_id: str) -> ImportResult:
        template = parse_template_document(document)
        missing = await self._ungoverned_widget_ids(template)
        if missing:
            raise TemplateRejected(
                "template names widget ids the registry does not govern: "
                + ", ".join(sorted(missing))
                + " — mount the package that declares them and retry"
            )
        await self._template_store.save_template(template)
        scope = CompositionScope(host="home", workspace_id=workspace_id)
        record = await self._runtime.save_composition(scope, template.layout_defaults)
        return ImportResult(
            template_id=template.template_id,
            template_version=template.version,
            workspace_id=workspace_id,
            scope=scope,
            revision=record.revision,
        )

    async def _ungoverned_widget_ids(self, template: WorkspaceTemplate) -> set[str]:
        missing: set[str] = set()
        for surface in template.worksurfaces:
            for widget_id in surface.widgets:
                if not await self._governs(widget_id, host=surface.host):
                    missing.add(widget_id)
        for region in template.layout_defaults.regions:
            if not await self._governs(region.widget_id, host="home", version=region.version):
                missing.add(region.widget_id)
        return missing

    async def _governs(self, widget_id: str, *, host: str, version: str | None = None) -> bool:
        resolution = await self._registry.resolve(widget_id, host=host, version=version)
        return resolution.available


def parse_template_document(document: bytes) -> WorkspaceTemplate:
    """Decode and validate canonical template bytes into the typed model."""
    try:
        parsed: Any = json.loads(document.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TemplateRejected(f"not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise TemplateRejected("top-level template document must be an object")
    unknown = sorted(set(parsed) - _ALLOWED_DOCUMENT_KEYS)
    if unknown:
        raise TemplateRejected(f"unknown template document keys: {unknown}")
    if "schema_version" not in parsed or "template" not in parsed:
        raise TemplateRejected("template document requires schema_version and template")
    schema_version = parsed["schema_version"]
    if isinstance(schema_version, bool) or schema_version != SCHEMA_VERSION:
        raise TemplateRejected(f"unsupported template schema_version: {schema_version!r}")
    try:
        return WorkspaceTemplate.model_validate(parsed["template"])
    except ValueError as exc:
        raise TemplateRejected(str(exc)) from exc


def canonical_document_bytes(template: WorkspaceTemplate) -> bytes:
    """The one byte-stable serialization of a template document.

    Sorted keys and compact separators: the same template always serializes to
    the same bytes, which is what makes an import/export round trip checkable
    by equality rather than by re-parse.
    """
    document = {"schema_version": SCHEMA_VERSION, "template": template.model_dump()}
    return json.dumps(document, sort_keys=True, separators=(",", ":")).encode("utf-8")


__all__ = [
    "WorkspaceTemplateImporter",
    "canonical_document_bytes",
    "parse_template_document",
]
