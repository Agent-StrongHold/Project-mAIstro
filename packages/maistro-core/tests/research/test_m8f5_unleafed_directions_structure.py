"""M8-F5 structural probes — the never-leafed epic directions (E/F/G/I/J).

Slice #2979 (`unleafed-directions-disposition`) of epic #905. The five
directions E/F/G/I/J ended as WATCH leaves in their research notes
(``docs/research/905-direction-*.md``); this module pins the *structural
claims* those notes rest on, so they cannot silently rot:

* **F (quantization)** — a quantized/LoRA-specialized variant is a *distinct
  registry entry* and needs no ``ModelMetadata`` schema change: same-family
  fleets load through the YAML path, budget ceilings elect the variant,
  availability is per-entry, fallback chains reach the variant, and ``scope``
  can confine selection to the variant family.
* **G (LoRA pin routing)** — a Binding pin names exactly the specialized
  entry; the pin must never consult the router and never falls back to a
  sibling registry entry when unavailable. (The general pin edges are already
  pinned in ``tests/capabilities/test_model_chat_egress.py``; the probe here
  adds the variant-specific no-silent-fallback case.)
* **J (small-model classifiers)** — the shipped container wires
  ``ClassifierEngine()`` with no LLM client, so the shipped classification
  pipeline is keyword-only: ambiguous input keeps the keyword result with
  zero model calls, and nothing in shipped behavior costs an LLM fallback
  call for a small-model router to save.

These are structural/behavioral probes of reachable production code. They
measure no model, no provider, and no quality: every number here is registry
or pipeline mechanics, never evidence about real models (the honesty rule the
M8-F notes carry). No routing authority, execution authority, or egress
boundary is changed by this module.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from maistro.capabilities.binding import Binding
from maistro.capabilities.model_chat import resolve_model_chat_provider
from maistro.capabilities.types import Unavailable
from maistro.classifier.engine import LLM_FALLBACK_THRESHOLD, ClassifierEngine
from maistro.providers.config import load_provider_registry
from maistro.providers.errors import ModelNotFoundError, NoEligibleModelError
from maistro.providers.router import CostAwareRouter
from maistro.providers.types import RouterBudget, RoutingTask

# ── F — variants as distinct registry entries, zero schema change ────────────


_VARIANT_FLEET_YAML = textwrap.dedent(
    """\
    models:
      - name: qwen2.5:7b
        provider: local
        cost_input: 0.0
        cost_output: 0.0
        latency_p50_ms: 900
        tier: balanced
        max_tokens: 32768
        fallback:
          - qwen2.5:7b-q4_K_M
      - name: qwen2.5:7b-q4_K_M
        provider: local
        cost_input: 0.0
        cost_output: 0.0
        latency_p50_ms: 350
        tier: balanced
        max_tokens: 32768
      - name: qwen2.5:7b-support-lora
        provider: local
        cost_input: 0.0
        cost_output: 0.0
        latency_p50_ms: 950
        tier: balanced
        max_tokens: 32768
    embeddings: []
    """
)


@pytest.fixture
def variant_registry(tmp_path: Path):
    cfg = tmp_path / "providers.yaml"
    cfg.write_text(_VARIANT_FLEET_YAML, encoding="utf-8")
    return load_provider_registry(cfg)


class TestVariantFleetRegistryMechanics:
    """F1-F4: the leaf's mechanism, end to end through the shipped YAML path."""

    async def test_same_family_variants_load_as_distinct_entries(self, variant_registry) -> None:
        """F1 — parent, quantized variant, LoRA variant: three independent rows."""

        parent = await variant_registry.get_model("qwen2.5:7b")
        quantized = await variant_registry.get_model("qwen2.5:7b-q4_K_M")
        specialized = await variant_registry.get_model("qwen2.5:7b-support-lora")

        assert parent.latency_p50_ms == 900
        assert quantized.latency_p50_ms == 350
        assert specialized.latency_p50_ms == 950
        # Distinct entries, each carrying its own scalars — no schema change
        # was needed to express any of them.
        assert len({parent.name, quantized.name, specialized.name}) == 3
        assert parent.fallback_to == ("qwen2.5:7b-q4_K_M",)

    async def test_budget_ceiling_elects_the_variant_over_the_parent(
        self, variant_registry
    ) -> None:
        """F2 — the variant is independently selectable when its scalars fit."""

        router = CostAwareRouter(variant_registry)
        # All three entries cost 0, so cost cannot separate them; a latency
        # ceiling does: only the quantized variant (350 ms) fits under 400 ms.
        budget = RouterBudget(max_latency_ms=400)
        selected = await router.select(RoutingTask(task_type="general"), budget)
        assert selected.name == "qwen2.5:7b-q4_K_M"

    async def test_variant_unavailability_reroutes_without_touching_the_parent(
        self, variant_registry
    ) -> None:
        """F3a — availability is per-entry; the parent stays routable."""

        variant_registry.mark_unavailable("qwen2.5:7b-q4_K_M")
        router = CostAwareRouter(variant_registry)
        budget = RouterBudget(max_latency_ms=400)

        # The only sub-400ms entry is down: an unpinned request refuses rather
        # than silently widening the budget to the slower parent.
        with pytest.raises(NoEligibleModelError):
            await router.select(RoutingTask(task_type="general"), budget)

        # Restoring the variant restores selection — no cross-entry state.
        variant_registry.mark_available("qwen2.5:7b-q4_K_M")
        selected = await router.select(RoutingTask(task_type="general"), budget)
        assert selected.name == "qwen2.5:7b-q4_K_M"

    async def test_variant_is_reachable_through_the_parent_fallback_chain(
        self, variant_registry
    ) -> None:
        """F3b — a fleet policy can reach the variant via declared chains."""

        router = CostAwareRouter(variant_registry)
        chain = await router.fallback_chain("qwen2.5:7b")
        assert [m.name for m in chain] == ["qwen2.5:7b", "qwen2.5:7b-q4_K_M"]

        variant_registry.mark_unavailable("qwen2.5:7b")
        selected = await router.select(RoutingTask(task_type="general"), None)
        assert selected.name == "qwen2.5:7b-q4_K_M"

    async def test_scope_confines_selection_to_the_variant_family(self, variant_registry) -> None:
        """F4 — scope is a constraint, never a widening."""

        router = CostAwareRouter(variant_registry)
        scope = frozenset({"qwen2.5:7b-q4_K_M", "qwen2.5:7b-support-lora"})
        selected = await router.select(RoutingTask(task_type="general"), None, scope)
        assert selected.name in scope

        with pytest.raises(NoEligibleModelError):
            await router.select(RoutingTask(task_type="general"), None, frozenset())


