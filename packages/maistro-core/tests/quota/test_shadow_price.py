"""The quota board's shadow price feed (#2891).

The board's burn ratio is the price signal: `(used/cap) / elapsed_fraction`.
These tests pin the arithmetic once — the same formula the board computes —
and the two consumers the issue names: the sats quote (underburned cheaper
than overburned, price equals the board's computed ratio) and the routing
layer (a quote's multiplier replaces the static presented overage rate for
paid-overquota ranking; no quote leaves the static rate untouched).
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from maistro.quota.shadow_price import (
    BurnRatioReading,
    InMemoryShadowPriceBoard,
    board_burn_ratio,
    get_default_shadow_price_board,
    set_default_shadow_price_board,
    shadow_price_quote,
)
from maistro.router.scarcity import OVER_QUOTA_FLOOR
from maistro.router.scorer import score_candidate
from maistro.router.selector import RouterEngine
from maistro.types.config import RoutingConfig
from maistro.types.intent import Intent
from maistro.types.model import ModelCandidate, ProviderConfig

pytestmark = pytest.mark.scope("unit")


@pytest.fixture(autouse=True)
def _clean_default_board():
    """The board is a process-wide registry; no test may leak a quote."""
    set_default_shadow_price_board(None)
    yield
    set_default_shadow_price_board(None)


def _reading(used: float, *, cap: float = 1000.0, at: float = 500.0) -> BurnRatioReading:
    """A window [0, 1000] observed at `at`, so elapsed fraction is at/1000."""
    return BurnRatioReading(
        cap=cap,
        used=used,
        period_start_ts=0.0,
        period_end_ts=1000.0,
        observed_at_ts=at,
    )


class TestBoardBurnRatio:
    def test_on_pace_window_ratios_to_one(self) -> None:
        # Half the quota burned halfway through the window: exactly on pace.
        assert board_burn_ratio(_reading(500.0)) == pytest.approx(1.0)

    def test_underburn_ratios_below_one_and_overburn_above(self) -> None:
        # 10% burned halfway through: burning at 0.2x the scheduled pace.
        assert board_burn_ratio(_reading(100.0)) == pytest.approx(0.2)
        # The whole window's quota burned halfway through: 2x pace.
        assert board_burn_ratio(_reading(1000.0)) == pytest.approx(2.0)

    def test_degenerate_windows_say_nothing(self) -> None:
        # Not started: observed before the window opens.
        future = BurnRatioReading(
            cap=1000.0,
            used=100.0,
            period_start_ts=2000.0,
            period_end_ts=3000.0,
            observed_at_ts=500.0,
        )
        assert board_burn_ratio(future) is None
        # Expired: the window is over; pace is meaningless.
        assert board_burn_ratio(_reading(100.0, at=1500.0)) is None
        # Zero elapsed fraction cannot be divined.
        assert board_burn_ratio(_reading(100.0, at=0.0)) is None

    def test_reading_rejects_impossible_windows(self) -> None:
        with pytest.raises(ValueError, match="positive length"):
            BurnRatioReading(
                cap=1.0, used=0.0, period_start_ts=10.0, period_end_ts=10.0, observed_at_ts=0.0
            )
        with pytest.raises(ValueError, match="cap must be positive"):
            BurnRatioReading(
                cap=0.0, used=0.0, period_start_ts=0.0, period_end_ts=1.0, observed_at_ts=0.0
            )


class TestShadowPriceQuote:
    def test_underburned_call_costs_fewer_sats_than_overburned(self) -> None:
        """AC-1: the same call is cheaper at an underburned provider."""
        under = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(100.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        over = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(1000.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        assert under.sats_per_1k_tokens < over.sats_per_1k_tokens

    def test_price_equals_the_board_computed_ratio(self) -> None:
        """AC-1: the sats price is exactly base x ratio x (1 + fee)."""
        ratio = board_burn_ratio(_reading(300.0, cap=1000.0, at=250.0))
        assert ratio is not None
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(300.0, cap=1000.0, at=250.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        assert quote.burn_ratio == pytest.approx(ratio)
        assert quote.sats_per_1k_tokens == round(1000.0 * ratio * 1.1)
        assert quote.estimated is False

    def test_no_board_evidence_prices_honestly_at_base(self) -> None:
        """A quote without evidence says so, and prices base + fee — a real
        price honestly labeled, not a presented fake."""
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=None,
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        assert quote.estimated is True
        assert quote.routing_multiplier is None
        assert quote.sats_per_1k_tokens == 1100

    def test_zero_burn_window_is_estimated_not_zero_multiplier(self) -> None:
        # A valid active window with used == 0 ratios to 0.0: no scarcity
        # evidence, and 0.0 would trip the quote's positivity guard, so fall
        # back to the estimated price instead of failing publication.
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(0.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        assert quote.burn_ratio is None
        assert quote.estimated is True
        assert quote.routing_multiplier is None
        assert quote.sats_per_1k_tokens == 1100

    def test_unscorable_window_is_estimated_too(self) -> None:
        # The board has a reading, but the window is expired: no ratio exists,
        # so nothing pretends scarcity.
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(100.0, at=1500.0),
            fee_rate=0.0,
            sats_base_per_1k=500.0,
            price_version="v1",
        )
        assert quote.estimated is True
        assert quote.routing_multiplier is None
        assert quote.sats_per_1k_tokens == 500

    def test_fee_rides_on_top_and_is_visible_separately(self) -> None:
        # The fee leg is quoted (fee_rate) so the agent sees both legs
        # pre-commit; it scales the price rather than being hidden in it.
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(500.0),
            fee_rate=0.25,
            sats_base_per_1k=400.0,
            price_version="v1",
        )
        assert quote.fee_rate == 0.25
        ratio = board_burn_ratio(_reading(500.0))
        assert quote.sats_per_1k_tokens == round(400.0 * ratio * 1.25)

    def test_quote_carries_provenance(self) -> None:
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(500.0),
            fee_rate=0.1,
            sats_base_per_1k=100.0,
            price_version="pace-1",
            now_ts=42.0,
        )
        assert quote.price_version == "pace-1"
        assert quote.quoted_at_ts == 42.0
        assert quote.model == "m" and quote.provider == "p"

    def test_bad_quote_arguments_fail_loudly(self) -> None:
        good = shadow_price_quote(
            model="m",
            provider="p",
            reading=None,
            fee_rate=0.1,
            sats_base_per_1k=100.0,
            price_version="v1",
        )
        with pytest.raises(ValueError, match="fee_rate"):
            replace(good, fee_rate=-0.1)
        with pytest.raises(ValueError, match="price_version"):
            replace(good, price_version="")
        with pytest.raises(ValueError, match="routing_multiplier"):
            replace(good, routing_multiplier=0.0)


class TestBoardRegistry:
    def test_install_then_current_returns_the_quote(self) -> None:
        board = InMemoryShadowPriceBoard()
        quote = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(500.0),
            fee_rate=0.0,
            sats_base_per_1k=100.0,
            price_version="v1",
        )
        assert board.current("m", "p") is None
        board.install(quote)
        assert board.current("m", "p") is quote
        # Another pair the board has not spoken for stays None.
        assert board.current("m", "other") is None

    def test_latest_quote_wins(self) -> None:
        board = InMemoryShadowPriceBoard()
        first = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(100.0),
            fee_rate=0.0,
            sats_base_per_1k=100.0,
            price_version="v1",
        )
        second = shadow_price_quote(
            model="m",
            provider="p",
            reading=_reading(1000.0),
            fee_rate=0.0,
            sats_base_per_1k=100.0,
            price_version="v1",
        )
        board.install(first)
        board.install(second)
        assert board.current("m", "p") is second

    def test_default_board_is_lazy_and_replaceable(self) -> None:
        first = get_default_shadow_price_board()
        assert first is get_default_shadow_price_board()  # same singleton
        replacement = InMemoryShadowPriceBoard()
        set_default_shadow_price_board(replacement)
        assert get_default_shadow_price_board() is replacement
        set_default_shadow_price_board(None)
        assert get_default_shadow_price_board() is not replacement  # recreated


class _PaygoProvider(ProviderConfig):
    """A provider the router may only reach by paying overage."""

    def __init__(self, rate: float) -> None:
        super().__init__(
            status="active",
            free_tokens=0,
            overage_cost_per_1k_input=rate,
            overage_cost_per_1k_output=rate,
        )


class TestRoutingConsumesTheRealPrice:
    @staticmethod
    def _scored(provider: ProviderConfig, shadow_multiplier: float | None = None) -> ModelCandidate:
        """Score a fully over-quota provider under the board's multiplier.

        The scorer is where the board's price is applied (its
        `shadow_multiplier` rescales the paid-overage term);
        `compute_effective_cost` stays the static-rate function.
        """
        scored = score_candidate(
            "m",
            _model_cfg(),
            provider,
            Intent(task_type="chat", tier="P2"),
            RoutingConfig(),
            usage_pct=1.0,
            shadow_multiplier=shadow_multiplier,
        )
        assert scored is not None
        return scored

    def test_multiplier_scales_the_paygo_rate(self) -> None:
        provider = _PaygoProvider(0.01)
        static = self._scored(provider)
        # The static paid-overage price is exactly the pre-#2891 arithmetic.
        assert static.effective_cost == pytest.approx(OVER_QUOTA_FLOOR + 0.01)
        # Underburned supply ranks cheaper than the static rate; overburned
        # dearer. Both stay above the paygo floor (never cheaper than free).
        under = self._scored(provider, shadow_multiplier=0.2)
        over = self._scored(provider, shadow_multiplier=2.0)
        assert under.effective_cost < static.effective_cost < over.effective_cost
        assert under.effective_cost > OVER_QUOTA_FLOOR

    def test_no_multiplier_keeps_the_static_rate(self) -> None:
        provider = _PaygoProvider(0.01)
        assert self._scored(provider, shadow_multiplier=None).effective_cost == pytest.approx(
            self._scored(provider).effective_cost
        )

    def test_router_selects_the_underburned_provider(self) -> None:
        """Published quotes re-rank paid overage by the board's real price."""
        board = InMemoryShadowPriceBoard()
        set_default_shadow_price_board(board)
        cheap = shadow_price_quote(
            model="cheap-model",
            provider="underburned",
            reading=_reading(100.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        dear = shadow_price_quote(
            model="dear-model",
            provider="overburned",
            reading=_reading(1000.0),
            fee_rate=0.1,
            sats_base_per_1k=1000.0,
            price_version="v1",
        )
        board.install(cheap)
        board.install(dear)

        intent = Intent(task_type="chat", tier="P2")
        routing_cfg = RoutingConfig()
        models = {
            "cheap-model": replace(_model_cfg(), provider="underburned"),
            "dear-model": replace(_model_cfg(), provider="overburned"),
        }
        providers = {"underburned": _PaygoProvider(0.01), "overburned": _PaygoProvider(0.01)}
        selection = RouterEngine().select_with_usage(
            intent,
            models,
            providers,
            routing_cfg,
            usage_pcts={"underburned": 1.0, "overburned": 1.0},
        )
        # Identical static rates; the board's ratio decides.
        assert selection.model_id == "cheap-model"
        assert [c.model_id for c in selection.candidates] == ["cheap-model", "dear-model"]

    def test_router_without_quotes_keeps_static_ranking(self) -> None:
        intent = Intent(task_type="chat", tier="P2")
        models = {
            "cheap-model": replace(_model_cfg(), provider="underburned"),
            "dear-model": replace(_model_cfg(), provider="overburned"),
        }
        providers = {"underburned": _PaygoProvider(0.02), "overburned": _PaygoProvider(0.01)}
        selection = RouterEngine().select_with_usage(
            intent,
            models,
            providers,
            RoutingConfig(),
            usage_pcts={"underburned": 1.0, "overburned": 1.0},
        )
        # Static rates only: the cheaper rate wins, quotes or not.
        assert selection.model_id == "dear-model"


def _model_cfg():
    from maistro.types.model import ModelConfig

    return ModelConfig(quality=1.0)
