"""Tests tied to SPEC.md §3 (quota-burn scheduling) acceptance criteria quota-1..5."""

from __future__ import annotations

import inspect

import httpx
import pytest
import structlog

import maistro_rsi.quota_burn as quota_burn_mod
from maistro.http import override_transport
from maistro.quota.tracker import InMemoryQuotaTracker
from maistro_rsi.quota_burn import QuotaBurnScheduler, discover_models, rank_models_by_headroom

# A validated billing-cycle name, not a precomputed bucket key: #1205 made
# the tracker's cycle vocabulary explicit, so fixtures feed it names too.
CYCLE = "monthly"
FREE_TOKENS = {"openai": 1_000_000, "anthropic": 500_000}


class TestRankModelsByHeadroom:
    @pytest.mark.asyncio
    async def test_orders_by_descending_remaining_headroom(self):
        """quota-1: most-idle model (highest remaining headroom) ranks first."""
        tracker = InMemoryQuotaTracker()
        # openai/heavy: 90% used of 1,000,000 -> ~100k headroom
        await tracker.record_usage("openai", CYCLE, 800_000, 100_000)
        # anthropic/light: 10% used of 500,000 -> ~450k headroom
        await tracker.record_usage("anthropic", CYCLE, 30_000, 20_000)

        ranked = await rank_models_by_headroom(
            ["openai/heavy", "anthropic/light"],
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )

        assert [m.model for m in ranked] == ["anthropic/light", "openai/heavy"]
        assert ranked[0].headroom_tokens > ranked[1].headroom_tokens

    @pytest.mark.asyncio
    async def test_overused_model_clamps_to_zero_headroom_and_ranks_last(self):
        """quota-2: usage above the configured free-tier budget clamps headroom to zero, never negative."""
        tracker = InMemoryQuotaTracker()
        # openai/over: used 1.2M of a 1,000,000 budget
        await tracker.record_usage("openai", CYCLE, 1_000_000, 200_000)
        # anthropic/fresh: untouched
        ranked = await rank_models_by_headroom(
            ["openai/over", "anthropic/fresh"],
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )

        over = next(m for m in ranked if m.model == "openai/over")
        assert over.headroom_tokens == 0
        assert ranked[-1].model == "openai/over"

    @pytest.mark.asyncio
    async def test_unlisted_provider_falls_back_to_default_free_tokens(self):
        """A provider absent from free_tokens_per_provider is scheduled against
        default_free_tokens rather than skipped or treated as zero budget."""
        tracker = InMemoryQuotaTracker()
        # "mistral" is not in FREE_TOKENS, so it must fall back to the default
        # budget of 1,000,000; record exactly half of it as used.
        await tracker.record_usage("mistral", CYCLE, 400_000, 100_000)

        ranked = await rank_models_by_headroom(
            ["mistral/large"],
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
            default_free_tokens=1_000_000,
        )

        mq = ranked[0]
        assert mq.provider == "mistral"
        assert mq.free_tokens == 1_000_000
        assert mq.used_pct == pytest.approx(0.5)
        assert mq.headroom_tokens == 500_000

    @pytest.mark.asyncio
    async def test_unreported_usage_is_unknown_not_zero_with_full_headroom(self):
        """#718 false-complete fix: the verifier's executed reproduction — after
        ``record_invocation(..., usage_reported=False)`` the model presented
        ``used_pct=0.0`` and full ``headroom_tokens`` (100 free tokens, 0
        used). Incomplete evidence must instead present ``used_pct=None`` and
        no assertable headroom, and rank behind every model whose evidence is
        complete."""
        tracker = InMemoryQuotaTracker()
        # One governed call whose provider reported no usage evidence.
        await tracker.record_invocation("inv-unreported", "openai", CYCLE, 0, 0, False)
        # A busy-but-complete provider: 90% of its budget measurably used.
        await tracker.record_usage("anthropic", CYCLE, 450_000, 0)

        ranked = await rank_models_by_headroom(
            ["openai/unknown", "anthropic/busy"],
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider={"openai": 100, "anthropic": 500_000},
        )

        unknown = next(m for m in ranked if m.model == "openai/unknown")
        assert unknown.used_pct is None
        assert unknown.headroom_tokens == 0
        # The measurably-busy provider still wins: unknown evidence must never
        # be scheduled ahead of a known budget state.
        assert ranked[0].model == "anthropic/busy"
        assert ranked[-1].model == "openai/unknown"

    @pytest.mark.asyncio
    async def test_one_unreported_call_keeps_used_pct_unknown(self):
        """Reported neighbours do not repair completeness: the unreported
        call's tokens are still missing, so the provider's ratio stays
        unknown rather than understating spend as a measured value."""
        tracker = InMemoryQuotaTracker()
        await tracker.record_invocation("inv-reported", "openai", CYCLE, 40, 40, True)
        await tracker.record_invocation("inv-unreported", "openai", CYCLE, 0, 0, False)

        (mq,) = await rank_models_by_headroom(
            ["openai/mixed"],
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider={"openai": 1_000_000},
        )

        assert mq.used_pct is None
        assert mq.headroom_tokens == 0


