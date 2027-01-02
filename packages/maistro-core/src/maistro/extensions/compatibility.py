"""Compatibility resolution for candidate extensions (#953, M9-B2).

Pure evaluation over the manifest snapshot: platform API compatibility and
declared-dependency resolution against the extensions already active in the
target scope. No I/O, no imports, no side effects — a compatibility failure is
a plain data answer the service turns into a REJECTED record.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from maistro.extensions.manifest import SEMVER_RE
from maistro.extensions.types import ExtensionManifest


def _parse_semver(version: str) -> tuple[int, int, int] | None:
    match = SEMVER_RE.match(version)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def range_violation(range_spec: str, installed_version: str) -> str | None:
    """Why ``installed_version`` does not satisfy ``range_spec``, or ``None``.

    The one evaluator for the dependency-range grammar the extension contract
    documents — an exact semver, ``^X.Y.Z`` (same major, at or above the
    floor), or ``*`` — so install-time dependency resolution and every other
    consumer of a declared range (the Workshop template importer among them)
    cannot drift into two meanings of "compatible". A range outside the
    grammar is a violation, never a lenient match: an unknown range must fail
    closed.
    """
    installed = _parse_semver(installed_version)
    if installed is None:
        return f"installed version {installed_version!r} is not a strict MAJOR.MINOR.PATCH version"
    if range_spec == "*":
        return None
    if range_spec.startswith("^"):
        floor = _parse_semver(range_spec[1:])
        if floor is None:
            return f"range {range_spec!r} is not a genuine caret range"
        if installed < floor:
            return f"installed {installed_version} is below the caret floor {range_spec[1:]}"
        if installed[0] != floor[0]:
            return f"installed {installed_version} leaves the caret major {floor[0]}"
        return None
    exact = _parse_semver(range_spec)
    if exact is None:
        return f"range {range_spec!r} is not a genuine exact version or caret range"
    if installed != exact:
        return f"installed {installed_version} is not the exact version {range_spec}"
    return None


def range_satisfied(range_spec: str, installed_version: str) -> bool:
    """Whether ``installed_version`` satisfies the declared range — the
    affirmative form of :func:`range_violation`, same grammar, same
    fail-closed posture for a range outside it."""
    return range_violation(range_spec, installed_version) is None


@dataclass(frozen=True)
class CompatibilityPolicy:
    """What the platform requires of a candidate extension."""

    #: The platform's own extension API version; candidates must share its
    #: major version (the compatibility rule the code registry already uses).
    platform_api_version: str
    #: Versions of extensions currently ACTIVE in the target scope, by id.
    installed_versions: Mapping[str, str]


@dataclass(frozen=True)
class CompatibilityReport:
    """The answer to "can this platform run this extension here"."""

    compatible: bool
    failures: tuple[str, ...] = ()


def evaluate_platform_compatibility(
    manifest: ExtensionManifest, platform_api_version: str
) -> CompatibilityReport:
    """The platform-API half of the evaluation, standalone.

    Install-time evaluation and runtime health projections (#978) must agree
    on what "incompatible" means, so both call this one check: the platform's
    API major version against the manifest's declared one. Dependency
    resolution is deliberately NOT part of it — runtime dependency state has
    its own readiness gate and its own, transient, summary state.
    """
    failures: list[str] = []
    platform = _parse_semver(platform_api_version)
    candidate = _parse_semver(manifest.api_version)
    if platform is None or candidate is None:
        failures.append(
            f"api_version comparison failed: platform={platform_api_version!r} "
            f"candidate={manifest.api_version!r}"
        )
    elif candidate[0] != platform[0]:
        failures.append(
            f"api_version major mismatch: platform is {platform[0]}, "
            f"{manifest.extension_id} {manifest.version} requires {manifest.api_version}"
        )
    return CompatibilityReport(compatible=not failures, failures=tuple(failures))


def evaluate_compatibility(
    manifest: ExtensionManifest, policy: CompatibilityPolicy
) -> CompatibilityReport:
    """Check platform API compatibility and resolve declared dependencies."""
    failures: list[str] = [
        *evaluate_platform_compatibility(manifest, policy.platform_api_version).failures
    ]

    for dependency in manifest.dependencies:
        installed_version = policy.installed_versions.get(dependency.extension_id)
        if installed_version is None:
            failures.append(
                f"missing dependency: {dependency.extension_id} "
                f"(range {dependency.range_spec}) is not active in this scope"
            )
        elif not range_satisfied(dependency.range_spec, installed_version):
            failures.append(
                f"dependency conflict: {dependency.extension_id} is active at "
                f"{installed_version}, which does not satisfy {dependency.range_spec}"
            )

    return CompatibilityReport(compatible=not failures, failures=tuple(failures))
