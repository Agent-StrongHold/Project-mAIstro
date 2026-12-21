"""Tests for wiring real per-call usage into the local quota cache."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from maistro.quota.ambient import GroqHeaderParser
from maistro.quota.rate_profile import LimitUnit
from maistro.quota.reconciliation import ProviderQuotaSnapshot
from maistro.quota.recorder import (
    CanonicalInvocationUsageRecorder,
    ScopedReconciliationRegistry,
    build_quota_recording_hook,
    default_invocation_quota_verifier,
    extract_usage,
    record_ambient_signals,
    record_llm_usage,
)
from maistro.quota.usage_log import InMemoryUsageLog
from maistro.quota.verifiers import OpenRouterKeyVerifier


def _response(json_body: dict, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json=json_body,
        headers=headers or {},
        request=httpx.Request("POST", "https://gw/v1/chat/completions"),
    )


def test_extract_usage_reads_prompt_and_completion_tokens() -> None:
    body = {"usage": {"prompt_tokens": 120, "completion_tokens": 45}}
    assert extract_usage(body) == (120, 45)


def test_extract_usage_missing_usage_is_zero_zero_not_an_error() -> None:
    assert extract_usage({"choices": []}) == (0, 0)


def test_extract_usage_malformed_usage_is_zero_zero() -> None:
    assert extract_usage({"usage": "not-a-dict"}) == (0, 0)
    assert extract_usage({"usage": {"prompt_tokens": "not-a-number"}}) == (0, 0)


def test_record_llm_usage_writes_into_the_log() -> None:
    log = InMemoryUsageLog()
    body = {"usage": {"prompt_tokens": 100, "completion_tokens": 20}}

    recorded = record_llm_usage(log, "cerebras:qwen3-235b", body, now=1000.0)

    assert recorded == (100, 20)
    assert log.tokens_since("cerebras:qwen3-235b", 60, LimitUnit.INPUT_TOKENS, now=1000.0) == 100.0
    assert log.tokens_since("cerebras:qwen3-235b", 60, LimitUnit.OUTPUT_TOKENS, now=1000.0) == 20.0
    assert log.count_since("cerebras:qwen3-235b", 60, now=1000.0) == 1.0


def test_record_llm_usage_missing_usage_still_records_a_request() -> None:
    """Even with no usage numbers, the call itself happened -- it should still
    count toward request-based constraints (RPM/RPD)."""
    log = InMemoryUsageLog()
    record_llm_usage(log, "groq:kimi-k2", {}, now=1000.0)
    assert log.count_since("groq:kimi-k2", 60, now=1000.0) == 1.0


def test_record_ambient_signals_reconciles_parsed_snapshots() -> None:
    registry = ScopedReconciliationRegistry()
    log = InMemoryUsageLog()
    response = _response(
        {"choices": []},
        headers={
            "llm_provider-x-ratelimit-remaining-requests": "950",
            "llm_provider-x-ratelimit-remaining-tokens": "4500",
        },
    )

    outcomes = record_ambient_signals(registry, log, "groq:kimi-k2", response, GroqHeaderParser())

    assert len(outcomes) == 2
    # First-ever reconciliation for each unit establishes a baseline, no verdict yet.
    assert all(o.matched is None for o in outcomes)


def test_record_ambient_signals_empty_when_no_headers_present() -> None:
    registry = ScopedReconciliationRegistry()
    log = InMemoryUsageLog()
    response = _response({"choices": []})

    outcomes = record_ambient_signals(registry, log, "groq:kimi-k2", response, GroqHeaderParser())

    assert outcomes == []


def test_registry_tracks_each_unit_independently() -> None:
    registry = ScopedReconciliationRegistry()
    requests_state = registry.get_or_create("groq:kimi-k2", LimitUnit.REQUESTS)
    tokens_state = registry.get_or_create("groq:kimi-k2", LimitUnit.TOTAL_TOKENS)
    assert requests_state is not tokens_state
    # Same (scope_key, unit) always returns the same state object.
    assert registry.get_or_create("groq:kimi-k2", LimitUnit.REQUESTS) is requests_state


def test_build_quota_recording_hook_records_usage_only_without_ambient_parser() -> None:
    log = InMemoryUsageLog()
    hook = build_quota_recording_hook(log, "mistral:mistral-small")
    response = _response({"usage": {"prompt_tokens": 10, "completion_tokens": 3}})

    hook(response.json(), response)

    assert log.tokens_since("mistral:mistral-small", 60, LimitUnit.INPUT_TOKENS) == 10.0


def test_build_quota_recording_hook_also_reconciles_ambient_signal() -> None:
    log = InMemoryUsageLog()
    hook = build_quota_recording_hook(log, "groq:kimi-k2", ambient_parser=GroqHeaderParser())
    response = _response(
        {"usage": {"prompt_tokens": 10, "completion_tokens": 3}},
        headers={"llm_provider-x-ratelimit-remaining-requests": "999"},
    )

    hook(response.json(), response)  # should not raise; records usage + ambient signal

    assert log.count_since("groq:kimi-k2", 60) == 1.0


def test_build_quota_recording_hook_shares_registry_across_hooks() -> None:
    log = InMemoryUsageLog()
    shared_registry = ScopedReconciliationRegistry()
    hook_a = build_quota_recording_hook(
        log, "groq:kimi-k2", ambient_parser=GroqHeaderParser(), registry=shared_registry
    )
    hook_b = build_quota_recording_hook(
        log, "groq:kimi-k2", ambient_parser=GroqHeaderParser(), registry=shared_registry
    )
    response = _response({}, headers={"llm_provider-x-ratelimit-remaining-requests": "500"})

    hook_a(response.json(), response)
    hook_b(response.json(), response)

    # Both hooks fed the same (scope_key, unit) state -- second call sees a
    # prior baseline, not a fresh one.
    state = shared_registry.get_or_create("groq:kimi-k2", LimitUnit.REQUESTS)
    assert state.last_remaining == 500.0


def _make_invocation(
    invocation_id: str,
    *,
    provider: str = "openrouter",
    input_units: int | None = 120,
    output_units: int | None = 30,
    cost_cents: float | None = 250.0,
    include_usage: bool = True,
) -> Any:
    usage = (
        SimpleNamespace(
            input_units=input_units,
            output_units=output_units,
            cost_cents=cost_cents,
        )
        if include_usage
        else None
    )
    return SimpleNamespace(
        invocation_id=invocation_id,
        binding=SimpleNamespace(provider_name=provider),
        usage=usage,
    )


def test_default_invocation_quota_verifier_env_gating_and_signatures(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    assert default_invocation_quota_verifier() is None

    monkeypatch.setenv("OPENROUTER_API_KEY", "   ")
    assert default_invocation_quota_verifier() is None

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-test")
    verifier = default_invocation_quota_verifier()
    assert isinstance(verifier, OpenRouterKeyVerifier)

    # Keyword-only contracts
    assert (
        inspect.signature(CanonicalInvocationUsageRecorder.__init__)
        .parameters["billing_cycle"]
        .kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(record_llm_usage).parameters["now"].kind is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(record_ambient_signals).parameters["now"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(build_quota_recording_hook).parameters["ambient_parser"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )


@pytest.mark.asyncio
async def test_canonical_invocation_usage_recorder_full_paths() -> None:
    # 1. Canonical tracker with record_invocation + verifier + custom reconciliation + cost_cents -> cost_usd
    canonical_calls: list[tuple[Any, ...]] = []

    class _CanonicalTracker:
        async def record_invocation(self, *args: Any) -> None:
            canonical_calls.append(args)

    verify_calls: list[str] = []

    class _FakeVerifier:
        async def verify(self, scope_key: str) -> ProviderQuotaSnapshot:
            verify_calls.append(scope_key)
            return ProviderQuotaSnapshot(
                scope_key=scope_key,
                unit=LimitUnit.CREDITS_USD,
                remaining=95.0,
                checked_at=10.0,
            )

    log = InMemoryUsageLog()
    custom_reg = ScopedReconciliationRegistry()
    recorder = CanonicalInvocationUsageRecorder(
        log,
        _CanonicalTracker(),
        billing_cycle="2026-12",
        verifier=_FakeVerifier(),
        reconciliation=custom_reg,
    )
    assert recorder._reconciliation is custom_reg

    inv1 = _make_invocation("inv-1", input_units=120, output_units=30, cost_cents=250.0)
    await recorder.record(inv1)
    # Deduplicated retry must not double-record
    await recorder.record(inv1)

    assert len(canonical_calls) == 1
    assert canonical_calls[0] == ("inv-1", "openrouter", "2026-12", 120, 30, True)
    events = log.events_for("openrouter")
    assert len(events) == 1
    assert events[0].input_tokens == 120
    assert events[0].output_tokens == 30
    assert events[0].cost_usd == pytest.approx(2.5)
    assert events[0].usage_reported is True
    assert verify_calls == ["openrouter"]
    assert custom_reg.get_or_create("openrouter", LimitUnit.CREDITS_USD).last_remaining == 95.0

    # cost_cents=None falls back to 0.0 (kills or 0.0 -> or 1.0 / -1.0 / and 0.0)
    inv_zero_cost = _make_invocation("inv-2", input_units=10, output_units=5, cost_cents=None)
    await recorder.record(inv_zero_cost)
    assert log.events_for("openrouter")[-1].cost_usd == 0.0

    # Missing usage records explicit unreported marker with 0 tokens and 0.0 cost
    inv_missing = _make_invocation("inv-3", include_usage=False)
    await recorder.record(inv_missing)
    assert canonical_calls[-1] == ("inv-3", "openrouter", "2026-12", 0, 0, False)
    missing_ev = log.events_for("openrouter")[-1]
    assert missing_ev.input_tokens == 0
    assert missing_ev.output_tokens == 0
    assert missing_ev.cost_usd == 0.0
    assert missing_ev.usage_reported is False

    # 2. Legacy tracker (record_usage + record_unreported) & default reconciliation registry
    legacy_usage: list[tuple[Any, ...]] = []
    legacy_unreported: list[tuple[Any, ...]] = []

    class _LegacyTracker:
        async def record_usage(self, *args: Any) -> None:
            legacy_usage.append(args)

        async def record_unreported(self, *args: Any) -> None:
            legacy_unreported.append(args)

    log2 = InMemoryUsageLog()
    rec_legacy = CanonicalInvocationUsageRecorder(log2, _LegacyTracker())
    assert isinstance(rec_legacy._reconciliation, ScopedReconciliationRegistry)
    await rec_legacy.record(
        _make_invocation("leg-1", input_units=7, output_units=3, cost_cents=50.0)
    )
    await rec_legacy.record(_make_invocation("leg-2", include_usage=False))
    assert legacy_usage == [("openrouter", "monthly", 7, 3)]
    assert legacy_unreported == [("openrouter", "monthly")]

    # 3. Legacy tracker WITHOUT record_unreported still logs unreported cleanly
    class _MinimalLegacyTracker:
        async def record_usage(self, *args: Any) -> None:
            pass

    log3 = InMemoryUsageLog()
    rec_min = CanonicalInvocationUsageRecorder(log3, _MinimalLegacyTracker())
    await rec_min.record(_make_invocation("min-1", include_usage=False))
    assert len(log3.events_for("openrouter")) == 1

    # 4. No tracker (None) and no verifier still records usage log without error
    log4 = InMemoryUsageLog()
    rec_none = CanonicalInvocationUsageRecorder(log4, None)
    await rec_none.record(
        _make_invocation("none-1", input_units=1, output_units=2, cost_cents=10.0)
    )
    assert len(log4.events_for("openrouter")) == 1
