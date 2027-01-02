"""Workspace template ("pattern") import (#2861).

A template arrives as canonical JSON bytes and either becomes governed state
or is refused with the reason attached — an import that cannot be governed is
never admitted. The validation order is the honesty order:

1. **Envelope.** UTF-8 JSON object, ``schema_version`` equal to the one this
   contract serializes, no unknown keys (an ignored key is a permission or a
   constraint the operator never saw — the manifest pipeline's rule, reused).
2. **Template shape.** Pydantic models with ``extra="forbid"``: ids, semver,
   closed host/resource vocabularies, bounded layout.
3. **Required packages.** Every ``required_packages`` entry must be met by
   the trusted installed-package view the caller passes — the packages that
   are actually mounted/active in the target scope, by id and version. A
   package that is not installed, or whose installed version fails the
   declared range, refuses the import *before any mutation*: installing or
   upgrading is an explicit, operator-shown act, never something an import
   runs. The range grammar is the extension contract's one — exact semver,
   caret, ``*`` — evaluated by :func:`maistro.extensions.compatibility.
   range_violation` so a template cannot mean something else by "compatible".
4. **Registry.** Every widget id the template names — worksurfaces and layout
   defaults alike — must resolve against the populated registry. Missing ids
   are an honest refusal naming them, never a silent drop: a pattern the
   host cannot render is not stored as if it imported cleanly.
5. **Persistence.** The template is stored, and its layout defaults are
   materialized into the workspace's Home composition through the runtime —
   the same write path a user save takes, revision-checked and read back.

The canonical serializer at the bottom of this module is the one byte-stable
form of a template document; the exporter reuses it so an import/export round
trip does not drift.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from maistro.extensions.compatibility import range_violation
from maistro.protocols.workshop import CompositionRuntime, WidgetRegistry, WorkspaceTemplateStore
from maistro.workshop.model import (
    SCHEMA_VERSION,
    CompositionScope,
    ImportResult,
    RequiredPackageUnmet,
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

    async def import_workspace(
        self,
        document: bytes,
        *,
        workspace_id: str,
        installed_packages: Mapping[str, str],
    ) -> ImportResult:
        template = parse_template_document(document)
        check_required_packages(template, installed_packages)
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


def check_required_packages(
    template: WorkspaceTemplate, installed_packages: Mapping[str, str]
) -> None:
    """Refuse a template whose required packages the trusted view cannot meet.

    ``installed_packages`` is the caller's trusted view of the packages that
    are actually mounted and active in the target scope, by package id and
    installed version — the extensions install service's own records, never a
    re-derivation here. A package that is absent refuses with an explicit
    "install it first" answer; a package present at an out-of-range version
    refuses with both versions named; a range outside the contract's grammar
    refuses as ungenuine. Nothing is installed, upgraded, executed or stored
    by this check — an unmet requirement is a refusal, not a trigger.
    """
    for requirement in template.required_packages:
        installed = installed_packages.get(requirement.package_id)
        if installed is None:
            raise RequiredPackageUnmet(
                f"required package {requirement.package_id!r} (range "
                f"{requirement.range_spec!r}) is not installed — install it "
                "explicitly and retry; the import does not install or run "
                "package code"
            )
        violation = range_violation(requirement.range_spec, installed)
        if violation is not None:
            raise RequiredPackageUnmet(
                f"required package {requirement.package_id!r} is installed at "
                f"{installed!r}, which does not satisfy the template's range "
                f"{requirement.range_spec!r}: {violation}"
            )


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
    "check_required_packages",
    "parse_template_document",
]
