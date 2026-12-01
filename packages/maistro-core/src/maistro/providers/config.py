"""YAML config loader for provider model definitions (SPEC-070226-cb8d)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from maistro.providers.errors import ProviderConfigError
from maistro.providers.registry import InMemoryProviderRegistry
from maistro.providers.types import EmbeddingModelMetadata, ModelMetadata, ModelTier

_VALID_TIERS: frozenset[str] = frozenset({"fast", "balanced", "powerful"})


def _require(entry: dict[str, Any], key: str, section: str) -> Any:
    if key not in entry:
        msg = f"{section} entry missing required key {key!r}: {entry}"
        raise ProviderConfigError(msg)
    return entry[key]


def _parse_model(entry: Any) -> ModelMetadata:
    if not isinstance(entry, dict):
        msg = f"models entry must be a mapping, got: {entry!r}"
        raise ProviderConfigError(msg)
    tier = str(entry.get("tier", "balanced"))
    if tier not in _VALID_TIERS:
        msg = f"invalid tier {tier!r} for model {entry.get('name')!r}"
        raise ProviderConfigError(msg)
    tier_literal: ModelTier = tier  # type: ignore[assignment]
    fallback = entry.get("fallback", [])
    if not isinstance(fallback, list):
        msg = f"fallback must be a list for model {entry.get('name')!r}"
        raise ProviderConfigError(msg)
    try:
        return ModelMetadata(
            name=str(_require(entry, "name", "models")),
            provider=str(_require(entry, "provider", "models")),
            cost_per_1k_input=float(_require(entry, "cost_input", "models")),
            cost_per_1k_output=float(_require(entry, "cost_output", "models")),
            latency_p50_ms=int(_require(entry, "latency_p50_ms", "models")),
            tier=tier_literal,
            reasoning_capable=bool(entry.get("reasoning", False)),
            max_tokens=int(entry.get("max_tokens", 4096)),
            fallback_to=tuple(str(f) for f in fallback),
        )
    except (TypeError, ValueError) as exc:
        msg = f"invalid model entry {entry.get('name')!r}: {exc}"
        raise ProviderConfigError(msg) from exc


def _parse_embedding(entry: Any) -> EmbeddingModelMetadata:
    if not isinstance(entry, dict):
        msg = f"embeddings entry must be a mapping, got: {entry!r}"
        raise ProviderConfigError(msg)
    try:
        return EmbeddingModelMetadata(
            name=str(_require(entry, "name", "embeddings")),
            provider=str(_require(entry, "provider", "embeddings")),
            dimension=int(_require(entry, "dimension", "embeddings")),
            cost_per_1k_tokens=float(_require(entry, "cost_per_1k", "embeddings")),
            max_input_tokens=int(entry.get("max_input_tokens", 8192)),
        )
    except (TypeError, ValueError) as exc:
        msg = f"invalid embeddings entry {entry.get('name')!r}: {exc}"
        raise ProviderConfigError(msg) from exc


def load_provider_config(
    path: str | Path,
) -> tuple[list[ModelMetadata], list[EmbeddingModelMetadata]]:
    """Load and validate model/embedding definitions from a YAML file."""
    text = Path(path).read_text(encoding="utf-8")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        msg = f"invalid YAML in provider config {path}: {exc}"
        raise ProviderConfigError(msg) from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        msg = f"provider config root must be a mapping: {path}"
        raise ProviderConfigError(msg)

    models_raw = raw.get("models", [])
    embeddings_raw = raw.get("embeddings", [])
    if not isinstance(models_raw, list) or not isinstance(embeddings_raw, list):
        msg = f"'models' and 'embeddings' must be lists: {path}"
        raise ProviderConfigError(msg)

    return (
        [_parse_model(entry) for entry in models_raw],
        [_parse_embedding(entry) for entry in embeddings_raw],
    )


def load_provider_registry(path: str | Path) -> InMemoryProviderRegistry:
    """Convenience: YAML config file -> populated InMemoryProviderRegistry."""
    models, embeddings = load_provider_config(path)
    return InMemoryProviderRegistry(models=models, embedding_models=embeddings)


@dataclass(frozen=True)
class QuotaAllocationSpec:
    """One declared provider-plan quota allocation from ``providers.yaml`` (#2614).

    The allocation *data* a deployment populates its canonical quota boundary
    from — plan credits, concurrency cap, and the provider's off-peak discount
    window. This loader parses and validates the declared numbers; registering
    the resulting :class:`~maistro.quota.invocation_quota.QuotaBudget` rows on
    the quota boundary stays the deployment's explicit act, so no config file
    ever self-authorizes enforcement.
    """

    provider: str
    plan: str
    #: Plan credits over one allocation period. Mapped onto QuotaBudget's
    #: ``requests`` unit: one plan credit is consumed per model invocation,
    #: which is how the provider plan meters usage (token-metered plans
    #: should declare ``unit: tokens`` and a token limit instead).
    credits_limit: int
    unit: str = "requests"
    #: Provider-side cap on simultaneous in-flight invocations for this plan.
    concurrency_cap: int = 0
    #: Off-peak discount window in the plan's timezone, ``"HH:MM-HH:MM"``.
    #: Informational — it prices scheduling, it is not enforcement — but a
    #: malformed window is a config error, so it is validated at boot.
    discount_window: str = ""
    discount_timezone: str = ""
    #: Allocation period in whole days, counted from the budget period start.
    period_days: int = 1

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.plan.strip():
            msg = f"quota allocation needs non-empty provider and plan: {self!r}"
            raise ProviderConfigError(msg)
        if self.credits_limit <= 0:
            msg = f"quota allocation {self.provider}/{self.plan} credits_limit must be positive"
            raise ProviderConfigError(msg)
        if self.unit not in ("requests", "tokens"):
            msg = (
                f"quota allocation {self.provider}/{self.plan} has unknown unit "
                f"{self.unit!r} (requests or tokens)"
            )
            raise ProviderConfigError(msg)
        if self.concurrency_cap < 0 or self.period_days <= 0:
            msg = f"quota allocation {self.provider}/{self.plan} has invalid cap/period"
            raise ProviderConfigError(msg)
        if self.discount_window:
            _validate_discount_window(self.discount_window, self.discount_timezone, self)


def _parse_quota_allocation(entry: Any) -> QuotaAllocationSpec:
    if not isinstance(entry, dict):
        msg = f"quota_allocations entry must be a mapping, got: {entry!r}"
        raise ProviderConfigError(msg)
    try:
        return QuotaAllocationSpec(
            provider=str(_require(entry, "provider", "quota_allocations")),
            plan=str(_require(entry, "plan", "quota_allocations")),
            credits_limit=int(_require(entry, "credits_limit", "quota_allocations")),
            unit=str(entry.get("unit", "requests")),
            concurrency_cap=int(entry.get("concurrency_cap", 0)),
            discount_window=str(entry.get("discount_window", "")),
            discount_timezone=str(entry.get("discount_timezone", "")),
            period_days=int(entry.get("period_days", 1)),
        )
    except (TypeError, ValueError) as exc:
        msg = f"invalid quota allocation {entry.get('provider')!r}/{entry.get('plan')!r}: {exc}"
        raise ProviderConfigError(msg) from exc


def load_quota_allocations(path: str | Path) -> tuple[QuotaAllocationSpec, ...]:
    """Load the declared ``quota_allocations`` section from a provider config.

    Returns the parsed specs in file order; a file without the section yields
    an empty tuple (allocation is opt-in, never implied by model entries).
    """
    text = Path(path).read_text(encoding="utf-8")
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        msg = f"invalid YAML in provider config {path}: {exc}"
        raise ProviderConfigError(msg) from exc
    if not isinstance(raw, dict):
        return ()
    allocations = raw.get("quota_allocations", [])
    if not isinstance(allocations, list):
        msg = f"'quota_allocations' must be a list: {path}"
        raise ProviderConfigError(msg)
    return tuple(_parse_quota_allocation(entry) for entry in allocations)


def _validate_discount_window(window: str, timezone: str, spec: QuotaAllocationSpec) -> None:
    """A declared discount window is scheduling metadata, not enforcement —
    but a malformed one is config corruption, so it is rejected at parse time
    with the same fail-fast contract as the rest of the file."""
    parts = window.split("-")
    if len(parts) != 2 or any(len(p) != 5 or p[2] != ":" for p in parts):
        msg = (
            f"quota allocation {spec.provider}/{spec.plan} discount_window must be "
            f"'HH:MM-HH:MM', got {window!r}"
        )
        raise ProviderConfigError(msg)
    for part in parts:
        try:
            hour, minute = int(part[:2]), int(part[3:])
        except ValueError as exc:
            msg = f"quota allocation {spec.provider}/{spec.plan} discount_window {window!r} is not numeric"
            raise ProviderConfigError(msg) from exc
        if not (0 <= hour < 24 and 0 <= minute < 60):
            msg = f"quota allocation {spec.provider}/{spec.plan} discount_window {window!r} is out of range"
            raise ProviderConfigError(msg)
    if not timezone.strip():
        msg = (
            f"quota allocation {spec.provider}/{spec.plan} declares discount_window "
            f"{window!r} without discount_timezone"
        )
        raise ProviderConfigError(msg)
