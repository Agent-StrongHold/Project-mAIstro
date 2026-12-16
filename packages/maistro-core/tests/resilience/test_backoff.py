"""Tests for jittered exponential backoff."""

from __future__ import annotations

import inspect
import random
from dataclasses import FrozenInstanceError

import pytest

from maistro.resilience.backoff import BackoffConfig, compute_backoff, jittered_backoff


class TestJitteredBackoff:
    def test_attempt_zero_returns_zero(self):
        assert jittered_backoff(0) == 0.0

    def test_attempt_negative_returns_zero(self):
        assert jittered_backoff(-1) == 0.0

    def test_attempt_one_near_base(self):
        result = jittered_backoff(1, base_delay=1.0, max_delay=60.0, jitter_factor=0.0)
        assert result == 1.0

    def test_attempt_two_doubles(self):
        result = jittered_backoff(2, base_delay=1.0, max_delay=60.0, jitter_factor=0.0)
        assert result == 2.0

    def test_attempt_three_quadruples(self):
        result = jittered_backoff(3, base_delay=1.0, max_delay=60.0, jitter_factor=0.0)
        assert result == 4.0

    def test_capped_at_max_delay(self):
        result = jittered_backoff(20, base_delay=1.0, max_delay=30.0, jitter_factor=0.0)
        assert result == 30.0

    def test_jitter_adds_randomness(self):
        results = {jittered_backoff(3) for _ in range(100)}
        assert len(results) > 1

    def test_jitter_never_exceeds_max(self):
        for _ in range(1000):
            result = jittered_backoff(10, base_delay=1.0, max_delay=10.0)
            assert result <= 10.0

    def test_jitter_always_positive(self):
        for attempt in range(1, 20):
            for _ in range(100):
                result = jittered_backoff(attempt)
                assert result > 0


class TestComputeBackoff:
    def test_retry_after_override(self):
        config = BackoffConfig(base_delay=1.0, max_delay=60.0)
        result = compute_backoff(1, config, retry_after=10.0)
        assert result == 10.0

    def test_retry_after_exceeds_max(self):
        config = BackoffConfig(max_delay=30.0)
        result = compute_backoff(1, config, retry_after=3600.0)
        assert result == -1.0

    def test_retry_after_capped(self):
        config = BackoffConfig(max_delay=10.0)
        result = compute_backoff(1, config, retry_after=20.0)
        assert result == -1.0

    def test_no_retry_after_uses_jitter(self):
        config = BackoffConfig(base_delay=1.0, max_delay=60.0, jitter_factor=0.0)
        result = compute_backoff(3, config)
        assert result == 4.0

    def test_default_config(self):
        config = BackoffConfig()
        result = compute_backoff(1, config, retry_after=5.0)
        assert result == 5.0


class TestBackoffExactContracts:
    def test_backoff_config_defaults_and_immutability(self):
        cfg = BackoffConfig()
        assert cfg.base_delay == 1.0
        assert cfg.max_delay == 60.0
        assert cfg.max_attempts == 3
        assert cfg.jitter_factor == 0.5
        with pytest.raises(FrozenInstanceError):
            cfg.base_delay = 2.0  # type: ignore[misc]

    def test_keyword_only_signatures(self):
        assert (
            inspect.signature(jittered_backoff).parameters["base_delay"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )
        assert (
            inspect.signature(compute_backoff).parameters["retry_after"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )

    def test_default_jitter_and_max_delay_exact_arithmetic(self, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(random, "random", lambda: 0.5)
        assert jittered_backoff(1) == pytest.approx(1.25)
        assert jittered_backoff(3) == pytest.approx(5.0)

        monkeypatch.setattr(random, "random", lambda: 0.4)
        assert jittered_backoff(3, base_delay=1.0, max_delay=60.0, jitter_factor=0.5) == (
            pytest.approx(4.8)
        )

        monkeypatch.setattr(random, "random", lambda: 0.0)
        assert jittered_backoff(10) == 60.0

    def test_retry_after_equal_to_max_delay_is_allowed(self):
        cfg = BackoffConfig(max_delay=30.0)
        assert compute_backoff(1, cfg, retry_after=30.0) == 30.0
