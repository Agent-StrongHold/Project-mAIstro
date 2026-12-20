"""Contract tests for maistro.providers.errors."""

from __future__ import annotations

from maistro.providers.errors import ModelNotFoundError, NoEligibleModelError


def test_provider_errors_contracts() -> None:
    not_found = ModelNotFoundError("gpt-test")
    assert not_found.name == "gpt-test"
    assert "gpt-test" in str(not_found)

    no_detail = NoEligibleModelError(budget=None, detail="")
    assert str(no_detail) == "[no_eligible_model] no eligible model for budget: None"

    with_detail = NoEligibleModelError(budget=None, detail="custom reason")
    assert str(with_detail) == "[no_eligible_model] custom reason"
