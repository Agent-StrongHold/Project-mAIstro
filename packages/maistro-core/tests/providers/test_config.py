"""Tests for the YAML provider config loader."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from maistro.providers import (
    ProviderConfigError,
    load_provider_config,
    load_provider_registry,
)
from maistro.providers.config import QuotaAllocationSpec, load_quota_allocations

if TYPE_CHECKING:
    from pathlib import Path

VALID_YAML = """
models:
  - name: claude-3-opus
    provider: anthropic
    tier: powerful
    cost_input: 0.15
    cost_output: 0.75
    latency_p50_ms: 800
    reasoning: true
    fallback: [gpt-4-turbo]

  - name: gpt-4-turbo
    provider: openai
    tier: powerful
    cost_input: 0.03
    cost_output: 0.06
    latency_p50_ms: 1200
    reasoning: false
    fallback: [gpt-3.5-turbo]

embeddings:
  - name: text-embedding-ada-002
    provider: openai
    dimension: 1536
    cost_per_1k: 0.0001
"""


def _write(tmp_path: Path, content: str) -> Path:
    p = tmp_path / "providers.yaml"
    p.write_text(content, encoding="utf-8")
    return p


class TestLoadProviderConfig:
    def test_loads_models_and_embeddings(self, tmp_path: Path) -> None:
        models, embeddings = load_provider_config(_write(tmp_path, VALID_YAML))
        assert [m.name for m in models] == ["claude-3-opus", "gpt-4-turbo"]
        opus = models[0]
        assert opus.provider == "anthropic"
        assert opus.tier == "powerful"
        assert opus.cost_per_1k_input == 0.15
        assert opus.cost_per_1k_output == 0.75
        assert opus.latency_p50_ms == 800
        assert opus.reasoning_capable is True
        assert opus.fallback_to == ("gpt-4-turbo",)
        assert len(embeddings) == 1
        assert embeddings[0].dimension == 1536
        assert embeddings[0].cost_per_1k_tokens == 0.0001

    def test_defaults_applied(self, tmp_path: Path) -> None:
        models, _ = load_provider_config(
            _write(
                tmp_path,
                "models:\n"
                "  - name: m\n"
                "    provider: p\n"
                "    cost_input: 0.1\n"
                "    cost_output: 0.2\n"
                "    latency_p50_ms: 100\n",
            ),
        )
        m = models[0]
        assert m.tier == "balanced"
        assert m.reasoning_capable is False
        assert m.max_tokens == 4096
        assert m.fallback_to == ()

    def test_empty_file_yields_empty_lists(self, tmp_path: Path) -> None:
        assert load_provider_config(_write(tmp_path, "")) == ([], [])

    def test_missing_required_key_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="cost_input"):
            load_provider_config(
                _write(
                    tmp_path,
                    "models:\n  - name: m\n    provider: p\n"
                    "    cost_output: 0.2\n    latency_p50_ms: 100\n",
                ),
            )

    def test_invalid_tier_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="tier"):
            load_provider_config(
                _write(
                    tmp_path,
                    "models:\n  - name: m\n    provider: p\n    tier: mega\n"
                    "    cost_input: 0.1\n    cost_output: 0.2\n    latency_p50_ms: 100\n",
                ),
            )

    def test_non_mapping_root_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="mapping"):
            load_provider_config(_write(tmp_path, "- just\n- a\n- list\n"))

    def test_invalid_yaml_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="invalid YAML"):
            load_provider_config(_write(tmp_path, "models: [unclosed\n  - oops: {"))

    def test_non_numeric_cost_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError):
            load_provider_config(
                _write(
                    tmp_path,
                    "models:\n  - name: m\n    provider: p\n"
                    "    cost_input: cheap\n    cost_output: 0.2\n    latency_p50_ms: 100\n",
                ),
            )


class TestLoadProviderRegistry:
    async def test_registry_is_populated(self, tmp_path: Path) -> None:
        registry = load_provider_registry(_write(tmp_path, VALID_YAML))
        assert (await registry.get_model("claude-3-opus")).provider == "anthropic"
        assert (await registry.get_embedding_model("text-embedding-ada-002")).dimension == 1536

    def test_provider_config_mutation_contracts(self, tmp_path: Path) -> None:
        # L64: default embedding max_input_tokens == 8192
        _, embeddings = load_provider_config(_write(tmp_path, VALID_YAML))
        assert embeddings[0].max_input_tokens == 8192

        # L66: _parse_embedding wraps both TypeError (dimension: null) and ValueError (dimension: bad)
        with pytest.raises(ProviderConfigError, match="invalid embeddings entry"):
            load_provider_config(
                _write(
                    tmp_path,
                    "embeddings:\n  - name: e1\n    provider: p\n    dimension: null\n    cost_per_1k: 0.1\n",
                )
            )
        with pytest.raises(ProviderConfigError, match="invalid embeddings entry"):
            load_provider_config(
                _write(
                    tmp_path,
                    "embeddings:\n  - name: e1\n    provider: p\n    dimension: not-an-int\n    cost_per_1k: 0.1\n",
                )
            )

        # L89: models non-list with valid embeddings list (kills or -> and)
        with pytest.raises(ProviderConfigError, match="must be lists"):
            load_provider_config(_write(tmp_path, "models: nope\nembeddings: []\n"))
        with pytest.raises(ProviderConfigError, match="must be lists"):
            load_provider_config(_write(tmp_path, "models: []\nembeddings: nope\n"))


class TestQuotaAllocations:
    """``quota_allocations`` (#2614): declared provider-plan quota specs parse
    and validate at boot. The declared numbers are allocation *data* — a
    deployment registers the budgets explicitly — but a malformed declaration
    is config corruption and must fail with ProviderConfigError here, the same
    fail-fast contract as the models/embeddings sections above."""

    QUOTA_YAML = """
models: []
quota_allocations:
  - provider: qwen
    plan: token-plan-individual
    credits_limit: 45000
    concurrency_cap: 3
    discount_window: '22:00-08:00'
    discount_timezone: Asia/Shanghai
"""

    def test_loads_the_declared_allocation(self, tmp_path: Path) -> None:
        (spec,) = load_quota_allocations(_write(tmp_path, self.QUOTA_YAML))
        assert spec.provider == "qwen"
        assert spec.plan == "token-plan-individual"
        assert spec.credits_limit == 45_000
        assert spec.unit == "requests"
        assert spec.concurrency_cap == 3
        assert spec.period_days == 1
        assert spec.discount_window == "22:00-08:00"
        assert spec.discount_timezone == "Asia/Shanghai"

    def test_spec_without_a_window_is_valid_with_defaults(self) -> None:
        spec = QuotaAllocationSpec(provider="qwen", plan="token-plan", credits_limit=1)
        assert spec.unit == "requests"
        assert spec.concurrency_cap == 0
        assert spec.period_days == 1
        assert spec.discount_window == ""

    def test_missing_section_yields_no_allocation(self, tmp_path: Path) -> None:
        assert load_quota_allocations(_write(tmp_path, VALID_YAML)) == ()

    def test_non_mapping_root_yields_no_allocation(self, tmp_path: Path) -> None:
        assert load_quota_allocations(_write(tmp_path, "- just\n- a\n- list\n")) == ()

    def test_invalid_yaml_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="invalid YAML"):
            load_quota_allocations(_write(tmp_path, "quota_allocations: [unclosed\n  - {"))

    def test_section_of_wrong_type_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="'quota_allocations' must be a list"):
            load_quota_allocations(_write(tmp_path, "quota_allocations: token-plan\n"))

    def test_non_mapping_entry_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="must be a mapping"):
            load_quota_allocations(_write(tmp_path, "quota_allocations:\n  - just-a-string\n"))

    def test_non_numeric_credits_limit_raises(self, tmp_path: Path) -> None:
        with pytest.raises(ProviderConfigError, match="invalid quota allocation"):
            load_quota_allocations(
                _write(
                    tmp_path,
                    "quota_allocations:\n"
                    "  - provider: qwen\n"
                    "    plan: token-plan\n"
                    "    credits_limit: lots\n",
                )
            )

    def test_blank_provider_or_plan_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="non-empty provider and plan"):
            QuotaAllocationSpec(provider="  ", plan="token-plan", credits_limit=1)
        with pytest.raises(ProviderConfigError, match="non-empty provider and plan"):
            QuotaAllocationSpec(provider="qwen", plan="", credits_limit=1)

    def test_non_positive_credits_limit_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="credits_limit must be positive"):
            QuotaAllocationSpec(provider="qwen", plan="token-plan", credits_limit=0)

    def test_unknown_unit_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="unknown unit"):
            QuotaAllocationSpec(
                provider="qwen", plan="token-plan", credits_limit=1, unit="gpu-hours"
            )

    def test_invalid_concurrency_cap_or_period_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="invalid cap/period"):
            QuotaAllocationSpec(
                provider="qwen", plan="token-plan", credits_limit=1, concurrency_cap=-1
            )
        with pytest.raises(ProviderConfigError, match="invalid cap/period"):
            QuotaAllocationSpec(provider="qwen", plan="token-plan", credits_limit=1, period_days=0)

    def test_malformed_window_shape_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="discount_window must be"):
            QuotaAllocationSpec(
                provider="qwen",
                plan="token-plan",
                credits_limit=1,
                discount_window="2200-0800",
                discount_timezone="Asia/Shanghai",
            )

    def test_non_numeric_window_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="is not numeric"):
            QuotaAllocationSpec(
                provider="qwen",
                plan="token-plan",
                credits_limit=1,
                discount_window="AB:CD-EF:GH",
                discount_timezone="Asia/Shanghai",
            )

    def test_out_of_range_window_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="out of range"):
            QuotaAllocationSpec(
                provider="qwen",
                plan="token-plan",
                credits_limit=1,
                discount_window="25:00-08:00",
                discount_timezone="Asia/Shanghai",
            )
        with pytest.raises(ProviderConfigError, match="out of range"):
            QuotaAllocationSpec(
                provider="qwen",
                plan="token-plan",
                credits_limit=1,
                discount_window="22:60-08:00",
                discount_timezone="Asia/Shanghai",
            )

    def test_window_without_timezone_raises(self) -> None:
        with pytest.raises(ProviderConfigError, match="without discount_timezone"):
            QuotaAllocationSpec(
                provider="qwen",
                plan="token-plan",
                credits_limit=1,
                discount_window="22:00-08:00",
            )
