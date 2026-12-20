"""Model pack manifest schema (SPEC-121526-2cb5)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, field_validator


class PackTrust(StrEnum):
    VERIFIED = "verified"
    INFERRED = "inferred"


class ModelPackManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    extends: str | None = None
    worker: str | None = None
    trust: PackTrust
    tools_allow: list[str] | None = None
    sections: dict[str, str]

    @field_validator("id")
    @classmethod
    def _id_non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("pack id must be non-empty")
        return value


MAX_EXTENDS_DEPTH = 3


def validate_pack_chain(manifests: dict[str, ModelPackManifest]) -> None:
    """Reject unknown parents, cycles, and depth > MAX_EXTENDS_DEPTH."""

    def depth(pack_id: str, seen: frozenset[str]) -> int:
        if pack_id in seen:
            raise ValueError(f"pack inheritance cycle at {pack_id}")
        manifest = manifests.get(pack_id)
        if manifest is None:
            raise ValueError(f"unknown pack {pack_id!r}")
        if manifest.extends is None:
            return 1
        return 1 + depth(manifest.extends, seen | {pack_id})

    for pack_id in manifests:
        if depth(pack_id, frozenset()) > MAX_EXTENDS_DEPTH:
            raise ValueError(f"pack {pack_id!r} exceeds extends depth {MAX_EXTENDS_DEPTH}")
