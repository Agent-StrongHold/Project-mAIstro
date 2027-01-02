from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import cast

import pytest

from maistro.capabilities.registry import CapabilityRegistry, ProviderReplacementDecision
from maistro.capabilities.tests_fakes import FakeProvider
from maistro.capabilities.types import FallbackPolicy, SlotSpec


@pytest.fixture()
def registry() -> CapabilityRegistry:
    reg = CapabilityRegistry()
    reg.define(SlotSpec(name="web_search", fallback_policy=FallbackPolicy.SAFE_NOOP))
    return reg


def test_register_is_installed_but_inactive(registry: CapabilityRegistry):
    registry.register(FakeProvider("tavily", "web_search"))
    assert "tavily" in registry.installed("web_search")
    assert registry.active_name("web_search") is None


def test_activate_sets_active(registry: CapabilityRegistry):
    registry.register(FakeProvider("tavily", "web_search"))
    registry.activate("web_search", "tavily")
    assert registry.active_name("web_search") == "tavily"


def test_clear_active_returns_the_slot_to_unset(registry: CapabilityRegistry):
    registry.register(FakeProvider("tavily", "web_search"))
    registry.activate("web_search", "tavily")
    registry.clear_active("web_search")
    assert registry.active_name("web_search") is None


def test_activate_unknown_provider_raises(registry: CapabilityRegistry):
    with pytest.raises(KeyError):
        registry.activate("web_search", "nope")


def test_register_to_undefined_slot_raises(registry: CapabilityRegistry):
    with pytest.raises(KeyError):
        registry.register(FakeProvider("x", "no_such_slot"))


def test_enabled_defaults_true_and_toggles(registry: CapabilityRegistry):
    assert registry.is_enabled("web_search") is True
    registry.set_enabled("web_search", False)
    assert registry.is_enabled("web_search") is False


def test_provider_returns_the_installed_instance(registry: CapabilityRegistry):
    p = FakeProvider("tavily", "web_search")
    registry.register(p)
    assert registry.provider("web_search", "tavily") is p


def test_provider_returns_none_for_unknown_provider(registry: CapabilityRegistry):
    assert registry.provider("web_search", "nope") is None


def test_provider_unknown_slot_raises(registry: CapabilityRegistry):
    with pytest.raises(KeyError):
        registry.provider("no_such_slot", "x")


def test_slots_lists_defined_slot_names(registry: CapabilityRegistry):
    registry.define(SlotSpec(name="approval", fallback_policy=FallbackPolicy.SAFE_NOOP))
    assert set(registry.slots()) == {"web_search", "approval"}


def test_host_supplied_tier_and_provenance_are_the_authority(registry: CapabilityRegistry):
    # Only the host states a tier and names where a provider came from; a
    # provider's own metadata never reaches this record.
    registry.register(
        FakeProvider("tavily", "web_search"), trust_tier="t1", provenance="ops://tavily"
    )
    assert registry.provider_trust("web_search", "tavily") == ("t1", "ops://tavily")


def test_host_tier_the_host_does_not_recognize_lands_on_the_unvetted_floor(
    registry: CapabilityRegistry,
):
    registry.register(FakeProvider("tavily", "web_search"), trust_tier="t9")
    assert registry.provider_trust("web_search", "tavily")[0] == "t3"


def test_malformed_declared_tier_is_kept_verbatim_not_laundered(registry: CapabilityRegistry):
    # A declaration the host cannot read is evidence, not a promotion: it is
    # kept as declared, so the refusal stays visible instead of becoming a
    # usable tier.
    registry.register(FakeProvider("tavily", "web_search", tier=""))
    assert registry.provider_trust("web_search", "tavily")[0] == ""


def test_non_string_declared_tier_is_not_laundered_into_a_usable_tier(
    registry: CapabilityRegistry,
):
    # The built-in provider shape with a tier that is not a string at all:
    # metadata of an unknown shape is refused, never rounded to a tier.
    registry.register(FakeProvider("tavily", "web_search", tier=cast(str, None)))
    assert registry.provider_trust("web_search", "tavily")[0] == ""


async def test_missing_baseline_provider_resolves_to_none() -> None:
    # The declared baseline is a provider name, not a promise that the
    # provider is installed: an absent one is a typed absence, never a crash
    # and never a different provider in its place.
    registry = CapabilityRegistry()
    registry.define(
        SlotSpec(
            name="approval", fallback_policy=FallbackPolicy.BASELINE, baseline_provider="inbox"
        )
    )
    registry.register(FakeProvider("push", "approval", healthy=False))
    assert await registry.resolve("approval") is None


