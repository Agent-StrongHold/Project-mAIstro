"""Workspace template ("pattern") export (#2861).

The exporter produces the one canonical document for a stored template — the
serializer the importer defines — with the workspace's *current* composition
riding as ``layout_defaults``. Exporting is how a worked workspace becomes a
shareable pattern again: what the user actually composed, not what the
template guessed, is what the next import materializes.

Byte stability is the contract's honesty check: the same template over the
same composition always exports to the same bytes, so an import/export round
trip is assertable by equality. Exporting a template the store does not hold
is a typed refusal, not empty bytes pretending to be a pattern.
"""

from __future__ import annotations

from maistro.protocols.workshop import CompositionRuntime, WorkspaceTemplateStore
from maistro.workshop.importer import canonical_document_bytes
from maistro.workshop.model import (
    CompositionLayout,
    CompositionScope,
    UnknownTemplate,
    WorkspaceTemplate,
)


class WorkspaceTemplateExporter:
    """Reference implementation of the ``WorkspaceExporter`` protocol."""

    def __init__(
        self,
        template_store: WorkspaceTemplateStore,
        runtime: CompositionRuntime,
    ) -> None:
        self._template_store = template_store
        self._runtime = runtime

    async def export_workspace(self, template_id: str, *, workspace_id: str) -> bytes:
        stored = await self._template_store.get_template(template_id)
        if stored is None:
            raise UnknownTemplate(f"no workspace template {template_id!r} is stored")
        scope = CompositionScope(host="home", workspace_id=workspace_id)
        record = await self._runtime.load_composition(scope)
        exported = _with_composed_defaults(stored, record.layout) if record.revision else stored
        return canonical_document_bytes(exported)


def _with_composed_defaults(
    template: WorkspaceTemplate, layout: CompositionLayout
) -> WorkspaceTemplate:
    """Re-stamp the template's layout defaults with the composed layout."""
    return template.model_copy(update={"layout_defaults": layout})


__all__ = [
    "WorkspaceTemplateExporter",
]
