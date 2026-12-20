"""Upgrade preview: permission and schema deltas before staging (#3140).

An operator about to stage a new version needs to see, from the candidate's
manifest bytes alone, exactly what would change against the version currently
active in the Workspace: which permissions are new (the authority delta the
authorization decision is about), and which parts of the declared contract
*schema* move — entry points, dependencies, UI contributions, the contract
(``api_version``) and the artifact digest. Everything here is derived from
immutable manifest snapshots; nothing imports or executes extension code, and
nothing mutates a record. The permission half is computed by the existing
authority owner (:func:`maistro.extensions.authority.compute_authority_delta`),
so the preview and the later inspection can never disagree about what is new.
"""

from __future__ import annotations

from dataclasses import dataclass

from maistro.extensions.authority import AuthorityBaseline, AuthorityDelta, compute_authority_delta
from maistro.extensions.types import ExtensionDependency, ExtensionInstallRecord, ExtensionManifest


@dataclass(frozen=True)
class EntryPointsDelta:
    """Declared entry points by name: added, removed, or changed target."""

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    changed: tuple[str, ...] = ()


@dataclass(frozen=True)
class SchemaDelta:
    """What moves in the candidate's declared contract schema."""

    #: The contract version pair when ``api_version`` changes, else ``None``.
    api_version: tuple[str, str] | None = None
    entry_points: EntryPointsDelta = EntryPointsDelta()
    dependencies_added: tuple[ExtensionDependency, ...] = ()
    dependencies_removed: tuple[ExtensionDependency, ...] = ()
    widgets_added: tuple[str, ...] = ()
    widgets_removed: tuple[str, ...] = ()
    views_added: tuple[str, ...] = ()
    views_removed: tuple[str, ...] = ()
    #: True when the artifact digest differs — always true for a genuinely new
    #: build, and the signal that resumed Runs must keep the prior digest.
    artifact_changed: bool = False

    @property
    def changed(self) -> bool:
        """Whether any part of the declared schema moves."""
        return any(
            (
                self.api_version is not None,
                self.entry_points != EntryPointsDelta(),
                bool(self.dependencies_added),
                bool(self.dependencies_removed),
                bool(self.widgets_added),
                bool(self.widgets_removed),
                bool(self.views_added),
                bool(self.views_removed),
                self.artifact_changed,
            )
        )

    def describe(self) -> str:
        """A stable, human-readable rendering of every moving part."""
        parts: list[str] = []
        if self.api_version is not None:
            parts.append(f"contract {self.api_version[0]} -> {self.api_version[1]}")
        for label, names in (
            ("entry points added", self.entry_points.added),
            ("entry points removed", self.entry_points.removed),
            ("entry points retargeted", self.entry_points.changed),
            ("widgets added", self.widgets_added),
            ("widgets removed", self.widgets_removed),
            ("views added", self.views_added),
            ("views removed", self.views_removed),
        ):
            if names:
                parts.append(f"{label}: " + ", ".join(names))
        for label, dependencies in (
            ("dependencies added", self.dependencies_added),
            ("dependencies removed", self.dependencies_removed),
        ):
            if dependencies:
                parts.append(
                    f"{label}: "
                    + ", ".join(f"{d.extension_id} {d.range_spec}" for d in dependencies)
                )
        if self.artifact_changed:
            parts.append("artifact digest changed")
        return "; ".join(parts) if parts else "declared schema unchanged"


@dataclass(frozen=True)
class UpgradePreview:
    """The permission and schema deltas of one candidate against the active version."""

    extension_id: str
    #: ``None`` when the extension has no active version in the scope (a first
    #: install, not an upgrade).
    current_version: str | None
    candidate_version: str
    current_source_sha256: str | None
    candidate_source_sha256: str
    permissions: AuthorityDelta
    schema: SchemaDelta

    @property
    def requires_authorization(self) -> bool:
        """The candidate asks for authority the current grant does not hold."""
        return self.permissions.requires_authorization

    def describe(self) -> str:
        """The one-line operator summary of the upgrade."""
        if self.current_version is None:
            head = f"{self.extension_id} {self.candidate_version} is a first install"
        else:
            head = f"{self.extension_id} {self.current_version} -> {self.candidate_version}"
        permission_summary = (
            f"{len(self.permissions.new)} new permission(s)"
            + (f" ({', '.join(self.permissions.new)})" if self.permissions.new else "")
            + f", {len(self.permissions.retained)} retained"
            + (f", {len(self.permissions.dropped)} dropped" if self.permissions.dropped else "")
        )
        return f"{head}: {permission_summary}; {self.schema.describe()}"