class TestRegistryMutationHardening:
    def test_provider_replacement_decision_validation_and_immutability(self) -> None:
        with pytest.raises(ValueError, match="approved_by"):
            ProviderReplacementDecision(approved_by="   ", reason="valid")
        with pytest.raises(ValueError, match="reason"):
            ProviderReplacementDecision(approved_by="admin", reason="   ")

        decision = ProviderReplacementDecision(approved_by="admin", reason="security patch")
        with pytest.raises(FrozenInstanceError):
            decision.reason = "mutated"  # type: ignore[misc]

    def test_define_idempotent_vs_conflicting_and_register_replace_contracts(
        self, registry: CapabilityRegistry
    ) -> None:
        p1 = FakeProvider("tavily", "web_search")
        assert registry.register(p1) is True
        assert registry.register(p1) is False

        # Re-defining with an equal fresh SlotSpec is a no-op that preserves installed state
        fresh_same = SlotSpec(name="web_search", fallback_policy=FallbackPolicy.SAFE_NOOP)
        registry.define(fresh_same)
        assert registry.provider("web_search", "tavily") is p1

        # Re-defining with a conflicting SlotSpec raises ValueError
        with pytest.raises(ValueError, match="already defined differently"):
            registry.define(
                SlotSpec(name="web_search", fallback_policy=FallbackPolicy.HARD_REQUIRED)
            )

        # Keyword-only contracts on register() and replace()
        with pytest.raises(TypeError):
            registry.register(FakeProvider("other", "web_search"), "t1")  # type: ignore[misc]
        decision = ProviderReplacementDecision(approved_by="admin", reason="upgrade")
        with pytest.raises(TypeError):
            registry.replace(p1, decision)  # type: ignore[misc]

        # replace() fails on uninstalled provider and succeeds on installed provider
        with pytest.raises(KeyError, match="not installed"):
            registry.replace(FakeProvider("missing", "web_search"), decision=decision)
        p1_v2 = FakeProvider("tavily", "web_search")
        registry.replace(p1_v2, decision=decision)
        assert registry.provider("web_search", "tavily") is p1_v2

    async def test_resolve_enabled_active_trust_ranking_and_baseline_fallbacks(self) -> None:
        reg = CapabilityRegistry()
        reg.define(
            SlotSpec(
                name="search",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="base_low",
            )
        )
        # Empty slot resolves to None
        assert await reg.resolve("search") is None

        p_t3 = FakeProvider("z_low_trust", "search")
        p_t1 = FakeProvider("a_high_trust", "search")
        p_base = FakeProvider("base_low", "search")
        reg.register(p_t3, trust_tier="t3")
        reg.register(p_t1, trust_tier="t1")
        reg.register(p_base, trust_tier="t2")

        # No active provider -> resolves highest-trust candidate (candidates[0], not candidates[-1])
        assert await reg.resolve("search") is p_t1

        # Explicit active selection overrides trust sort
        reg.activate("search", "z_low_trust")
        assert await reg.resolve("search") is p_t3

        # Disabled slot bypasses active and returns baseline
        reg.set_enabled("search", False)
        assert await reg.resolve("search") is p_base
        reg.set_enabled("search", True)

        # Provider with unknown/malformed trust tier is inadmissible -> falls back to baseline
        p_bad_tier = FakeProvider("bad_tier", "search", tier="")
        reg.register(p_bad_tier)
        reg.activate("search", "bad_tier")
        assert await reg.resolve("search") is p_base

        # Unhealthy active provider falls back to baseline when baseline name < active AND > active
        p_unhealthy_mid = FakeProvider("mmm_sick", "search", healthy=False)
        reg.register(p_unhealthy_mid, trust_tier="t1")
        reg.activate("search", "mmm_sick")
        assert await reg.resolve("search") is p_base  # "base_low" < "mmm_sick"

        reg_hi = CapabilityRegistry()
        reg_hi.define(
            SlotSpec(
                name="search",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="zzz_base",
            )
        )
        p_hi_base = FakeProvider("zzz_base", "search")
        p_hi_sick = FakeProvider("mmm_sick", "search", healthy=False)
        reg_hi.register(p_hi_base, trust_tier="t1")
        reg_hi.register(p_hi_sick, trust_tier="t1")
        reg_hi.activate("search", "mmm_sick")
        assert await reg_hi.resolve("search") is p_hi_base  # "zzz_base" > "mmm_sick"

        # Unhealthy provider that IS the baseline returns None (never self-loops), even with fresh str
        reg_self = CapabilityRegistry()
        reg_self.define(
            SlotSpec(
                name="search",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="".join(["same", "_base"]),
            )
        )
        p_self_sick = FakeProvider("".join(["same", "_base"]), "search", healthy=False)
        reg_self.register(p_self_sick, trust_tier="t1")
        reg_self.activate("search", p_self_sick.name)
        assert await reg_self.resolve("search") is None

        # Non-BASELINE slot with a baseline_provider set still returns None on fallback
        reg_noop = CapabilityRegistry()
        reg_noop.define(
            SlotSpec(
                name="noop",
                fallback_policy=FallbackPolicy.SAFE_NOOP,
                baseline_provider="base",
            )
        )
        reg_noop.register(FakeProvider("base", "noop"), trust_tier="t1")
        reg_noop.set_enabled("noop", False)
        assert await reg_noop.resolve("noop") is None

        # BASELINE slot with empty baseline_provider returns None
        reg_empty_bp = CapabilityRegistry()
        reg_empty_bp.define(
            SlotSpec(
                name="empty_bp",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="",
            )
        )
        reg_empty_bp.set_enabled("empty_bp", False)
        assert await reg_empty_bp.resolve("empty_bp") is None

        # BASELINE slot whose baseline provider has unknown trust tier returns None
        reg_bad_bp = CapabilityRegistry()
        reg_bad_bp.define(
            SlotSpec(
                name="bad_bp",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="untrusted_base",
            )
        )
        reg_bad_bp.register(FakeProvider("untrusted_base", "bad_bp", tier=""))
        reg_bad_bp.set_enabled("bad_bp", False)
        assert await reg_bad_bp.resolve("bad_bp") is None

    def test_validate_boot_checks_hard_required_after_other_policies(self) -> None:
        # Put SAFE_NOOP (> HARD_REQUIRED) and BASELINE (< HARD_REQUIRED) BEFORE HARD_REQUIRED
        # so continue -> break and comparison mutations are all caught.
        reg = CapabilityRegistry()
        reg.define(SlotSpec(name="opt_noop", fallback_policy=FallbackPolicy.SAFE_NOOP))
        reg.define(SlotSpec(name="opt_base", fallback_policy=FallbackPolicy.BASELINE))
        reg.define(SlotSpec(name="critical", fallback_policy=FallbackPolicy.HARD_REQUIRED))

        # No providers on HARD_REQUIRED -> RuntimeError
        with pytest.raises(RuntimeError, match="has no provider"):
            reg.validate_boot()

        # Unknown-tier provider only -> RuntimeError
        reg.register(FakeProvider("malformed", "critical", tier=""))
        with pytest.raises(RuntimeError, match="known trust tier"):
            reg.validate_boot()

        # Disabled HARD_REQUIRED slot -> RuntimeError
        reg.register(FakeProvider("good", "critical"), trust_tier="t1")
        reg.set_enabled("critical", False)
        with pytest.raises(RuntimeError, match="is disabled"):
            reg.validate_boot()

        # Enabled with known-tier provider -> passes
        reg.set_enabled("critical", True)
        reg.validate_boot()

    async def test_resolve_with_fallback_skips_same_provider_non_interned_name(self) -> None:
        # When chosen provider is unhealthy AND IS the baseline provider (with equal
        # non-interned names returned per access), resolve() must return None rather than
        # falling back to the same unhealthy provider (kills fb.name != chosen.name -> is not).
        class _FreshNameUnhealthyProvider(FakeProvider):
            @property
            def name(self) -> str:
                return "".join(["base-", "prov"])

        reg = CapabilityRegistry()
        reg.define(
            SlotSpec(
                name="s_same",
                fallback_policy=FallbackPolicy.BASELINE,
                baseline_provider="base-prov",
            )
        )
        reg.register(
            _FreshNameUnhealthyProvider("base-prov", "s_same", healthy=False),
            trust_tier="t1",
        )
        assert await reg.resolve("s_same") is None
