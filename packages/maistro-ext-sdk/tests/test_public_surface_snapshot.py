"""SDK public surface snapshot lock — slice ``ext-sdk-public-surface-snapshot`` (#3018, epic #938).

Closes gap G3 of the epic-938 slice plan: "public-surface governance is
policy-only. Nothing fails in CI when ``maistro_ext_sdk.__all__`` grows
silently; ADR-100526-9c55 governs intent, not practice."

This module is the practice. :data:`SNAPSHOT` is a hand-maintained literal of
the SDK's public surface — the package ``__all__``, the contract version and
the majors this SDK validates, the manifest schema field set (every model,
every field with its type and requiredness, the ``extra`` policy), the closed
authority vocabularies, and the shape of the emitted public JSON Schema.
:func:`assert_surface_locked` fails on any drift, and the failure names the
change, the contract-version consequence ADR-100526-9c55 attaches to that
class of change, whether the observed version move matches it, and the
update procedure.

Why a literal in the test suite rather than a generated document: the
snapshot must be the thing a reviewer reads in the diff. A generated file is
regenerated; a literal is edited, and the edit sits next to the version bump
it has to accompany.

Deliberately NOT locked: the package ``__version__`` (lockstep with the
monorepo per ADR-073126-c4e1, moves every release), docstrings, field
descriptions and validation error prose — none of them is contract.

Update path (the failure message prints the same steps)
-------------------------------------------------------
1. Classify the change with :data:`CHANGE_CLASSES` — additive → **minor**,
   breaking → **major** (ADR-100526-9c55 §1: "Major bumps mark breaking
   changes to the contract vocabulary; minor bumps add features
   backward-compatibly; patch bumps change nothing").
2. Bump ``EXTENSION_CONTRACT_VERSION`` in ``maistro_ext_sdk/contract.py`` to
   match. A major bump also extends ``SUPPORTED_CONTRACT_MAJORS`` (ADR
   Consequences) and anything removed needs its deprecation row with a
   removal target first (ADR §5).
3. The contract version exists as literals in three other places that move
   in lockstep: ``maistro.extensions.compat.CONTRACT_VERSION``,
   ``maistro.conformance.contract.CONTRACT_VERSION`` and
   ``maistro_ext_harness.contract.CONTRACT_VERSION``. The cross-package
   drift guard is slice #3016 (``ext-sdk-contract-version-drift-guard``).
4. Edit :data:`SNAPSHOT` in the same commit, so the diff *is* the review.

What the lock can and cannot see: it compares the committed snapshot with
the live SDK, so it catches a surface that moved without the snapshot, a
version that moved without the snapshot, and a bump that does not match the
class of the change (additive shipped as a major, breaking shipped as a
minor or a patch). It cannot see a snapshot edited in the same commit as an
un-bumped breaking change with no version move at all — that diff is
exactly the review the slice asks for, which is why the snapshot is a
literal here and not a generated file.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

import pytest
from pydantic import BaseModel

import maistro_ext_sdk
from maistro_ext_sdk import contract as contract_module
from maistro_ext_sdk import manifest as manifest_module
from maistro_ext_sdk import validation as validation_module
from maistro_ext_sdk.contract import parse_contract_version
from maistro_ext_sdk.manifest import ExtensionManifest
from maistro_ext_sdk.validation import MANIFEST_FILENAME, public_json_schema, validate_extension_dir

Bump = Literal["none", "minor", "major"]
_SEVERITY: dict[Bump, int] = {"none": 0, "minor": 1, "major": 2}

# ---------------------------------------------------------------------------
# the snapshot — the reviewable literal. Edit only via the update path above.
# ---------------------------------------------------------------------------

SNAPSHOT: dict[str, Any] = {
    "package": {
        "__all__": [
            "EXTENSION_CONTRACT_VERSION",
            "MANIFEST_FILENAME",
            "AuthorityError",
            "ContractVersion",
            "DataAuthority",
            "DependencyRef",
            "EntrypointMetadata",
            "ExtensionIdentity",
            "ExtensionManifest",
            "ExtensionManifestError",
            "FilesystemAuthority",
            "NetworkAuthority",
            "SecretRequirement",
            "ValidatedExtension",
            "contract_version",
            "manifest_from_dict",
            "manifest_from_json",
            "manifest_from_yaml",
            "public_json_schema",
            "validate_extension_dir",
            "validate_manifest",
        ],
        "MANIFEST_FILENAME": "extension.json",
    },
    "contract": {
        "EXTENSION_CONTRACT_VERSION": "1.0.0",
        "SUPPORTED_CONTRACT_MAJORS": [1],
        "schema_id": "https://maistro.dev/schemas/ext-sdk/extension-manifest-v1.json",
    },
    "manifest_models": {
        "ExtensionIdentity": {
            "extra": "forbid",
            "fields": {
                "id": {"type": "str", "required": True},
                "publisher": {"type": "str", "required": True},
                "version": {"type": "str", "required": True},
                "title": {"type": "str", "required": True},
                "description": {"type": "str", "required": False},
            },
        },
        "EntrypointMetadata": {
            "extra": "forbid",
            "fields": {
                "module": {"type": "str", "required": True},
                "object": {"type": "str", "required": True},
            },
        },
        "DependencyRef": {
            "extra": "forbid",
            "fields": {
                "id": {"type": "str", "required": True},
                "range": {"type": "str", "required": True},
            },
        },
        "DataAuthority": {
            "extra": "forbid",
            "fields": {"scopes": {"type": "tuple[str, ...]", "required": False}},
        },
        "NetworkAuthority": {
            "extra": "forbid",
            "fields": {
                "allow": {"type": "tuple[str, ...]", "required": False},
                "allowed_ports": {"type": "tuple[int, ...]", "required": False},
            },
        },
        "FilesystemAuthority": {
            "extra": "forbid",
            "fields": {
                "paths": {"type": "tuple[str, ...]", "required": False},
                "mode": {"type": "Literal['read', 'write', 'read-write']", "required": False},
            },
        },
        "SecretRequirement": {
            "extra": "forbid",
            "fields": {"name": {"type": "str", "required": True}},
        },
        "ExtensionManifest": {
            "extra": "forbid",
            "fields": {
                "id": {"type": "str", "required": True},
                "publisher": {"type": "str", "required": True},
                "version": {"type": "str", "required": True},
                "title": {"type": "str", "required": True},
                "description": {"type": "str", "required": False},
                "contract": {"type": "str", "required": True},
                "family": {
                    "type": "Literal['tool', 'skill', 'mcp-gateway', 'capability-provider', "
                    "'renderer-plugin']",
                    "required": True,
                },
                "capabilities": {"type": "tuple[str, ...]", "required": False},
                "effects": {"type": "tuple[str, ...]", "required": False},
                "data": {"type": "DataAuthority", "required": False},
                "network": {"type": "NetworkAuthority", "required": False},
                "filesystem": {"type": "FilesystemAuthority", "required": False},
                "secrets": {"type": "tuple[SecretRequirement, ...]", "required": False},
                "dependencies": {"type": "tuple[DependencyRef, ...]", "required": False},
                "optional_features": {"type": "tuple[str, ...]", "required": False},
                "entrypoint": {"type": "EntrypointMetadata", "required": True},
            },
        },
    },
    "vocabularies": {
        "CAPABILITIES": [
            "agent.read",
            "filesystem.read",
            "filesystem.write",
            "memory.read",
            "memory.write",
            "network.outbound",
            "run.read",
            "secrets.read",
            "tool.invoke",
            "workspace.read",
            "workspace.write",
        ],
        "EFFECTS": ["external-side-effect", "irreversible", "mutating", "read-only"],
        "DATA_SCOPES": ["agent", "artifacts", "memory", "messages", "run", "workspace"],
        "EXTENSION_FAMILIES": [
            "capability-provider",
            "mcp-gateway",
            "renderer-plugin",
            "skill",
            "tool",
        ],
        "OPTIONAL_FEATURES": ["background", "interactive", "scheduled", "streaming"],
        "FILESYSTEM_MODES": ["read", "read-write", "write"],
    },
    "json_schema": {
        "additionalProperties": False,
        "required": ["contract", "entrypoint", "family", "id", "publisher", "title", "version"],
        "properties": [
            "capabilities",
            "contract",
            "data",
            "dependencies",
            "description",
            "effects",
            "entrypoint",
            "family",
            "filesystem",
            "id",
            "network",
            "optional_features",
            "publisher",
            "secrets",
            "title",
            "version",
        ],
        "$defs": [
            "DataAuthority",
            "DependencyRef",
            "EntrypointMetadata",
            "FilesystemAuthority",
            "NetworkAuthority",
            "SecretRequirement",
        ],
    },
}

UPDATE_PROCEDURE = (
    "To update the snapshot (ADR-100526-9c55): "
    "(1) classify each change below — additive → minor, breaking → major; "
    "(2) bump EXTENSION_CONTRACT_VERSION in maistro_ext_sdk/contract.py to match "
    "(a major bump also extends SUPPORTED_CONTRACT_MAJORS; anything removed needs its "
    "deprecation row with a removal target first); "
    "(3) move the host/harness literals in lockstep — maistro.extensions.compat, "
    "maistro.conformance.contract, maistro_ext_harness.contract — guarded by #3016; "
    "(4) edit SNAPSHOT in packages/maistro-ext-sdk/tests/test_public_surface_snapshot.py "
    "in the same commit, so the diff is the review."
)


# ---------------------------------------------------------------------------
# what each class of change costs the contract version — ADR-100526-9c55
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChangeClass:
    """One row of the consequence table: the bump a change class requires and why."""

    bump: Bump
    consequence: str


_ADR = "ADR-100526-9c55"
_LOCKSTEP = (
    "move the host/harness literals in lockstep (maistro.extensions.compat, "
    "maistro.conformance.contract, maistro_ext_harness.contract — drift guard #3016)"
)
_ADDITIVE = (
    f"Additive → MINOR bump: {_ADR} §1 ('minor bumps add features backward-compatibly'). "
    "Bump EXTENSION_CONTRACT_VERSION to the next minor and update SNAPSHOT in the same commit."
)
_BREAKING = (
    f"Breaking → MAJOR bump: {_ADR} §1 ('major bumps mark breaking changes to the contract "
    "vocabulary'). Bump EXTENSION_CONTRACT_VERSION to the next major, extend "
    f"SUPPORTED_CONTRACT_MAJORS ({_ADR} Consequences), give anything removed a deprecation "
    f"row with a removal target first (§5), {_LOCKSTEP}, and update SNAPSHOT in the same commit."
)

CHANGE_CLASSES: dict[str, ChangeClass] = {
    "export.added": ChangeClass("minor", f"A new public export. {_ADDITIVE}"),
    "export.removed": ChangeClass(
        "major",
        f"A removed export breaks every 'from maistro_ext_sdk import X' using it. {_BREAKING}",
    ),
    "export.reordered": ChangeClass(
        "none",
        "Cosmetic: __all__ order carries no contract (ADR-100526-9c55 versions the surface, "
        "not its spelling), so no bump — but update SNAPSHOT so the lock stays the "
        "review-visible record.",
    ),
    "constant.changed": ChangeClass(
        "major",
        f"A public constant's value moved; every caller keyed on the old value breaks. {_BREAKING}",
    ),
    "contract.supported_majors_changed": ChangeClass(
        "major",
        f"SUPPORTED_CONTRACT_MAJORS extends only at a major boundary ({_ADR} Consequences). "
        f"{_BREAKING}",
    ),
    "contract.schema_id_changed": ChangeClass(
        "major",
        f"The public schema $id carries the contract major and moves only with one. {_BREAKING}",
    ),
    "model.added": ChangeClass("minor", f"A new manifest model reachable by name. {_ADDITIVE}"),
    "model.removed": ChangeClass(
        "major",
        f"A manifest model is gone; manifests and hosts using it break. {_BREAKING}",
    ),
    "model.field_added_optional": ChangeClass(
        "minor",
        f"A defaulted field keeps every existing manifest valid. {_ADDITIVE}",
    ),
    "model.field_added_required": ChangeClass(
        "major",
        f"A new required field fails every existing manifest. {_BREAKING}",
    ),
    "model.field_removed": ChangeClass(
        "major",
        f"extra='forbid' turns a removed field into a rejection of every manifest naming it. "
        f"{_BREAKING}",
    ),
    "model.field_type_changed": ChangeClass(
        "major",
        f"A retyped field changes what validates; that is a schema break. {_BREAKING}",
    ),
    "model.field_became_required": ChangeClass(
        "major",
        f"An optional field made required fails every manifest that omitted it. {_BREAKING}",
    ),
    "model.field_became_optional": ChangeClass(
        "minor",
        f"A required field made optional keeps every existing manifest valid. {_ADDITIVE}",
    ),
    "model.extra_policy_changed": ChangeClass(
        "major",
        "extra='forbid' IS the strictness contract ('unknown authority declarations fail "
        f"explicitly'); relaxing it changes validation behavior for every host. {_BREAKING}",
    ),
    "vocabulary.added": ChangeClass("minor", f"A new closed vocabulary. {_ADDITIVE}"),
    "vocabulary.member_added": ChangeClass(
        "minor",
        f"A new closed-vocabulary name is a feature an older host negotiates rather than a "
        f"break ({_ADR} §4). {_ADDITIVE}",
    ),
    "vocabulary.removed": ChangeClass(
        "major",
        f"A closed vocabulary is gone; every manifest naming a member breaks. {_BREAKING}",
    ),
    "vocabulary.member_removed": ChangeClass(
        "major",
        f"Every manifest declaring the removed name now fails validation. {_BREAKING}",
    ),
    "schema.additional_properties_changed": ChangeClass(
        "major",
        f"The published schema's strictness is part of the contract. {_BREAKING}",
    ),
    "schema.required_added": ChangeClass(
        "major",
        f"Out-of-process validators now reject existing manifests. {_BREAKING}",
    ),
    "schema.required_removed": ChangeClass(
        "minor",
        f"Out-of-process validators accept more, never less. {_ADDITIVE}",
    ),
    "schema.field_added": ChangeClass(
        "minor", f"A new property in the published schema. {_ADDITIVE}"
    ),
    "schema.field_removed": ChangeClass(
        "major",
        f"A property gone from the published schema. {_BREAKING}",
    ),
    "schema.def_added": ChangeClass(
        "minor", f"A new $defs entry in the published schema. {_ADDITIVE}"
    ),
    "schema.def_removed": ChangeClass(
        "major",
        f"A $defs entry gone from the published schema. {_BREAKING}",
    ),
}


# ---------------------------------------------------------------------------
# live capture — reads every module attribute at call time, so monkeypatching
# the SDK in a test is seen exactly as a real edit would be
# ---------------------------------------------------------------------------


def _render_annotation(annotation: Any) -> str:
    """A stable, reviewable spelling of a field's type.

    ``str()`` of a typing object is stable within one interpreter but spells
    ``tuple[str, ...]`` as ``tuple[str, Ellipsis]``. Unknown shapes raise, so
    a new type family in the schema is a deliberate edit here, never a
    silent abbreviation.
    """
    origin = get_origin(annotation)
    if origin is Literal:
        return f"Literal[{', '.join(repr(arg) for arg in get_args(annotation))}]"
    if origin is tuple:
        args = get_args(annotation)
        if args and args[-1] is Ellipsis:
            return f"tuple[{_render_annotation(args[0])}, ...]"
        return f"tuple[{', '.join(_render_annotation(arg) for arg in args)}]"
    if isinstance(annotation, type):
        return annotation.__name__
    raise TypeError(f"unrendered annotation shape: {annotation!r}")


def _manifest_models() -> dict[str, type[BaseModel]]:
    """Every pydantic model the manifest module exports, by its exported name."""
    models: dict[str, type[BaseModel]] = {}
    for name in manifest_module.__all__:
        obj = getattr(manifest_module, name)
        if isinstance(obj, type) and issubclass(obj, BaseModel):
            models[name] = obj
    return models


def _model_shape(model: type[BaseModel]) -> dict[str, Any]:
    return {
        "extra": model.model_config.get("extra"),
        "fields": {
            name: {"type": _render_annotation(field.annotation), "required": field.is_required()}
            for name, field in model.model_fields.items()
        },
    }


def _filesystem_modes() -> list[str]:
    mode = manifest_module.FilesystemAuthority.model_fields["mode"].annotation
    if get_origin(mode) is not Literal:
        return [f"<not a closed Literal: {_render_annotation(mode)}>"]
    return sorted(get_args(mode))


def _vocabularies() -> dict[str, list[str]]:
    return {
        "CAPABILITIES": sorted(manifest_module.CAPABILITIES),
        "EFFECTS": sorted(manifest_module.EFFECTS),
        "DATA_SCOPES": sorted(manifest_module.DATA_SCOPES),
        "EXTENSION_FAMILIES": sorted(manifest_module.EXTENSION_FAMILIES),
        "OPTIONAL_FEATURES": sorted(manifest_module.OPTIONAL_FEATURES),
        "FILESYSTEM_MODES": _filesystem_modes(),
    }


def _json_schema_shape(schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "additionalProperties": schema["additionalProperties"],
        "required": sorted(schema["required"]),
        "properties": sorted(schema["properties"]),
        "$defs": sorted(schema["$defs"]),
    }


def capture_surface() -> dict[str, Any]:
    """The live public surface, in the same shape as :data:`SNAPSHOT`."""
    schema = validation_module.public_json_schema()
    return {
        "package": {
            "__all__": list(maistro_ext_sdk.__all__),
            "MANIFEST_FILENAME": validation_module.MANIFEST_FILENAME,
        },
        "contract": {
            "EXTENSION_CONTRACT_VERSION": contract_module.EXTENSION_CONTRACT_VERSION,
            "SUPPORTED_CONTRACT_MAJORS": list(contract_module.SUPPORTED_CONTRACT_MAJORS),
            "schema_id": schema["$id"],
        },
        "manifest_models": {
            name: _model_shape(model) for name, model in _manifest_models().items()
        },
        "vocabularies": _vocabularies(),
        "json_schema": _json_schema_shape(schema),
    }


# ---------------------------------------------------------------------------
# diff, classify, judge
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SurfaceChange:
    """One thing that moved between the snapshot and the live surface."""

    section: str
    subject: str
    kind: str
    before: Any
    after: Any

    @property
    def change_class(self) -> ChangeClass:
        return CHANGE_CLASSES[self.kind]


def _diff_exports(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    snap, actual = snapshot["__all__"], live["__all__"]
    out = [
        SurfaceChange("package.__all__", name, "export.added", None, name)
        for name in sorted(set(actual) - set(snap))
    ]
    out += [
        SurfaceChange("package.__all__", name, "export.removed", name, None)
        for name in sorted(set(snap) - set(actual))
    ]
    if not out and snap != actual:
        out.append(SurfaceChange("package.__all__", "*", "export.reordered", snap, actual))
    if snapshot["MANIFEST_FILENAME"] != live["MANIFEST_FILENAME"]:
        out.append(
            SurfaceChange(
                "package",
                "MANIFEST_FILENAME",
                "constant.changed",
                snapshot["MANIFEST_FILENAME"],
                live["MANIFEST_FILENAME"],
            )
        )
    return out


def _diff_contract(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    return [
        SurfaceChange("contract", key, kind, snapshot[key], live[key])
        for key, kind in (
            ("SUPPORTED_CONTRACT_MAJORS", "contract.supported_majors_changed"),
            ("schema_id", "contract.schema_id_changed"),
        )
        if snapshot[key] != live[key]
    ]


def _field_change_kind(before: dict[str, Any], after: dict[str, Any]) -> str:
    if before["type"] != after["type"]:
        return "model.field_type_changed"
    if before["required"] and not after["required"]:
        return "model.field_became_optional"
    return "model.field_became_required"


def _diff_fields(
    section: str, snapshot: dict[str, Any], live: dict[str, Any]
) -> list[SurfaceChange]:
    out: list[SurfaceChange] = []
    for name in sorted(set(live) - set(snapshot)):
        kind = (
            "model.field_added_required" if live[name]["required"] else "model.field_added_optional"
        )
        out.append(SurfaceChange(section, name, kind, None, live[name]))
    out += [
        SurfaceChange(section, name, "model.field_removed", snapshot[name], None)
        for name in sorted(set(snapshot) - set(live))
    ]
    for name in sorted(set(snapshot) & set(live)):
        before, after = snapshot[name], live[name]
        if before != after:
            out.append(
                SurfaceChange(section, name, _field_change_kind(before, after), before, after)
            )
    return out


def _diff_models(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    out: list[SurfaceChange] = []
    for name in sorted(set(snapshot) | set(live)):
        if name not in snapshot:
            out.append(SurfaceChange("manifest_models", name, "model.added", None, live[name]))
            continue
        if name not in live:
            out.append(
                SurfaceChange("manifest_models", name, "model.removed", snapshot[name], None)
            )
            continue
        before, after = snapshot[name], live[name]
        if before["extra"] != after["extra"]:
            out.append(
                SurfaceChange(
                    f"manifest_models.{name}",
                    "extra",
                    "model.extra_policy_changed",
                    before["extra"],
                    after["extra"],
                )
            )
        out += _diff_fields(f"manifest_models.{name}.fields", before["fields"], after["fields"])
    return out


def _diff_vocabularies(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    out: list[SurfaceChange] = []
    for name in sorted(set(snapshot) | set(live)):
        if name not in snapshot:
            out.append(SurfaceChange("vocabularies", name, "vocabulary.added", None, live[name]))
            continue
        if name not in live:
            out.append(
                SurfaceChange("vocabularies", name, "vocabulary.removed", snapshot[name], None)
            )
            continue
        section = f"vocabularies.{name}"
        out += [
            SurfaceChange(section, member, "vocabulary.member_added", None, member)
            for member in sorted(set(live[name]) - set(snapshot[name]))
        ]
        out += [
            SurfaceChange(section, member, "vocabulary.member_removed", member, None)
            for member in sorted(set(snapshot[name]) - set(live[name]))
        ]
    return out


def _diff_schema(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    out: list[SurfaceChange] = []
    if snapshot["additionalProperties"] != live["additionalProperties"]:
        out.append(
            SurfaceChange(
                "json_schema",
                "additionalProperties",
                "schema.additional_properties_changed",
                snapshot["additionalProperties"],
                live["additionalProperties"],
            )
        )
    for key, added, removed in (
        ("required", "schema.required_added", "schema.required_removed"),
        ("properties", "schema.field_added", "schema.field_removed"),
        ("$defs", "schema.def_added", "schema.def_removed"),
    ):
        section = f"json_schema.{key}"
        out += [
            SurfaceChange(section, name, added, None, name)
            for name in sorted(set(live[key]) - set(snapshot[key]))
        ]
        out += [
            SurfaceChange(section, name, removed, name, None)
            for name in sorted(set(snapshot[key]) - set(live[key]))
        ]
    return out


def diff_surfaces(snapshot: dict[str, Any], live: dict[str, Any]) -> list[SurfaceChange]:
    """Every way ``live`` differs from ``snapshot``, each tagged with its change class.

    The contract *version* is deliberately not a change row: it is the bump
    evidence, and :func:`judge` compares it against what the other rows
    require.
    """
    return [
        *_diff_exports(snapshot["package"], live["package"]),
        *_diff_contract(snapshot["contract"], live["contract"]),
        *_diff_models(snapshot["manifest_models"], live["manifest_models"]),
        *_diff_vocabularies(snapshot["vocabularies"], live["vocabularies"]),
        *_diff_schema(snapshot["json_schema"], live["json_schema"]),
    ]


def required_bump(changes: list[SurfaceChange]) -> Bump:
    """The bump the ADR attaches to a set of changes: breaking dominates additive."""
    if not changes:
        return "none"
    return max((change.change_class.bump for change in changes), key=_SEVERITY.__getitem__)


def version_move(before: str, after: str) -> str:
    """How the contract version moved: none | patch | minor | major | downgrade."""
    old, new = parse_contract_version(before), parse_contract_version(after)
    if new < old:
        return "downgrade"
    for part in ("major", "minor", "patch"):
        if getattr(new, part) != getattr(old, part):
            return part
    return "none"


def is_consistent(required: Bump, observed: str) -> bool:
    """Whether the observed version move is the one the surface diff requires.

    ADR-100526-9c55 §1: patch bumps change nothing (so a patch with no
    surface diff is fine, and a patch with one is not), minor bumps add,
    major bumps break. A downgrade is never fine.
    """
    if observed == "downgrade":
        return False
    if required == "none":
        return observed in ("none", "patch")
    return observed == required


@dataclass(frozen=True)
class Verdict:
    changes: list[SurfaceChange]
    required: Bump
    observed: str
    consistent: bool

    @property
    def snapshot_stale(self) -> bool:
        """Whether the snapshot must be edited: the surface moved, or the
        contract version moved without the surface (a patch) — either way the
        snapshot no longer records the SDK it ships with."""
        return bool(self.changes) or self.observed != "none"


def judge(snapshot: dict[str, Any], live: dict[str, Any]) -> Verdict:
    changes = diff_surfaces(snapshot, live)
    required = required_bump(changes)
    observed = version_move(
        snapshot["contract"]["EXTENSION_CONTRACT_VERSION"],
        live["contract"]["EXTENSION_CONTRACT_VERSION"],
    )
    return Verdict(changes, required, observed, is_consistent(required, observed))


def render_verdict(verdict: Verdict) -> str:
    lines = [
        "SDK public surface drifted from SNAPSHOT "
        "(packages/maistro-ext-sdk/tests/test_public_surface_snapshot.py)."
    ]
    for change in verdict.changes:
        lines += [
            "",
            f"  {change.kind}  [{change.section}] {change.subject}",
            f"    snapshot: {change.before!r}",
            f"    live:     {change.after!r}",
            f"    → {change.change_class.consequence}",
        ]
    if not verdict.changes:
        lines += [
            "",
            f"  No surface diff, but the contract version moved ({verdict.observed}) "
            "and SNAPSHOT still records the old one.",
        ]
    lines += [
        "",
        f"Required contract bump for this diff: {verdict.required}",
        f"Observed contract version move:      {verdict.observed}",
    ]
    if not verdict.consistent:
        lines.append(
            "  INCONSISTENT: the version move above is not the one ADR-100526-9c55 §1 "
            "attaches to this diff (additive → minor, breaking → major, patch changes nothing)."
        )
    lines += ["", UPDATE_PROCEDURE]
    return "\n".join(lines)


def assert_surface_locked(snapshot: dict[str, Any] = SNAPSHOT) -> None:
    """The lock: any drift between ``snapshot`` and the live surface fails, loudly."""
    verdict = judge(snapshot, capture_surface())
    assert not verdict.snapshot_stale, render_verdict(verdict)


# ---------------------------------------------------------------------------
# the lock
# ---------------------------------------------------------------------------


@pytest.mark.contract("boundary")
def test_snapshot_matches_live_surface() -> None:
    """Acceptance: "adding an export or manifest field without updating the
    snapshot fails the SDK suite." Everything in the snapshot's five sections
    is compared, and so is the contract version; the failure names each
    change, its consequence, and the update path."""
    assert_surface_locked()


def test_snapshot_is_internally_consistent() -> None:
    """A snapshot that could not describe a real SDK would lock nothing."""
    exports = SNAPSHOT["package"]["__all__"]
    # Grouped by kind (constants, classes, functions) rather than plain-sorted —
    # the snapshot records the package's own order, and the diff reads it as a list.
    assert len(exports) == len(set(exports)), "snapshot __all__ has duplicates"
    for name in exports:
        assert hasattr(maistro_ext_sdk, name), f"snapshot names a non-existent export {name!r}"
    version = SNAPSHOT["contract"]["EXTENSION_CONTRACT_VERSION"]
    parsed = parse_contract_version(version)
    assert parsed.major in SNAPSHOT["contract"]["SUPPORTED_CONTRACT_MAJORS"]
    assert SNAPSHOT["contract"]["schema_id"].endswith(f"extension-manifest-v{parsed.major}.json")
    for name, model in SNAPSHOT["manifest_models"].items():
        assert model["extra"] == "forbid", f"{name}: the manifest contract is strict"
        assert model["fields"], f"{name}: a model with no fields is a snapshot mistake"
    for name, members in SNAPSHOT["vocabularies"].items():
        assert members == sorted(set(members)), f"{name} must be sorted and unique"
    manifest_fields = SNAPSHOT["manifest_models"]["ExtensionManifest"]["fields"]
    assert set(SNAPSHOT["json_schema"]["properties"]) == set(manifest_fields)
    assert set(SNAPSHOT["json_schema"]["required"]) == {
        name for name, field in manifest_fields.items() if field["required"]
    }


@pytest.mark.contract("boundary")
def test_shipped_example_keeps_validating_against_the_locked_surface(example_dir: Path) -> None:
    """Acceptance: "the shipped example keeps validating (no accidental schema
    break)." The example is checked against the *snapshot*, not the live
    model, so a snapshot edit that drifted from what the example exercises
    fails here too: the public entry point, the locked field sets and
    vocabularies, the locked contract version, and the public JSON Schema
    out of process."""
    validated = validate_extension_dir(example_dir)
    data = json.loads((example_dir / MANIFEST_FILENAME).read_text(encoding="utf-8"))

    fields = SNAPSHOT["manifest_models"]["ExtensionManifest"]["fields"]
    assert set(data) <= set(fields), sorted(set(data) - set(fields))
    assert {name for name, field in fields.items() if field["required"]} <= set(data)
    for key, model in (
        ("entrypoint", "EntrypointMetadata"),
        ("data", "DataAuthority"),
        ("network", "NetworkAuthority"),
        ("filesystem", "FilesystemAuthority"),
    ):
        if key in data:
            locked = SNAPSHOT["manifest_models"][model]["fields"]
            assert set(data[key]) <= set(locked), (key, sorted(set(data[key]) - set(locked)))

    vocab = SNAPSHOT["vocabularies"]
    assert data["family"] in vocab["EXTENSION_FAMILIES"]
    assert set(data["capabilities"]) <= set(vocab["CAPABILITIES"])
    assert set(data["effects"]) <= set(vocab["EFFECTS"])
    assert set(data.get("data", {}).get("scopes", ())) <= set(vocab["DATA_SCOPES"])
    assert set(data.get("optional_features", ())) <= set(vocab["OPTIONAL_FEATURES"])
    assert data.get("filesystem", {}).get("mode", "read") in vocab["FILESYSTEM_MODES"]

    assert validated.manifest.targets_contract(
        SNAPSHOT["contract"]["EXTENSION_CONTRACT_VERSION"]
    ), "the example's declared range no longer covers the locked contract version"
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.validate(data, public_json_schema())


# ---------------------------------------------------------------------------
# the consequence table — every class names its bump per ADR-100526-9c55
# ---------------------------------------------------------------------------


def test_each_change_class_names_its_contract_consequence() -> None:
    """Acceptance: "the snapshot test names the contract-version consequence
    of each class of change (additive → minor; breaking → major) per
    ADR-100526-9c55." The expected bump is read off each kind's own name, so
    a row edited to soften a break ('export.removed → minor') fails here."""
    breaking_tokens = ("removed", "changed", "became_required", "added_required", "required_added")
    additive_tokens = ("added", "became_optional", "required_removed")
    for kind, row in CHANGE_CLASSES.items():
        assert row.bump in _SEVERITY, kind
        assert "ADR-100526-9c55" in row.consequence, kind
        # A loosened constraint (optional-ized field, dropped required entry)
        # keeps every existing manifest valid, so it is additive even though
        # its name says "removed"/"optional"; read that before "removed".
        loosening = kind.endswith(("became_optional", "required_removed"))
        breaking = not loosening and any(token in kind for token in breaking_tokens)
        additive = loosening or (not breaking and any(token in kind for token in additive_tokens))
        if kind == "export.reordered":
            assert row.bump == "none", kind
            continue
        if breaking:
            assert row.bump == "major", kind
            assert "MAJOR" in row.consequence and "SUPPORTED_CONTRACT_MAJORS" in row.consequence
            assert "#3016" in row.consequence, kind
        else:
            assert additive and row.bump == "minor", kind
            assert "MINOR" in row.consequence, kind


def _stale_snapshot() -> dict[str, Any]:
    """SNAPSHOT as if nobody had updated it across one of every change class.

    Each mutation is chosen so that, against the real surface, it emits its
    class exactly once: the snapshot either predates (lacks) or outlives
    (still names) one thing per class.
    """
    stale = copy.deepcopy(SNAPSHOT)
    package = stale["package"]
    package["__all__"].remove("contract_version")  # live: export.added
    package["__all__"].append("ghost_export")  # live: export.removed
    package["MANIFEST_FILENAME"] = "plugin.yaml"  # constant.changed
    stale["contract"]["SUPPORTED_CONTRACT_MAJORS"] = [1, 2]
    stale["contract"]["schema_id"] += "x"
    models = stale["manifest_models"]
    models["GhostModel"] = {"extra": "forbid", "fields": {}}  # model.removed
    del models["DependencyRef"]  # model.added
    manifest = models["ExtensionManifest"]
    manifest["extra"] = "allow"
    fields = manifest["fields"]
    fields["ghost_field"] = {"type": "str", "required": False}  # model.field_removed
    del fields["description"]  # model.field_added_optional
    del fields["publisher"]  # model.field_added_required
    fields["title"]["type"] = "int"
    fields["id"]["required"] = False  # model.field_became_required
    fields["effects"]["required"] = True  # model.field_became_optional
    vocab = stale["vocabularies"]
    vocab["GHOST_VOCAB"] = ["a"]  # vocabulary.removed
    del vocab["EFFECTS"]  # vocabulary.added
    vocab["CAPABILITIES"].remove("agent.read")  # vocabulary.member_added
    vocab["CAPABILITIES"].append("ghost.capability")  # vocabulary.member_removed
    schema = stale["json_schema"]
    schema["additionalProperties"] = True
    schema["required"].remove("title")  # schema.required_added
    schema["required"].append("ghost_required")  # schema.required_removed
    schema["properties"].remove("network")  # schema.field_added
    schema["properties"].append("ghost_property")  # schema.field_removed
    schema["$defs"].remove("DataAuthority")  # schema.def_added
    schema["$defs"].append("GhostDef")  # schema.def_removed
    return stale


def test_every_change_class_is_reachable_by_the_diff() -> None:
    """The table and the diff agree on the vocabulary: a maximal drift emits
    every class exactly once (reorder needs its own case), so no row is dead
    prose and no emitted kind is unclassified — an unclassified kind would
    surface as a KeyError in CI, not as a review message.

    Hermetic on purpose: the stale snapshot is diffed against the recorded
    surface, not the live SDK, so a real drift is reported by the lock test
    alone and this test keeps testing the diff."""
    recorded = copy.deepcopy(SNAPSHOT)
    kinds = sorted(change.kind for change in diff_surfaces(_stale_snapshot(), recorded))
    expected = set(CHANGE_CLASSES) - {"export.reordered"}
    assert expected == set(kinds), sorted(expected ^ set(kinds))
    assert len(kinds) == len(set(kinds)), [k for k in kinds if kinds.count(k) > 1]
    reordered = copy.deepcopy(SNAPSHOT)
    reordered["package"]["__all__"] = list(reversed(reordered["package"]["__all__"]))
    assert [change.kind for change in diff_surfaces(reordered, recorded)] == ["export.reordered"]


def test_maximal_drift_requires_a_major_bump_and_a_minor_one_is_inconsistent() -> None:
    """The SDK moved on every axis and its version went 1.0.0 → 1.1.0 while
    the snapshot stayed put: the diff is breaking, so the ADR requires a
    major, and the lock says so instead of merely asking for a snapshot edit."""
    drifted = copy.deepcopy(SNAPSHOT)
    drifted["contract"]["EXTENSION_CONTRACT_VERSION"] = "1.1.0"
    verdict = judge(_stale_snapshot(), drifted)
    assert verdict.required == "major"
    assert verdict.observed == "minor"
    assert not verdict.consistent
    assert verdict.snapshot_stale
    rendered = render_verdict(verdict)
    assert "INCONSISTENT" in rendered
    assert all(change.kind in rendered for change in verdict.changes)  # one row each
    assert rendered.count("  snapshot: ") == len(verdict.changes)


# Each mutation below is applied to a COPY OF THE SNAPSHOT while the live SDK
# stays real: deleting from the copy is what the live SDK having ADDED looks
# like from a stale snapshot, and appending to the copy is what the live SDK
# having REMOVED something looks like.


def _manifest_fields_of(snapshot: dict[str, Any]) -> dict[str, Any]:
    return snapshot["manifest_models"]["ExtensionManifest"]["fields"]


def _live_added_export(snapshot: dict[str, Any]) -> None:
    snapshot["package"]["__all__"].remove("contract_version")


def _live_lost_export(snapshot: dict[str, Any]) -> None:
    snapshot["package"]["__all__"].append("ghost_export")


def _live_gained_optional_field(snapshot: dict[str, Any]) -> None:
    del _manifest_fields_of(snapshot)["description"]


def _live_gained_required_field(snapshot: dict[str, Any]) -> None:
    del _manifest_fields_of(snapshot)["publisher"]


def _live_gained_member(snapshot: dict[str, Any]) -> None:
    snapshot["vocabularies"]["CAPABILITIES"].remove("agent.read")


def _live_lost_member(snapshot: dict[str, Any]) -> None:
    snapshot["vocabularies"]["CAPABILITIES"].append("ghost.capability")


def _live_relaxed_extra(snapshot: dict[str, Any]) -> None:
    snapshot["manifest_models"]["ExtensionManifest"]["extra"] = "allow"


def _live_opened_schema(snapshot: dict[str, Any]) -> None:
    snapshot["json_schema"]["additionalProperties"] = True


def _nothing_moved(snapshot: dict[str, Any]) -> None:
    return None


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (_nothing_moved, "none"),
        (_live_added_export, "minor"),
        (_live_gained_optional_field, "minor"),
        (_live_gained_member, "minor"),
        (_live_lost_export, "major"),
        (_live_gained_required_field, "major"),
        (_live_lost_member, "major"),
        (_live_relaxed_extra, "major"),
        (_live_opened_schema, "major"),
    ],
)
def test_classify_additive_vs_breaking(
    mutate: Callable[[dict[str, Any]], None], expected: Bump
) -> None:
    """One change at a time: additive → minor, breaking → major, nothing → none.

    Hermetic: the mutated copy is diffed against the recorded surface."""
    surface = copy.deepcopy(SNAPSHOT)
    mutate(surface)
    changes = diff_surfaces(surface, copy.deepcopy(SNAPSHOT))
    if expected == "none":
        assert changes == []
    else:
        assert required_bump(changes) == expected
    assert required_bump([]) == "none"


def test_version_move_and_consistency_follow_the_adr() -> None:
    assert version_move("1.0.0", "1.0.0") == "none"
    assert version_move("1.0.0", "1.0.1") == "patch"
    assert version_move("1.0.0", "1.1.0") == "minor"
    assert version_move("1.0.0", "2.0.0") == "major"
    assert version_move("1.1.0", "1.0.0") == "downgrade"
    # additive → minor; breaking → major; patch changes nothing; never downgrade
    assert is_consistent("none", "none") and is_consistent("none", "patch")
    assert not is_consistent("none", "minor") and not is_consistent("none", "major")
    assert is_consistent("minor", "minor")
    assert not is_consistent("minor", "major") and not is_consistent("minor", "patch")
    assert is_consistent("major", "major")
    assert not is_consistent("major", "minor") and not is_consistent("major", "patch")
    assert not is_consistent("none", "downgrade")
    assert not is_consistent("major", "downgrade")


# ---------------------------------------------------------------------------
# the lock, executed: a drifted SDK fails the suite with the named consequence
# ---------------------------------------------------------------------------
def _lock_failure_message(mutate: Callable[[pytest.MonkeyPatch], None]) -> str:
    """Record the live surface, drift the SDK via ``mutate``, return the lock's message.

    Recording first keeps each case hermetic: only the simulated drift is
    reported, never a real one — a real drift is the lock test's failure to
    report, and one failure with one cause is the point of this section.
    """
    patch = pytest.MonkeyPatch()
    recorded = capture_surface()
    try:
        mutate(patch)
        with pytest.raises(AssertionError) as excinfo:
            assert_surface_locked(recorded)
        return str(excinfo.value)
    finally:
        patch.undo()


def test_an_added_export_fails_the_lock_as_a_minor_bump() -> None:
    """Acceptance, executed: an export added to ``__all__`` without a
    snapshot edit fails, and the failure names the additive → minor
    consequence, the missing bump, and the update path."""

    def add_export(patch: pytest.MonkeyPatch) -> None:
        patch.setattr(maistro_ext_sdk, "__all__", [*maistro_ext_sdk.__all__, "new_helper"])

    message = _lock_failure_message(add_export)
    assert "export.added  [package.__all__] new_helper" in message
    assert "Additive → MINOR bump: ADR-100526-9c55" in message
    assert "Required contract bump for this diff: minor" in message
    assert "Observed contract version move:      none" in message
    assert "INCONSISTENT" in message  # an additive change shipped without its bump
    assert "edit SNAPSHOT" in message


def test_a_removed_export_fails_the_lock_as_a_major_bump() -> None:
    def remove_export(patch: pytest.MonkeyPatch) -> None:
        remaining = [n for n in maistro_ext_sdk.__all__ if n != "contract_version"]
        patch.setattr(maistro_ext_sdk, "__all__", remaining)

    message = _lock_failure_message(remove_export)
    assert "export.removed  [package.__all__] contract_version" in message
    assert "Breaking → MAJOR bump: ADR-100526-9c55" in message
    assert "SUPPORTED_CONTRACT_MAJORS" in message and "#3016" in message
    assert "Required contract bump for this diff: major" in message


def test_a_breaking_change_with_only_a_minor_bump_is_called_inconsistent() -> None:
    """The reviewer's other mistake: the bump happened but is smaller than the
    change class requires. The lock names the mismatch rather than just
    asking for a snapshot edit."""

    def remove_export_and_bump_minor(patch: pytest.MonkeyPatch) -> None:
        remaining = [n for n in maistro_ext_sdk.__all__ if n != "contract_version"]
        patch.setattr(maistro_ext_sdk, "__all__", remaining)
        patch.setattr(contract_module, "EXTENSION_CONTRACT_VERSION", "1.1.0")

    message = _lock_failure_message(remove_export_and_bump_minor)
    assert "Required contract bump for this diff: major" in message
    assert "Observed contract version move:      minor" in message
    assert "INCONSISTENT" in message


class _WithOptionalField(ExtensionManifest):
    brand_new: str = "x"


class _WithRequiredField(ExtensionManifest):
    brand_new: str


class _Retyped(ExtensionManifest):
    title: int


@pytest.mark.parametrize(
    ("replacement", "kind", "subject", "bump"),
    [
        (_WithOptionalField, "model.field_added_optional", "brand_new", "minor"),
        (_WithRequiredField, "model.field_added_required", "brand_new", "major"),
        (_Retyped, "model.field_type_changed", "title", "major"),
    ],
    ids=["optional-field", "required-field", "retyped-field"],
)
def test_a_manifest_field_change_fails_the_lock_with_its_class(
    replacement: type[ExtensionManifest], kind: str, subject: str, bump: Bump
) -> None:
    """Acceptance, executed: a manifest field added (or retyped) without a
    snapshot edit fails; an optional addition is minor, a required one or a
    retype is major. The published-schema section is bound at import time in
    validation.py and so lags the monkeypatched model — the model section
    alone carries the verdict here, which is also why the lock reads both."""

    def replace_model(patch: pytest.MonkeyPatch) -> None:
        patch.setattr(manifest_module, "ExtensionManifest", replacement)

    message = _lock_failure_message(replace_model)
    assert f"{kind}  [manifest_models.ExtensionManifest.fields] {subject}" in message
    assert f"Required contract bump for this diff: {bump}" in message


def test_a_bumped_contract_version_alone_fails_until_the_snapshot_records_it() -> None:
    """A bump with no surface change is a patch by the ADR; it still fails the
    lock until the snapshot records the new version, and the failure carries
    no INCONSISTENT line because nothing else moved."""

    def bump_patch(patch: pytest.MonkeyPatch) -> None:
        patch.setattr(contract_module, "EXTENSION_CONTRACT_VERSION", "1.0.1")

    message = _lock_failure_message(bump_patch)
    assert "No surface diff, but the contract version moved (patch)" in message
    assert "Required contract bump for this diff: none" in message
    assert "Observed contract version move:      patch" in message
    assert "INCONSISTENT" not in message


def test_a_reorder_is_reported_as_cosmetic_but_still_fails_until_recorded() -> None:
    def swap_first_two(patch: pytest.MonkeyPatch) -> None:
        exports = list(maistro_ext_sdk.__all__)
        patch.setattr(maistro_ext_sdk, "__all__", [exports[1], exports[0], *exports[2:]])

    message = _lock_failure_message(swap_first_two)
    assert "export.reordered" in message and "Cosmetic" in message
    assert "Required contract bump for this diff: none" in message
    assert "INCONSISTENT" not in message