def _entry_point_targets(manifest: ExtensionManifest) -> dict[str, tuple[str, str]]:
    return {point.name: (point.module, point.attribute) for point in manifest.entry_points}


def _ui_ids(manifest: ExtensionManifest) -> tuple[frozenset[str], frozenset[str]]:
    if manifest.ui is None:
        return frozenset(), frozenset()
    return (
        frozenset(widget.id for widget in manifest.ui.widgets),
        frozenset(view.id for view in manifest.ui.views),
    )


def schema_delta(current: ExtensionManifest | None, candidate: ExtensionManifest) -> SchemaDelta:
    """The declared-schema movement from ``current`` to ``candidate``.

    A first install (``current is None``) reports everything the candidate
    declares as added, so an operator reads the same shape of answer either
    way.
    """
    if current is None:
        widgets, views = _ui_ids(candidate)
        return SchemaDelta(
            api_version=(candidate.api_version, candidate.api_version),
            entry_points=EntryPointsDelta(
                added=tuple(point.name for point in candidate.entry_points)
            ),
            dependencies_added=tuple(candidate.dependencies),
            widgets_added=tuple(sorted(widgets)),
            views_added=tuple(sorted(views)),
            artifact_changed=True,
        )

    before = _entry_point_targets(current)
    after = _entry_point_targets(candidate)
    entry_points = EntryPointsDelta(
        added=tuple(sorted(after.keys() - before.keys())),
        removed=tuple(sorted(before.keys() - after.keys())),
        changed=tuple(
            sorted(name for name in before.keys() & after.keys() if before[name] != after[name])
        ),
    )
    current_deps = set(current.dependencies)
    candidate_deps = set(candidate.dependencies)
    before_widgets, before_views = _ui_ids(current)
    after_widgets, after_views = _ui_ids(candidate)
    return SchemaDelta(
        api_version=(
            (current.api_version, candidate.api_version)
            if current.api_version != candidate.api_version
            else None
        ),
        entry_points=entry_points,
        dependencies_added=tuple(sorted(candidate_deps - current_deps, key=_dependency_key)),
        dependencies_removed=tuple(sorted(current_deps - candidate_deps, key=_dependency_key)),
        widgets_added=tuple(sorted(after_widgets - before_widgets)),
        widgets_removed=tuple(sorted(before_widgets - after_widgets)),
        views_added=tuple(sorted(after_views - before_views)),
        views_removed=tuple(sorted(before_views - after_views)),
        artifact_changed=current.artifact_sha256 != candidate.artifact_sha256,
    )


def _dependency_key(dependency: ExtensionDependency) -> tuple[str, str]:
    return (dependency.extension_id, dependency.range_spec)


def preview_upgrade(
    current: ExtensionInstallRecord | None,
    candidate: ExtensionManifest,
    *,
    pre_approved: frozenset[str] = frozenset(),
) -> UpgradePreview:
    """Preview ``candidate`` against the currently active ``current`` record.

    ``pre_approved`` is the platform's pre-approval set, the same input the
    service hands the authority owner at inspection, so ``permissions.new``
    here is exactly the set an authorization decision would be about.
    """
    baseline = AuthorityBaseline(
        previously_granted=frozenset(current.granted_permissions)
        if current is not None
        else frozenset(),
        pre_approved=pre_approved,
    )
    return UpgradePreview(
        extension_id=candidate.extension_id,
        current_version=current.version if current is not None else None,
        candidate_version=candidate.version,
        current_source_sha256=current.manifest.source_sha256 if current is not None else None,
        candidate_source_sha256=candidate.source_sha256,
        permissions=compute_authority_delta(candidate.permissions, baseline),
        schema=schema_delta(current.manifest if current is not None else None, candidate),
    )


__all__ = [
    "EntryPointsDelta",
    "SchemaDelta",
    "UpgradePreview",
    "preview_upgrade",
    "schema_delta",
]
