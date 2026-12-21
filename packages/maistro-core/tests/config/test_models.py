"""Effective tier-model precedence is part of the deployment contract."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from maistro.config.models import Tier, TierConfig, _LazyTiers, get_default_tiers


def _settings(
    *,
    default: str,
    tier_1: str = "",
    tier_2: str = "",
    tier_3: str = "",
    tier_4: str = "",
) -> SimpleNamespace:
    return SimpleNamespace(
        default_model=default,
        tier_1_model=tier_1,
        tier_2_model=tier_2,
        tier_3_model=tier_3,
        tier_4_model=tier_4,
    )


def test_default_model_is_the_fallback_for_every_unset_tier() -> None:
    with patch(
        "maistro.config.settings.get_settings",
        return_value=_settings(default="gateway/deployed-model"),
    ):
        tiers = get_default_tiers()

    assert {config.model for config in tiers.values()} == {"gateway/deployed-model"}


def test_explicit_tier_overrides_take_precedence_and_other_tiers_inherit_default() -> None:
    with patch(
        "maistro.config.settings.get_settings",
        return_value=_settings(
            default="gateway/default",
            tier_1="gateway/fast",
            tier_4="gateway/most-capable",
        ),
    ):
        tiers = get_default_tiers()

    assert tiers[Tier.QUICK].model == "gateway/fast"
    assert tiers[Tier.STANDARD].model == "gateway/default"
    assert tiers[Tier.THOROUGH].model == "gateway/default"
    assert tiers[Tier.ULTRA].model == "gateway/most-capable"


def test_ollama_is_used_only_when_explicitly_configured() -> None:
    with patch(
        "maistro.config.settings.get_settings",
        return_value=_settings(
            default="gateway/default",
            tier_2="ollama/qwen2.5-coder:32b",
        ),
    ):
        tiers = get_default_tiers()

    assert tiers[Tier.STANDARD].model == "ollama/qwen2.5-coder:32b"
    assert all(
        config.model == "gateway/default"
        for tier, config in tiers.items()
        if tier is not Tier.STANDARD
    )


def test_tier_enum_defaults_and_lazy_tiers_caching() -> None:
    # Exact enum ints (kills L13, L16)
    assert int(Tier.QUICK) == 1
    assert int(Tier.STANDARD) == 2
    assert int(Tier.THOROUGH) == 3
    assert int(Tier.ULTRA) == 4

    # TierConfig field defaults (kills L24-29)
    base = TierConfig(tier=Tier.QUICK, model="m")
    assert base.max_retries == 3
    assert base.temperature == 0.0
    assert base.parallel_generations == 1
    assert base.timeout == 120
    assert base.max_llm_retries == 3
    assert base.initial_backoff == 1.0

    # get_default_tiers exact per-tier parameters (kills L55-76)
    with patch(
        "maistro.config.settings.get_settings",
        return_value=_settings(default="gateway/default"),
    ):
        tiers = get_default_tiers()
    assert (tiers[Tier.QUICK].max_retries, tiers[Tier.QUICK].temperature) == (1, 0.0)
    assert (tiers[Tier.STANDARD].max_retries, tiers[Tier.STANDARD].temperature) == (3, 0.0)
    assert (
        tiers[Tier.THOROUGH].max_retries,
        tiers[Tier.THOROUGH].temperature,
        tiers[Tier.THOROUGH].parallel_generations,
    ) == (5, 0.3, 1)
    assert (
        tiers[Tier.ULTRA].max_retries,
        tiers[Tier.ULTRA].temperature,
        tiers[Tier.ULTRA].parallel_generations,
    ) == (5, 0.5, 1)

    # _LazyTiers caches on first access and does NOT recompute on second access (kills L90 x2)
    lazy = _LazyTiers()
    calls = 0

    def spy_get_default_tiers() -> dict[Tier, TierConfig]:
        nonlocal calls
        calls += 1
        return tiers

    with patch("maistro.config.models.get_default_tiers", side_effect=spy_get_default_tiers):
        assert Tier.QUICK in lazy
        assert lazy[Tier.ULTRA] == tiers[Tier.ULTRA]
    assert calls == 1
