"""The composition runtime: registry-validated composition over one layout
store (#2861).

This is the consumer the protocols exist for. The runtime holds the two
authorities the composition contract splits (#2554):

- ``save_composition`` is the *user* authority — any layout, pinned space
  included — after every instance validates against the populated registry;
- ``compose_adaptive`` is the *Agent* authority — unpinned space only. The
  payload never carries pinned instances and cannot name one: the runtime
  preserves the pinned set exactly as the user left it, refuses any payload
  that adds a pinned instance or rewrites one by reusing its id, and fills
  the unpinned space with what the Agent submitted. A user who pins 100% of
  a composition has left the Agent nothing to compose, and the runtime
  enforces that rather than trusting callers to re-derive it.

The registry must be populated before any layout renders. An id nothing
mounted declared resolves to the honest unavailable state, and a layout that
references one is refused at save time: a composition the host cannot govern
is never stored as if it rendered. Durability is delegated, never duplicated:
every write goes through the one ``WorkspaceLayoutStore`` with its revision
contract and read-back discipline, so the runtime adds no store, no lock and
no second authority.
"""

from __future__ import annotations

from maistro.protocols.workshop import WidgetRegistry, WorkspaceLayoutStore
from maistro.workshop.model import (
    CompositionLayout,
    CompositionRecord,
    CompositionScope,
    PinnedRegionWriteError,
    WidgetInstance,
    WidgetNotAvailable,
    WidgetResolution,
)


class WorkshopCompositionRuntime:
    """Reference implementation of the ``CompositionRuntime`` protocol."""

    def __init__(
        self,
        layout_store: WorkspaceLayoutStore,
        registry: WidgetRegistry,
    ) -> None:
        self._layout_store = layout_store
        self._registry = registry

    async def load_composition(self, scope: CompositionScope) -> CompositionRecord:
        record = await self._layout_store.load_layout(scope)
        if record is None:
            return CompositionRecord()
        return record

    async def save_composition(
        self,
        scope: CompositionScope,
        layout: CompositionLayout,
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        await self._validate_instances(layout, scope)
        return await self._layout_store.save_layout(
            scope, layout, expected_revision=expected_revision
        )

    async def compose_adaptive(
        self,
        scope: CompositionScope,
        regions: list[WidgetInstance],
        *,
        expected_revision: int | None = None,
    ) -> CompositionRecord:
        current = await self.load_composition(scope)
        if expected_revision is None:
            # Bind the write to the revision we composed from: a user save that
            # lands between the load and this write (including during registry
            # validation) bumps the revision and conflicts instead of having
            # the Agent's adaptive save overwrite the user's pinned set.
            expected_revision = current.revision
        kept = _preserve_pinned_space(current, regions)
        composed = CompositionLayout(regions=[*kept, *regions])
        await self._validate_instances(composed, scope)
        return await self._layout_store.save_layout(
            scope, composed, expected_revision=expected_revision
        )

    async def resolve_widget(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        return await self._registry.resolve(widget_id, host=host, version=version)

    async def _validate_instances(self, layout: CompositionLayout, scope: CompositionScope) -> None:
        for region in layout.regions:
            resolution = await self._registry.resolve(
                region.widget_id, host=scope.host, version=region.version
            )
            if not resolution.available:
                raise WidgetNotAvailable(
                    f"widget {region.widget_id!r} (instance {region.id!r}) does not resolve "
                    f"for host {scope.host!r}: {resolution.reason}"
                )


def _preserve_pinned_space(
    current: CompositionRecord, regions: list[WidgetInstance]
) -> list[WidgetInstance]:
    """Refuse adaptive writes that touch pinned space and return pinned instances."""
    kept = [r for r in current.layout.regions if r.pinned]
    pinned_ids = {r.id for r in kept}
    overlapping = sorted(pinned_ids.intersection(r.id for r in regions))
    if overlapping:
        raise PinnedRegionWriteError(
            "the Agent's compose payload rewrites pinned instance(s): " + ", ".join(overlapping)
        )
    newly_pinned = sorted(r.id for r in regions if r.pinned)
    if newly_pinned:
        raise PinnedRegionWriteError(
            "the Agent's compose payload adds pinned instance(s): " + ", ".join(newly_pinned)
        )
    return kept


__all__ = [
    "WorkshopCompositionRuntime",
]
