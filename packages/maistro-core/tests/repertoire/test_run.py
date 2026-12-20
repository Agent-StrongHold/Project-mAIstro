"""Contract tests for maistro.repertoire.run."""

from __future__ import annotations

import inspect
from typing import Any

import pytest

from maistro.repertoire.run import repertoire_run
from maistro.repertoire.types import RehearsalFailed, Verdict


class _FakeRepertoire:
    def __init__(self, *, recalled: str | None, ok: bool) -> None:
        self.recalled = recalled
        self.ok = ok
        self.composed: list[tuple[str, str]] = []

    def class_of(self, inp: str) -> str:
        return f"cls:{inp}"

    def recall(self, input_class: str) -> str | None:
        return self.recalled

    def nearest(self, input_class: str) -> list[str]:
        return [f"prior:{input_class}"]

    def improvise(self, inp: str, priors: list[str]) -> str:
        return f"improvised:{inp}:{priors[0]}"

    def rehearse(self, candidate: str) -> Verdict:
        return Verdict(ok=self.ok, reason="" if self.ok else "bad")

    def compose(self, candidate: str, input_class: str) -> None:
        self.composed.append((candidate, input_class))


class _FixedGate:
    def __init__(self, perform: bool) -> None:
        self.perform = perform

    def should_perform(self, entry: Any, *, stakes: float) -> bool:
        return self.perform


async def test_repertoire_run_contracts() -> None:
    sig = inspect.signature(repertoire_run)
    assert sig.parameters["stakes"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["gate"].kind is inspect.Parameter.KEYWORD_ONLY

    # Recall + gate accepts -> returns recalled without improvising/composing
    rep_hit = _FakeRepertoire(recalled="cached", ok=True)
    assert await repertoire_run(rep_hit, "x", stakes=0.5, gate=_FixedGate(True)) == "cached"
    assert rep_hit.composed == []

    # Recall + gate rejects -> improvises, rehearses, composes
    rep_reject = _FakeRepertoire(recalled="cached", ok=True)
    out = await repertoire_run(rep_reject, "x", stakes=0.9, gate=_FixedGate(False))
    assert out == "improvised:x:prior:cls:x"
    assert rep_reject.composed == [("improvised:x:prior:cls:x", "cls:x")]

    # Recall miss + rehearsal fails -> raises RehearsalFailed
    rep_fail = _FakeRepertoire(recalled=None, ok=False)
    with pytest.raises(RehearsalFailed, match="bad"):
        await repertoire_run(rep_fail, "y", stakes=0.1, gate=_FixedGate(True))
    assert rep_fail.composed == []
