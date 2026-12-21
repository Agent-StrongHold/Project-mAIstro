"""The host-governed widget registry: in-memory reference (#2861).

The registry answers exactly one question — "may this widget id render on
this surface?" — and answers it honestly in every state: available with the
registration that admitted it, or unavailable with a closed reason. There is
no plausible substitute and no blank: an unmounted package renders "requires
package X", which is :class:`~maistro.workshop.model.WidgetNotAvailable`
carrying its reason to whoever presents it.

Population is the host's job, at mount time, before any layout renders. The
contributions come from manifest snapshots — :class:`~maistro.extensions.
types.ExtensionManifest` objects the manifest pipeline already inspected from
raw bytes — so populating never imports package code and never trusts anything
but the inspected snapshot. This is the core seam behind the host's mounted-
optional-router report: a router that failed to mount contributes nothing,
and a widget nothing mounted declared resolves unavailable.
"""

from __future__ import annotations

import asyncio

from maistro.extensions.types import ExtensionManifest
from maistro.workshop.model import (
    WidgetRegistration,
    WidgetRegistrationConflict,
    WidgetResolution,
    parse_host_surface,
)


class InMemoryWidgetRegistry:
    """The reference implementation of the ``WidgetRegistry`` protocol.

    Single-process, lock-serialized, honest on every lookup. The durable
    twins (``SqliteWidgetRegistry``/``PgWidgetRegistry``) hold the same
    contract over rows, and the conformance suite runs the contract unchanged
    against all three.
    """

    def __init__(self) -> None:
        # Keyed (widget_id, host): one widget may be required on several
        # surfaces; each requirement is its own registration fact.
        self._registrations: dict[tuple[str, str], WidgetRegistration] = {}
        self._lock = asyncio.Lock()

    async def register(self, registration: WidgetRegistration) -> None:
        async with self._lock:
            key = (registration.widget_id, registration.host)
            existing = self._registrations.get(key)
            if existing is not None:
                if existing.model_dump() == registration.model_dump():
                    return
                raise WidgetRegistrationConflict(
                    f"widget {registration.widget_id!r} is already registered for "
                    f"{registration.host!r} by manifest {existing.source_sha256[:12]}…; "
                    f"refusing the different declaration from {registration.source_sha256[:12]}…"
                )
            self._registrations[key] = registration

    async def resolve(
        self, widget_id: str, *, host: str | None = None, version: str | None = None
    ) -> WidgetResolution:
        async with self._lock:
            candidates = [
                registration
                for (registered_id, surface), registration in sorted(self._registrations.items())
                if registered_id == widget_id and (host is None or surface == host)
            ]
            if candidates:
                registration = candidates[0]
                if version is not None and registration.version != version:
                    return WidgetResolution(
                        widget_id=widget_id, available=False, reason="version_mismatch"
                    )
                return WidgetResolution(
                    widget_id=widget_id, available=True, registration=registration
                )
            if any(key[0] == widget_id for key in self._registrations):
                return WidgetResolution(
                    widget_id=widget_id, available=False, reason="host_mismatch"
                )
            return WidgetResolution(widget_id=widget_id, available=False, reason="unknown_widget")

    async def registered_ids(self, *, host: str | None = None) -> list[str]:
        async with self._lock:
            ids = {
                widget_id
                for (widget_id, surface) in self._registrations
                if host is None or surface == host
            }
            return sorted(ids)


async def populate_widget_registry(
    registry: InMemoryWidgetRegistry, manifests: list[ExtensionManifest]
) -> int:
    """Register every ``ui`` widget contribution of the given manifest snapshots.

    This is the "mounted packages" door: the caller passes exactly the
    snapshots of the packages it actually mounted — a package whose router
    failed to mount contributes nothing — and the registry is populated before
    any layout renders. Manifests without a ``ui`` block contribute nothing.

    Two mounted manifests claiming one (widget_id, host) refuse loudly
    (:class:`WidgetRegistrationConflict`): the host cannot govern a widget two
    packages disagree about, and last-writer-wins would hide it. Returns the
    number of registrations admitted. Every admitted registration carries the
    manifest snapshot's package identity — publisher, permissions, version,
    digest — so a resolution answers "who is this widget from and what was
    the operator shown" without a second lookup.
    """

    admitted = 0
    for manifest in manifests:
        ui = manifest.ui
        if ui is None:
            continue
        for widget in ui.widgets:
            await registry.register(
                WidgetRegistration(
                    widget_id=widget.id,
                    host=parse_host_surface(widget.host),
                    title=widget.title,
                    extension_id=manifest.extension_id,
                    version=manifest.version,
                    source_sha256=manifest.source_sha256,
                    publisher=manifest.publisher,
                    permissions=manifest.permissions,
                )
            )
            admitted += 1
    return admitted


__all__ = [
    "InMemoryWidgetRegistry",
    "WidgetRegistrationConflict",
    "populate_widget_registry",
]