class TestQuotaBurnScheduler:
    @pytest.mark.asyncio
    async def test_next_model_returns_none_for_empty_list(self):
        """quota-3: an empty model list yields None, not an error."""
        scheduler = QuotaBurnScheduler(InMemoryQuotaTracker(), billing_cycle=CYCLE)
        assert await scheduler.next_model([]) is None

    @pytest.mark.asyncio
    async def test_next_model_matches_top_of_headroom_ranking(self):
        """quota-4: next_model returns the same model rank_models_by_headroom puts first."""
        tracker = InMemoryQuotaTracker()
        await tracker.record_usage("openai", CYCLE, 900_000, 50_000)

        scheduler = QuotaBurnScheduler(
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )
        models = ["openai/busy", "anthropic/idle"]

        chosen = await scheduler.next_model(models)
        ranked = await rank_models_by_headroom(
            models,
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )

        assert chosen == ranked[0].model == "anthropic/idle"

    @pytest.mark.asyncio
    async def test_next_model_avoids_provider_with_incomplete_evidence(self):
        """quota-burn must not route free-tier burn toward a provider whose
        budget state is unknown (#718): the scheduler picks the complete-
        evidence provider even when the incomplete one would have shown more
        idle headroom under the old false-complete behavior."""
        tracker = InMemoryQuotaTracker()
        await tracker.record_invocation("inv-unreported", "openai", CYCLE, 0, 0, False)
        await tracker.record_usage("anthropic", CYCLE, 450_000, 0)  # 90% used

        scheduler = QuotaBurnScheduler(
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )

        assert await scheduler.next_model(["openai/unknown", "anthropic/busy"]) == "anthropic/busy"

    @pytest.mark.asyncio
    async def test_record_attempt_attributes_usage_to_models_provider(self):
        """quota-5: record_attempt files usage under the model's provider prefix, affecting future ranking."""
        tracker = InMemoryQuotaTracker()
        scheduler = QuotaBurnScheduler(
            tracker,
            billing_cycle=CYCLE,
            free_tokens_per_provider=FREE_TOKENS,
        )

        await scheduler.record_attempt("openai/gpt-5", input_tokens=400_000, output_tokens=400_000)

        usage_pct = await tracker.get_usage_pct("openai", CYCLE, FREE_TOKENS["openai"])
        assert usage_pct == pytest.approx(0.8)

        # a model from a provider that was never recorded against stays untouched
        other_pct = await tracker.get_usage_pct("anthropic", CYCLE, FREE_TOKENS["anthropic"])
        assert other_pct == 0.0


class TestDiscoverModels:
    """Tests for discover_models function — currently has no tests."""

    @pytest.mark.asyncio
    async def test_extracts_model_ids_from_v1_models_response(self):
        """Verify discover_models correctly parses the /v1/models response."""
        # Simulate the LiteLLM /v1/models endpoint response
        payload = {
            "object": "list",
            "data": [
                {"id": "openai/gpt-4", "object": "model"},
                {"id": "anthropic/claude-3-opus", "object": "model"},
                {"id": "openai/gpt-3.5-turbo", "object": "model"},
            ],
        }

        # A MockTransport rather than a stand-in client: the shared client is
        # real, so this exercises the actual request-building path.
        import httpx

        from maistro.http import override_transport

        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        with override_transport(httpx.MockTransport(handler)):
            models = await discover_models(base_url="http://fake.example", api_key="fake-key")

        # Should extract all "id" fields from the "data" array
        assert models == ["openai/gpt-4", "anthropic/claude-3-opus", "openai/gpt-3.5-turbo"]


@pytest.mark.asyncio
async def test_quota_burn_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L73 & L122 keyword-only params (*, vs /,)
    assert (
        inspect.signature(rank_models_by_headroom).parameters["billing_cycle"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )
    assert (
        inspect.signature(QuotaBurnScheduler.__init__).parameters["billing_cycle"].kind
        is inspect.Parameter.KEYWORD_ONLY
    )

    # L52/L53 (or vs and on explicit base_url & api_key) and L55 (timeout == 15.0)
    seen_timeouts: list[object] = []
    seen_reqs: list[httpx.Request] = []
    real_shared_client = quota_burn_mod.shared_client

    def _spy_shared_client(*args: object, **kwargs: object):  # type: ignore[no-untyped-def]
        seen_timeouts.append(kwargs.get("timeout"))
        return real_shared_client(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(quota_burn_mod, "shared_client", _spy_shared_client)

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_reqs.append(request)
        return httpx.Response(200, json={"data": [{"id": "p/m1"}]})

    with override_transport(httpx.MockTransport(_handler)):
        models = await discover_models(base_url="http://custom-host.test/", api_key="custom-secret")
    assert models == ["p/m1"]
    assert seen_timeouts == [15.0]
    assert str(seen_reqs[0].url) == "http://custom-host.test/v1/models"
    assert seen_reqs[0].headers["Authorization"] == "Bearer custom-secret"

    # L76 (default_free_tokens == 1_000_000), L85 & L128 (or vs and on non-empty dict),
    # and L92 (used_pct is None logs warning ONLY when incomplete)
    tracker = InMemoryQuotaTracker()
    with structlog.testing.capture_logs() as cap_clean:
        ranked_default = await rank_models_by_headroom(["prov/m"], tracker)
    assert ranked_default[0].free_tokens == 1_000_000
    assert not any(e.get("event") == "rsi_model_quota_evidence_incomplete" for e in cap_clean)

    ranked_custom = await rank_models_by_headroom(
        ["prov/m"], tracker, free_tokens_per_provider={"prov": 500}
    )
    assert ranked_custom[0].free_tokens == 500

    sched = QuotaBurnScheduler(tracker, free_tokens_per_provider={"prov": 750})
    assert sched._free_tokens_per_provider == {"prov": 750}

    await tracker.record_unreported("prov", "monthly")
    with structlog.testing.capture_logs() as cap_inc:
        ranked_inc = await rank_models_by_headroom(["prov/m"], tracker)
    assert ranked_inc[0].used_pct is None
    assert any(e.get("event") == "rsi_model_quota_evidence_incomplete" for e in cap_inc)
