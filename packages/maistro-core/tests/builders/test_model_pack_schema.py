"""Behavioral tests for Builders model packs (SPEC-121526-2cb5)."""

from __future__ import annotations

import pytest

from maistro.builders.packs.compile import compile_pack
from maistro.builders.packs.policy import tool_allowed_by_pack, tool_permitted_for_profile
from maistro.builders.packs.schema import ModelPackManifest, PackTrust, validate_pack_chain
from maistro.builders.tool_dispatch import BuildersTurnContext, gate_tool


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


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_a_verified_pack_with_an_explicit_allowlist_loses_every_other_tool() -> None:
    profile = compile_pack(_manifest(tools_allow=["read_file"]), files={"prompt.md": "prompt"})
    assert profile.tools_allow == frozenset({"read_file"})
    assert tool_permitted_for_profile(profile, "read_file", autonomy="auto") is True
    for denied in ("write_file", "edit_file", "run_command", "search"):
        assert tool_permitted_for_profile(profile, denied, autonomy="auto") is False
        assert tool_permitted_for_profile(profile, denied, autonomy="supervised") is False
    assert tool_allowed_by_pack(profile, "write_file") is False


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_an_empty_allowlist_allows_no_tool_and_no_allowlist_restricts_nothing() -> None:
    none_allowed = compile_pack(_manifest(tools_allow=[]), files={"prompt.md": "prompt"})
    assert none_allowed.tools_allow == frozenset()
    assert tool_permitted_for_profile(none_allowed, "read_file") is False
    unrestricted = compile_pack(_manifest(), files={"prompt.md": "prompt"})
    assert unrestricted.tools_allow is None
    assert tool_permitted_for_profile(unrestricted, "run_command") is True


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_an_allowlist_only_narrows_an_inferred_pack_never_widens_it() -> None:
    profile = compile_pack(
        _manifest(trust=PackTrust.INFERRED, tools_allow=["read_file", "write_file"]),
        files={"prompt.md": "prompt"},
    )
    assert tool_permitted_for_profile(profile, "read_file", autonomy="auto") is True
    # Listed, but still a mutating tool from an inferred pack under auto autonomy.
    assert tool_permitted_for_profile(profile, "write_file", autonomy="auto") is False
    assert tool_permitted_for_profile(profile, "write_file", autonomy="supervised") is True
    # Not listed: refused whatever the autonomy.
    assert tool_permitted_for_profile(profile, "run_command", autonomy="supervised") is False


@pytest.mark.ac("SPEC-121526-2cb5/AC-4")
def test_the_dispatch_gate_names_the_allowlist_when_it_refuses_a_tool() -> None:
    profile = compile_pack(_manifest(tools_allow=["read_file"]), files={"prompt.md": "prompt"})
    ctx = BuildersTurnContext(profile=profile, autonomy="auto")
    assert gate_tool("read_file", ctx) is None
    refused = gate_tool("run_command", ctx)
    assert refused is not None
    assert "does not allow run_command" in refused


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
