"""In-memory references for the Workshop durable stores (#2861).

Two reference implementations of the core layout/template boundary:

- :class:`InMemoryWorkspaceTemplateStore` — versioned pattern storage keyed
  ``(template_id, version)``.
- :class:`InMemoryWorkspaceLayoutStore` — the durable composition boundary
  generalized from the composition runtime's contract (#1048/#2554): one
  scope-keyed row per host, a revision counter, and the read-back discipline
  ("a write that did not land is not a success").

These are the contract definitions, not throwaway fakes: the durable twins
must agree with them on every rule, and the conformance suite runs the same
checks against memory, SQLite and PostgreSQL unchanged.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

from maistro.workshop.model import (
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    LayoutPersistenceError,
    WorkspaceTemplate,
    check_revision,
    version_sort_key,
)


class InMemoryWorkspaceTemplateStore:
    """Reference template storage: ``(id, version)`` keyed, latest wins reads.

    M1 product-local projection: Workspace
    M1 product-local projection: Template

    Stores Workshop workspace pattern envelopes keyed by ``(template_id, version)``;
    canonical Workspace and spec-template entities remain owned by ``maistro.workspaces``
    and ``maistro.builders``.
    """

    def __init__(self) -> None:
        self._templates: dict[tuple[str, str], WorkspaceTemplate] = {}
        self._lock = asyncio.Lock()

    async def save_template(self, template: WorkspaceTemplate) -> None:
        async with self._lock:
            self._templates[(template.template_id, template.version)] = template

    async def get_template(
        self, template_id: str, *, version: str | None = None
    ) -> WorkspaceTemplate | None:
        async with self._lock:
            if version is not None:
                return self._templates.get((template_id, version))
            versions = [v for (tid, v) in self._templates if tid == template_id]
            if not versions:
                return None
            latest = max(versions, key=version_sort_key)
            return self._templates[(template_id, latest)]

    async def list_templates(self) -> list[WorkspaceTemplate]:
        async with self._lock:
            return [
                self._templates[key]
                for key in sorted(self._templates, key=lambda k: (k[0], version_sort_key(k[1])))
            ]

    async def delete_template(self, template_id: str) -> None:
        async with self._lock:
            for key in [k for k in self._templates if k[0] == template_id]:
                del self._templates[key]


class InMemoryWorkspaceLayoutStore:
    """Reference durable composition boundary: one row per scope key.

    M1 product-local projection: Workspace

    Persists presentation compositions keyed by Workspace/Project scope; canonical
    Workspace ownership remains in ``maistro.workspaces``.

    The save path encodes the two rules the durable twins must reproduce:
    a stale ``expected_revision`` is a loud conflict, and the returned record
    is what was read back from the store — the reference reads back through
    its own map, the durable twins read back through their row, and both
    refuse when the round trip does not return what went in.
    """

    def __init__(self) -> None:
        self._records: dict[str, CompositionRecord] = {}
        self._lock = asyncio.Lock()

    async def load_layout(self, scope: CompositionScope) -> CompositionRecord | None:
        async with self._lock:
            record = self._records.get(scope.key)
            if record is None:
                return None
            return record.model_copy(deep=True)

    async def save_layout(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        async with self._lock:
            current = self._records.get(scope.key)
            check_revision(current.revision if current is not None else 0, expected_revision)
            revision = (current.revision if current is not None else 0) + 1
            record = CompositionRecord(
                revision=revision,
                updated_at=datetime.now(UTC),
                layout=layout.model_copy(deep=True),
            )
            self._records[scope.key] = record
            read_back = self._records.get(scope.key)
            if read_back is None or read_back.layout.model_dump() != layout.model_dump():
                raise LayoutPersistenceError(
                    f"composition save for {scope.key} did not land: the stored row does "
                    "not match what was written"
                )
            return read_back.model_copy(deep=True)


__all__ = [
    "InMemoryWorkspaceLayoutStore",
    "InMemoryWorkspaceTemplateStore",
]
