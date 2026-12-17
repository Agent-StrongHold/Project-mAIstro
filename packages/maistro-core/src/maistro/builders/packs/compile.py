"""Pack compiler — content-addressed AdapterProfile (SPEC-121526-2cb5)."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from maistro.builders.packs.schema import ModelPackManifest, PackTrust


@dataclass(frozen=True)
class AdapterProfile:
    pack_id: str
    cache_key: str
    trust: PackTrust
    wire: dict[str, Any]
    system_prompt_resolved: str
    #: The manifest's explicit tool allowlist. ``None`` means the pack declares
    #: none; an empty set means it allows no tool at all.
    tools_allow: frozenset[str] | None = None


def pack_dir_from_manifest(
    manifest: ModelPackManifest,
    files: dict[str, str],
) -> dict[str, Any]:
    return {"yaml": manifest.model_dump(mode="json"), "files": files}


def compile_pack(
    manifest: ModelPackManifest,
    *,
    files: dict[str, str],
    harness_version: str = "builders-v1",
) -> AdapterProfile:
    """Compile manifest + section bodies into a profile and cache key."""
    parts: list[str] = [json.dumps(manifest.model_dump(mode="json"), sort_keys=True)]
    for name in sorted(manifest.sections):
        rel = manifest.sections[name]
        body = files.get(rel, "")
        parts.append(f"{name}:{body}")
    parts.append(harness_version)
    digest = hashlib.sha256("\n".join(parts).encode()).hexdigest()
    cache_key = f"pack-v1:{digest[:32]}"
    # Resolve prompts from section files in stable order.
    prompt_chunks = [
        files.get(manifest.sections[key], "") for key in sorted(manifest.sections.keys())
    ]
    system_prompt = "\n\n".join(chunk for chunk in prompt_chunks if chunk)
    return AdapterProfile(
        pack_id=manifest.id,
        cache_key=cache_key,
        trust=manifest.trust,
        wire={"harness_version": harness_version},
        system_prompt_resolved=system_prompt,
        tools_allow=(frozenset(manifest.tools_allow) if manifest.tools_allow is not None else None),
    )


def load_pack_from_directory(pack_root: Path) -> tuple[ModelPackManifest, dict[str, str]]:
    import yaml

    yaml_path = pack_root / "pack.yaml"
    data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    manifest = ModelPackManifest.model_validate(data)
    files: dict[str, str] = {}
    for rel in manifest.sections.values():
        files[rel] = (pack_root / rel).read_text(encoding="utf-8")
    return manifest, files
