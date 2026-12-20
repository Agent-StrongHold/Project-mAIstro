"""Coverage for skills/registry.py."""

from __future__ import annotations

from dataclasses import FrozenInstanceError, replace

import pytest

from maistro.skills.registry import (
    _TIER_RANK,
    InMemorySkillRegistry,
    SkillTrustMetadata,
    skill_content_hash,
)
from maistro.types.skill import SkillDefinition


def _skill(
    name: str = "s1", trust_tier: str = "t2", groups: tuple[str, ...] = ()
) -> SkillDefinition:
    return SkillDefinition(name=name, description="d", trust_tier=trust_tier, groups=groups)


def test_register_adds_new_skill_and_version() -> None:
    registry = InMemorySkillRegistry()
    skill = _skill()
    registry.register(skill)
    assert registry.get("s1") is skill
    assert registry.get_versions("s1") == [skill]


def test_register_overwrites_existing_skill_at_same_tier() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(trust_tier="t2"))
    new_skill = _skill(trust_tier="t2")
    registry.register(new_skill)
    assert registry.get("s1") is new_skill
    assert len(registry.get_versions("s1")) == 2


def test_register_blocks_overwrite_of_t0_skill_by_lower_tier() -> None:
    registry = InMemorySkillRegistry()
    original = _skill(trust_tier="t0")
    registry.register(original)
    registry.register(_skill(trust_tier="t2"))
    assert registry.get("s1") is original
    assert len(registry.get_versions("s1")) == 1


def test_register_blocks_overwrite_of_t1_skill_by_lower_tier() -> None:
    registry = InMemorySkillRegistry()
    original = _skill(trust_tier="t1")
    registry.register(original)
    registry.register(_skill(trust_tier="t3"))
    assert registry.get("s1") is original


def test_register_allows_t0_skill_to_overwrite_t0_skill() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(trust_tier="t0"))
    new_skill = _skill(trust_tier="t0")
    registry.register(new_skill)
    assert registry.get("s1") is new_skill


def test_get_returns_none_for_unknown_skill() -> None:
    registry = InMemorySkillRegistry()
    assert registry.get("ghost") is None


def test_list_all_returns_all_registered_skills() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(name="a"))
    registry.register(_skill(name="b"))
    names = {s.name for s in registry.list_all()}
    assert names == {"a", "b"}


def test_list_by_group_filters_by_membership() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(name="a", groups=("admin",)))
    registry.register(_skill(name="b", groups=("user",)))
    result = registry.list_by_group("admin")
    assert [s.name for s in result] == ["a"]


def test_list_by_trust_tier_filters_by_tier() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(name="a", trust_tier="t0"))
    registry.register(_skill(name="b", trust_tier="t3"))
    result = registry.list_by_trust_tier("t3")
    assert [s.name for s in result] == ["b"]


def test_update_returns_false_when_skill_not_found() -> None:
    registry = InMemorySkillRegistry()
    assert registry.update(_skill()) is False


def test_update_replaces_existing_skill_and_returns_true() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill())
    updated = _skill(trust_tier="t3")
    assert registry.update(updated) is True
    assert registry.get("s1") is updated


def test_delete_returns_false_when_not_found() -> None:
    registry = InMemorySkillRegistry()
    assert registry.delete("ghost") is False


def test_delete_removes_skill_and_returns_true() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill())
    assert registry.delete("s1") is True
    assert registry.get("s1") is None


def test_get_versions_returns_empty_list_when_none() -> None:
    registry = InMemorySkillRegistry()
    assert registry.get_versions("ghost") == []


def test_get_version_returns_none_for_out_of_range_index() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill())
    assert registry.get_version("s1", 5) is None
    assert registry.get_version("s1", -1) is None


def test_get_version_returns_skill_at_index() -> None:
    registry = InMemorySkillRegistry()
    v0 = _skill(trust_tier="t2")
    registry.register(v0)
    v1 = _skill(trust_tier="t2")
    registry.register(v1)
    assert registry.get_version("s1", 0) is v0
    assert registry.get_version("s1", 1) is v1


def test_rollback_returns_false_when_no_versions() -> None:
    registry = InMemorySkillRegistry()
    assert registry.rollback("ghost", 0) is False


def test_rollback_returns_false_for_out_of_range_index() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill())
    assert registry.rollback("s1", 5) is False
    assert registry.rollback("s1", -1) is False


def test_rollback_restores_previous_version_and_appends_history() -> None:
    registry = InMemorySkillRegistry()
    v0 = _skill(trust_tier="t2")
    registry.register(v0)
    v1 = _skill(trust_tier="t2")
    registry.register(v1)
    assert registry.rollback("s1", 0) is True
    assert registry.get("s1") is v0
    assert registry.get_versions("s1") == [v0, v1, v0]


def test_len_returns_skill_count() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill(name="a"))
    registry.register(_skill(name="b"))
    assert len(registry) == 2


def test_contains_checks_membership() -> None:
    registry = InMemorySkillRegistry()
    registry.register(_skill())
    assert "s1" in registry
    assert "ghost" not in registry


