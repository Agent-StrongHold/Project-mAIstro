"""Scar-5 contract tests: provider bindings are provisioning-mandatory.

#2625 scar 5: the dead-gateway bypass — a misconfigured proxy silently
funneled ALL model traffic to one provider. Every test here fails if an unset
binding field can be provisioned or if a default fill exists.
"""

from __future__ import annotations

import dataclasses

import pytest

from maistro.factory.bindings import FamilyBinding, binding_is_provisionable

pytestmark = [
    pytest.mark.contract("behavioral"),
    pytest.mark.scope("unit"),
]


def test_filled_binding_is_provisionable() -> None:
    binding = FamilyBinding(family="reasoning", provider="gateway-b", model_ref="r1")

    verdict = binding_is_provisionable(binding)

    assert verdict.ok is True
    assert "gateway-b" in verdict.reason


@pytest.mark.parametrize(
    "field_to_empty",
    ["provider", "family", "model_ref"],
)
def test_any_empty_field_refuses_provisioning(field_to_empty: str) -> None:
    """No field has a fill-in default: empty means refused, never resolved."""
    fields = {
        "family": "reasoning",
        "provider": "gateway-b",
        "model_ref": "r1",
    }
    fields[field_to_empty] = ""
    binding = FamilyBinding(**fields)

    verdict = binding_is_provisionable(binding)

    assert verdict.ok is False


def test_empty_provider_names_the_dead_gateway_class() -> None:
    """The empty-provider refusal must explain the funnel it prevents."""
    binding = FamilyBinding(family="reasoning", provider="", model_ref="r1")

    verdict = binding_is_provisionable(binding)

    assert verdict.ok is False
    assert "silently funnel" in verdict.reason


def test_binding_has_no_default_provider_to_fill_with() -> None:
    """Structural: the dataclass declares no defaults at all.

    The scar was a bootstrap default filling an unset provider. This fails if
    anyone adds a field default to ``FamilyBinding``.
    """
    for field_info in dataclasses.fields(FamilyBinding):
        assert field_info.default is dataclasses.MISSING
        assert field_info.default_factory is dataclasses.MISSING
