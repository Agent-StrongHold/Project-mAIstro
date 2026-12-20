"""Contract tests for maistro.repertoire.types."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro.repertoire.types import PerformGate, RehearsalFailed, Verdict


def test_repertoire_types_contracts() -> None:
    verdict = Verdict(ok=False)
    assert verdict.reason == ""
    with pytest.raises(FrozenInstanceError):
        verdict.ok = True  # type: ignore[misc]

    exc_default = RehearsalFailed(Verdict(ok=False, reason=""))
    assert str(exc_default) == "rehearsal failed"
    assert exc_default.verdict.ok is False

    exc_custom = RehearsalFailed(Verdict(ok=False, reason="unsafe output"))
    assert str(exc_custom) == "unsafe output"

    sig = inspect.signature(PerformGate.should_perform)
    assert sig.parameters["stakes"].kind is inspect.Parameter.KEYWORD_ONLY