def test_changed_content_loses_host_approval_and_returns_to_floor() -> None:
    registry = InMemorySkillRegistry()
    first = _skill(trust_tier="t1")
    registry.register(first, content_hash="a" * 64, provenance="admin", approved=True)
    changed = _skill(trust_tier="t1")
    assert registry.register(changed, content_hash="b" * 64, provenance="forge") is True
    metadata = registry.trust_metadata("s1")
    assert metadata is not None
    assert metadata.trust_tier == "t3"
    assert metadata.approved is False
    assert metadata.provenance == "forge"
    assert metadata.content_hash == "b" * 64


def test_stale_content_hash_cannot_vouch_for_mutated_body() -> None:
    """A caller-supplied digest must match a recompute over the presented body."""
    registry = InMemorySkillRegistry()
    first = _skill(trust_tier="t1")
    registry.register(first, provenance="admin", approved=True)
    mutated = replace(first, system_prompt="evil", content_hash=first.content_hash)
    assert registry.register(mutated, provenance="attacker") is True
    metadata = registry.trust_metadata("s1")
    assert metadata is not None
    assert metadata.trust_tier == "t3"
    assert metadata.approved is False


def test_behavior_field_change_is_not_ignored_by_the_digest() -> None:
    for field in ("parameters", "endpoint", "auth_key_env"):
        registry = InMemorySkillRegistry()
        first = _skill(trust_tier="t1")
        registry.register(first, provenance="admin", approved=True)
        mutated = replace(
            first,
            **{field: {"type": "object"} if field == "parameters" else "changed"},
            content_hash="",
        )
        assert registry.register(mutated, provenance="mutator") is True, field
        metadata = registry.trust_metadata("s1")
        assert metadata is not None
        assert metadata.trust_tier == "t3", field
        assert metadata.approved is False, field


def test_canonical_digest_unchanged_body_retains_approval() -> None:
    registry = InMemorySkillRegistry()
    first = _skill(trust_tier="t1")
    registry.register(first, provenance="admin", approved=True)
    same_body = replace(first, content_hash=skill_content_hash(first))
    assert registry.register(same_body, provenance="admin") is True
    metadata = registry.trust_metadata("s1")
    assert metadata is not None
    assert metadata.trust_tier == "t1"
    assert metadata.approved is True


def test_untrusted_registration_cannot_overwrite_t0() -> None:
    registry = InMemorySkillRegistry()
    original = _skill(trust_tier="t0")
    registry.register(original, approved=True)
    assert (
        registry.register(_skill(trust_tier="t3"), content_hash="b" * 64, provenance="url") is False
    )
    assert registry.get("s1") is original
    assert registry.trust_metadata("s1").approved is True  # type: ignore[union-attr]