# ── G — a Binding pin names the specialized entry, never a sibling ───────────


class TestSpecializedVariantPinRouting:
    async def test_pinned_specialized_variant_never_falls_back_to_sibling(
        self, variant_registry, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A pinned LoRA variant that is down refuses; the sibling entries in
        the registry must never silently absorb the traffic."""

        from unittest.mock import AsyncMock

        variant_registry.mark_unavailable("qwen2.5:7b-support-lora")
        router = CostAwareRouter(variant_registry)
        monkeypatch.setattr(
            router, "select", AsyncMock(side_effect=AssertionError("a pin must not use the router"))
        )
        resolve = resolve_model_chat_provider(variant_registry, router)
        binding = Binding(
            capability="model.chat",
            workspace_id="w1",
            project_id="p1",
            provider_name="qwen2.5:7b-support-lora",
        )

        resolved = await resolve(binding)

        assert isinstance(resolved, Unavailable)
        assert "does not fall back" in resolved.reason

    async def test_unknown_variant_pin_fails_closed_with_registration_guidance(
        self, variant_registry
    ) -> None:
        """A pin is registry authority: an unregistered variant name refuses
        with the registration guidance instead of resolving to air."""

        resolve = resolve_model_chat_provider(variant_registry, CostAwareRouter(variant_registry))
        binding = Binding(
            capability="model.chat",
            workspace_id="w1",
            project_id="p1",
            provider_name="qwen2.5:7b-never-registered-lora",
        )

        resolved = await resolve(binding)

        assert isinstance(resolved, Unavailable)
        assert "register its metadata" in resolved.reason

        # And the registry really does not hold that name.
        with pytest.raises(ModelNotFoundError):
            await variant_registry.get_model("qwen2.5:7b-never-registered-lora")


# ── J — shipped classification is keyword-only (inert LLM fallback) ─────────


class TestClassifierKeywordOnlyShippedBehavior:
    async def test_shipped_default_engine_keeps_keyword_result_on_ambiguous_input(self) -> None:
        """The shipped container wires ClassifierEngine() with no LLM client
        (container.py:3180), so ambiguous input must keep the keyword result
        with zero model calls — there is no fallback cost to save."""

        from maistro.types.config import TaskTypeConfig

        engine = ClassifierEngine()
        task_types = {
            "code": TaskTypeConfig(keywords=["python", "debug", "code"]),
            "creative": TaskTypeConfig(keywords=["poem", "story", "creative"]),
        }
        intent = await engine.classify(
            [{"role": "user", "content": "maybe write some code, or a poem, not sure"}],
            task_types=task_types,
        )

        assert intent.classified_by == "keywords"
        # Two intents scored positive (code, poem), neither reached the
        # threshold — ambiguous by the engine's own rule. With no LLM client
        # wired, the keyword default is retained: task_type "chat", and no
        # model was consulted to resolve the ambiguity.
        assert intent.task_type == "chat"
        assert intent.keyword_score < LLM_FALLBACK_THRESHOLD

    def test_threshold_matches_the_engine_declared_constant(self) -> None:
        """The ambiguity threshold the leaf question names is the shipped
        constant, and the engine's ambiguity rule reads exactly two positive
        scores with none reaching it."""

        from maistro.classifier.engine import is_ambiguous

        assert LLM_FALLBACK_THRESHOLD == 3.0
        assert is_ambiguous({"code": LLM_FALLBACK_THRESHOLD - 0.1, "creative": 0.5})
        assert not is_ambiguous({"code": LLM_FALLBACK_THRESHOLD, "creative": 0.5})
