"""Behavioral tests for Builders model packs (SPEC-121526-2cb5)."""

from __future__ import annotations

import pytest

from maistro.builders.packs.compile import compile_pack
from maistro.builders.packs.policy import tool_permitted_for_profile
from maistro.builders.packs.schema import ModelPackManifest, PackTrust, validate_pack_chain


def _manifest(**kwargs: object) -> ModelPackManifest:
    base = {
        "id": "test-pack",
        "trust": PackTrust.VERIFIED,
        "sections": {"main": "prompt.md"},
    }
    base.update(kwargs)
    return ModelPackManifest.model_validate(base)


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_inferred_pack_blocks_mutating_tool_in_auto_autonomy() -> None:
    profile = compile_pack(
        _manifest(id="infer", trust=PackTrust.INFERRED),
        files={"prompt.md": "prompt"},
    )
    assert tool_permitted_for_profile(profile, "read_file", autonomy="auto") is True
    assert tool_permitted_for_profile(profile, "write_file", autonomy="auto") is False
    assert tool_permitted_for_profile(profile, "write_file", autonomy="supervised") is True


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_verified_pack_allows_mutating_tools_in_auto() -> None:
    profile = compile_pack(_manifest(), files={"prompt.md": "prompt"})
    assert tool_permitted_for_profile(profile, "write_file", autonomy="auto") is True


@pytest.mark.ac("SPEC-121526-2cb5/AC-5")
def test_cache_key_changes_when_section_body_changes() -> None:
    manifest = _manifest()
    first = compile_pack(manifest, files={"prompt.md": "alpha"})
    second = compile_pack(manifest, files={"prompt.md": "beta"})
    assert first.cache_key != second.cache_key


@pytest.mark.ac("SPEC-121526-2cb5/AC-5")
def test_cache_key_stable_when_content_unchanged() -> None:
    manifest = _manifest()
    a = compile_pack(manifest, files={"prompt.md": "same"})
    b = compile_pack(manifest, files={"prompt.md": "same"})
    assert a.cache_key == b.cache_key


@pytest.mark.ac("SPEC-121526-2cb5/AC-6")
def test_pack_chain_rejects_depth_beyond_three() -> None:
    manifests = {
        "d": ModelPackManifest.model_validate(
            {"id": "d", "extends": "c", "trust": "verified", "sections": {"m": "d.md"}}
        ),
        "c": ModelPackManifest.model_validate(
            {"id": "c", "extends": "b", "trust": "verified", "sections": {"m": "c.md"}}
        ),
        "b": ModelPackManifest.model_validate(
            {"id": "b", "extends": "a", "trust": "verified", "sections": {"m": "b.md"}}
        ),
        "a": ModelPackManifest.model_validate(
            {"id": "a", "extends": "root", "trust": "verified", "sections": {"m": "a.md"}}
        ),
        "root": ModelPackManifest.model_validate(
            {"id": "root", "trust": "verified", "sections": {"m": "root.md"}}
        ),
    }
    with pytest.raises(ValueError, match="exceeds extends depth"):
        validate_pack_chain(manifests)


@pytest.mark.ac("SPEC-121526-2cb5/AC-6")
def test_pack_chain_rejects_cycle() -> None:
    manifests = {
        "a": ModelPackManifest.model_validate(
            {"id": "a", "extends": "b", "trust": "verified", "sections": {"m": "a.md"}}
        ),
        "b": ModelPackManifest.model_validate(
            {"id": "b", "extends": "a", "trust": "verified", "sections": {"m": "b.md"}}
        ),
    }
    with pytest.raises(ValueError, match="cycle"):
        validate_pack_chain(manifests)