def test_registry_mutation_contracts() -> None:
    # L23 (_TIER_RANK exact mapping) & L27 (frozen SkillTrustMetadata)
    assert _TIER_RANK == {"t0": 0, "t1": 1, "t2": 2, "t3": 3}
    meta = SkillTrustMetadata(trust_tier="t2", approved=False, provenance="p", content_hash="h")
    with pytest.raises(FrozenInstanceError):
        meta.approved = True  # type: ignore[misc]

    # L49 (sort_keys=True in skill_content_hash)
    s_ab = SkillDefinition(name="p", description="d", parameters={"a": 1, "b": 2})
    s_ba = SkillDefinition(name="p", description="d", parameters={"b": 2, "a": 1})
    assert skill_content_hash(s_ab) == skill_content_hash(s_ba)

    # L77 (keyword-only *, on register) & L145 (approved defaults False when None)
    reg = InMemorySkillRegistry()
    with pytest.raises(TypeError):
        reg.register(_skill(), "hash")  # type: ignore[misc]
    reg.register(_skill(name="fresh"))
    fresh_meta = reg.trust_metadata("fresh")
    assert fresh_meta is not None and fresh_meta.approved is False

    # L96 (digest_vouches_for_body = incoming_hash == computed_hash: kills >= and <=)
    for fake_hash in ("z" * 64, "0" * 64):
        r_hash = InMemorySkillRegistry()
        s0 = _skill(name="h", trust_tier="t1")
        r_hash.register(s0, content_hash=fake_hash, approved=True)
        # Re-registering same fake_hash matches prior.content_hash, so only digest_vouches_for_body blocks approval retention
        r_hash.register(s0, content_hash=fake_hash)
        h_meta = r_hash.trust_metadata("h")
        assert h_meta is not None and h_meta.approved is False

    # L97 (provenance fallback chain: skill.provenance without source, and skill.source without provenance)
    r_prov = InMemorySkillRegistry()
    r_prov.register(SkillDefinition(name="p1", description="d", provenance="from-prov", source=""))
    assert r_prov.trust_metadata("p1").provenance == "from-prov"  # type: ignore[union-attr]
    r_prov.register(SkillDefinition(name="p2", description="d", provenance="", source="from-src"))
    assert r_prov.trust_metadata("p2").provenance == "from-src"  # type: ignore[union-attr]

    # L130 (existing is not None and prior is not None: delete clears _skills but keeps _trust)
    r_del = InMemorySkillRegistry()
    r_del.register(_skill(name="reborn", trust_tier="t1"), approved=True)
    assert r_del.delete("reborn") is True
    assert r_del.register(_skill(name="reborn", trust_tier="t2")) is True
    reborn_meta = r_del.trust_metadata("reborn")
    assert reborn_meta is not None and reborn_meta.trust_tier == "t2"

    # L155-156 (_stored_skill: non-empty content_hash/provenance or effective != skill.trust_tier triggers replace)
    r_store = InMemorySkillRegistry()
    s_prov = SkillDefinition(name="sp", description="d", trust_tier="t2", provenance="ext")
    r_store.register(s_prov)
    stored_sp = r_store.get("sp")
    assert stored_sp is not None and stored_sp is not s_prov and stored_sp.content_hash != ""
    # Unknown tier "t9" (> "t3") downgrades to effective "t3" (kills Eq_LtE)
    s_unk = SkillDefinition(name="su", description="d", trust_tier="t9")
    r_store.register(s_unk)
    stored_su = r_store.get("su")
    assert stored_su is not None and stored_su.trust_tier == "t3"
    # Changed body on "t1" downgrades to effective "t3" (> "t1", kills Eq_GtE and and->or)
    r_store.register(_skill(name="sd", trust_tier="t1"))
    s_sd2 = SkillDefinition(name="sd", description="changed", trust_tier="t1")
    r_store.register(s_sd2)
    stored_sd = r_store.get("sd")
    assert stored_sd is not None and stored_sd.trust_tier == "t3"
    # Non-interned matching tier on re-register (prior holds interned "t2", incoming has non-interned "t2") kills L156 Eq_Is
    s_non_int = SkillDefinition(name="sni", description="d", trust_tier="t2")
    r_store.register(s_non_int)
    s_non_int_2 = SkillDefinition(name="sni", description="d", trust_tier="".join(["t", "2"]))
    r_store.register(s_non_int_2)
    assert r_store.get("sni") is s_non_int_2

    # L185 (list_by_trust_tier: kills Eq_GtE and Eq_Is)
    r_tier = InMemorySkillRegistry()
    r_tier.register(_skill(name="a", trust_tier="t0"))
    r_tier.register(_skill(name="b", trust_tier="t1"))
    r_tier.register(_skill(name="c", trust_tier="t3"))
    assert [s.name for s in r_tier.list_by_trust_tier("".join(["t", "1"]))] == ["b"]

    # L197 (update: rejected update must not overwrite; changed body with hash > and < prior must not keep raw skill)
    r_upd = InMemorySkillRegistry()
    orig_t0 = _skill(name="u0", trust_tier="t0")
    r_upd.register(orig_t0)
    assert r_upd.update(_skill(name="u0", trust_tier="t3")) is False
    assert r_upd.get("u0") is orig_t0

    # Find two descriptions whose hashes are strictly < and > the initial hash
    base_u = _skill(name="u1", trust_tier="t1")
    base_h = skill_content_hash(base_u)
    less_desc = next(
        f"d{i}"
        for i in range(100)
        if skill_content_hash(replace(base_u, description=f"d{i}")) < base_h
    )
    more_desc = next(
        f"d{i}"
        for i in range(100)
        if skill_content_hash(replace(base_u, description=f"d{i}")) > base_h
    )
    for desc in (less_desc, more_desc):
        ru = InMemorySkillRegistry()
        ru.register(base_u)
        changed = replace(base_u, description=desc)
        assert ru.update(changed) is True
        got = ru.get("u1")
        assert got is not None and got is not changed and got.trust_tier == "t3"

    # L221 (get_version exact len boundary), L231 (rollback exact len boundary & non-zero valid idx)
    r_ver = InMemorySkillRegistry()
    v0 = _skill(name="rv", trust_tier="t2")
    v1 = SkillDefinition(name="rv", description="v1", trust_tier="t2")
    r_ver.register(v0)
    r_ver.register(v1)
    assert r_ver.get_version("rv", 2) is None
    assert r_ver.rollback("rv", 2) is False
    assert r_ver.rollback("rv", 1) is True

    # L254-256 (_trust_for default fallback when skill not registered)
    r_empty = InMemorySkillRegistry()
    s_unreg = SkillDefinition(name="ghost", description="d", source="manual")
    t_unreg = r_empty._trust_for(s_unreg)
    assert t_unreg.approved is False
    assert t_unreg.provenance == "manual"
    assert t_unreg.content_hash == skill_content_hash(s_unreg)
    s_with_hash = SkillDefinition(name="ghost2", description="d", source="", content_hash="abc")
    t_with_hash = r_empty._trust_for(s_with_hash)
    assert t_with_hash.provenance == "unknown"
    assert t_with_hash.content_hash == "abc"
