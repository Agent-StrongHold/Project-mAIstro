"""Tests for the unified rate-constraint model."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from typing import Any, cast

import pytest

from maistro.quota.rate_profile import (
    LimitUnit,
    LimitWindow,
    ModelRateProfile,
    RateConstraint,
    UsageSource,
    cycles_remaining,
    headroom,
)
from maistro.quota.usage_log import InMemoryUsageLog


class _SpyUsageSource:
    def __init__(self, *, requests: float = 0.0, tokens: float = 0.0) -> None:
        self._requests = requests
        self._tokens = tokens
        self.count_calls: list[tuple[str, float]] = []
        self.token_calls: list[tuple[str, float, LimitUnit]] = []

    def count_since(self, scope_key: str, seconds_ago: float) -> float:
        self.count_calls.append((scope_key, seconds_ago))
        return self._requests

    def tokens_since(self, scope_key: str, seconds_ago: float, unit: LimitUnit) -> float:
        self.token_calls.append((scope_key, seconds_ago, unit))
        return self._tokens


def test_rate_constraint_rejects_nonpositive_limit() -> None:
    with pytest.raises(ValueError, match="positive"):
        RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=0)
    with pytest.raises(ValueError, match="positive"):
        RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=-5)
    c1 = RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=1)
    assert c1.limit == 1


def test_dataclasses_are_frozen_and_usage_source_is_runtime_checkable() -> None:
    constraint = RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.SECOND, limit=5)
    profile = ModelRateProfile(provider="openai", model="gpt-5")
    with pytest.raises(FrozenInstanceError):
        cast(Any, constraint).limit = 10
    with pytest.raises(FrozenInstanceError):
        cast(Any, profile).provider = "other"

    assert isinstance(InMemoryUsageLog(), UsageSource)
    assert isinstance(_SpyUsageSource(), UsageSource)


def test_scope_key_org_pooled_ignores_model() -> None:
    profile = ModelRateProfile(provider="openai", model="gpt-5", scope_key_fields=("provider",))
    assert profile.scope_key(model="other-model") == "openai"


def test_scope_key_per_key_and_model() -> None:
    profile = ModelRateProfile(
        provider="anthropic",
        model="claude-sonnet",
        scope_key_fields=("provider", "model", "api_key"),
    )
    assert profile.scope_key(api_key="k1") == "anthropic:claude-sonnet:k1"


def test_scope_key_per_endpoint_cohere_style() -> None:
    profile = ModelRateProfile(
        provider="cohere", model="command-a", scope_key_fields=("provider", "endpoint")
    )
    assert profile.scope_key(endpoint="chat") == "cohere:chat"
    assert profile.scope_key(endpoint="embed") == "cohere:embed"


def test_scope_key_non_interned_and_lexicographically_higher_custom_fields() -> None:
    profile = ModelRateProfile(
        provider="prov",
        model="mod",
        scope_key_fields=(
            "".join(["pro", "vider"]),
            "".join(["mo", "del"]),
            "org",
            "z_tier",
        ),
    )
    assert profile.scope_key(org="o1", z_tier="t1") == "prov:mod:o1:t1"


def test_headroom_never_negative() -> None:
    log = InMemoryUsageLog()
    constraint = RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=5)
    for _ in range(10):
        log.record("scope1")
    assert headroom(constraint, "scope1", log) == 0.0


def test_headroom_reflects_remaining_capacity() -> None:
    log = InMemoryUsageLog()
    constraint = RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=10)
    for _ in range(3):
        log.record("scope1")
    assert headroom(constraint, "scope1", log) == 7.0


@pytest.mark.parametrize(
    ("window", "expected_seconds"),
    [
        (LimitWindow.SECOND, 1.0),
        (LimitWindow.MINUTE, 60.0),
        (LimitWindow.HOUR, 3600.0),
        (LimitWindow.DAY, 86_400.0),
    ],
)
def test_headroom_passes_exact_window_seconds_and_dispatches_by_unit(
    window: LimitWindow, expected_seconds: float
) -> None:
    spy = _SpyUsageSource(requests=2.0, tokens=100.0)
    req_c = RateConstraint(unit=LimitUnit.REQUESTS, window=window, limit=10)
    assert headroom(req_c, "s", spy) == 8.0
    assert spy.count_calls == [("s", expected_seconds)]
    assert spy.token_calls == []

    # Both < "requests" (INPUT_TOKENS) and > "requests" (TOTAL_TOKENS) dispatch to tokens_since
    for token_unit in (LimitUnit.INPUT_TOKENS, LimitUnit.TOTAL_TOKENS):
        tok_spy = _SpyUsageSource(requests=999.0, tokens=25.0)
        tok_c = RateConstraint(unit=token_unit, window=window, limit=100)
        assert headroom(tok_c, "s", tok_spy) == 75.0
        assert tok_spy.count_calls == []
        assert tok_spy.token_calls == [("s", expected_seconds, token_unit)]


def test_cycles_remaining_unconstrained_model_is_infinite() -> None:
    profile = ModelRateProfile(provider="local", model="ollama-llama")
    log = InMemoryUsageLog()
    result = cycles_remaining(profile, log, requests_per_cycle=1, tokens_per_cycle=100)
    assert result == float("inf")


def test_cycles_remaining_single_constraint_and_fractional_division() -> None:
    profile = ModelRateProfile(
        provider="groq",
        model="kimi-k2",
        constraints=(RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.DAY, limit=1000),),
    )
    log = InMemoryUsageLog()
    for _ in range(400):
        log.record(profile.scope_key())
    result = cycles_remaining(profile, log, requests_per_cycle=2, tokens_per_cycle=1)
    assert result == 300.0

    # Fractional division kills / -> //
    frac_profile = ModelRateProfile(
        provider="groq",
        model="kimi-k2",
        constraints=(RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=5),),
    )
    assert (
        cycles_remaining(frac_profile, _SpyUsageSource(), requests_per_cycle=2, tokens_per_cycle=1)
        == 2.5
    )


def test_cycles_remaining_takes_the_tightest_constraint() -> None:
    profile = ModelRateProfile(
        provider="cerebras",
        model="qwen3-235b",
        constraints=(
            RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=30),
            RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.HOUR, limit=900),
            RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.DAY, limit=14_400),
            RateConstraint(unit=LimitUnit.TOTAL_TOKENS, window=LimitWindow.MINUTE, limit=60_000),
        ),
    )
    log = InMemoryUsageLog()
    result = cycles_remaining(profile, log, requests_per_cycle=1, tokens_per_cycle=1000)
    assert result == 30.0


def test_cycles_remaining_skips_zero_and_negative_per_cycle_and_continues_loop() -> None:
    profile = ModelRateProfile(
        provider="gemini",
        model="gemini-2-5-flash",
        constraints=(
            RateConstraint(unit=LimitUnit.IMAGES, window=LimitWindow.MINUTE, limit=5),
            RateConstraint(unit=LimitUnit.REQUESTS, window=LimitWindow.MINUTE, limit=20),
        ),
    )
    spy = _SpyUsageSource()
    # Zero images_per_cycle skips IMAGES and continues to REQUESTS (kills continue -> break)
    assert cycles_remaining(profile, spy, requests_per_cycle=2, tokens_per_cycle=100) == 10.0

    # Negative per_cycle is also skipped (kills <= 0 -> == 0)
    images_only = ModelRateProfile(
        provider="gemini",
        model="gemini-2-5-flash",
        constraints=(RateConstraint(unit=LimitUnit.IMAGES, window=LimitWindow.MINUTE, limit=5),),
    )
    assert cycles_remaining(
        images_only,
        spy,
        requests_per_cycle=1,
        tokens_per_cycle=100,
        images_per_cycle=-1.0,
    ) == float("inf")

    # Keyword-only contract kills *, -> /,
    with pytest.raises(TypeError):
        cast(Any, cycles_remaining)(profile, spy, 1, 100)
