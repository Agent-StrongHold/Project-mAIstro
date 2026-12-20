"""Mutation-killing behavioral contracts for maistro.classifier.engine."""

from __future__ import annotations

from typing import Any

import pytest

from maistro.classifier.engine import ClassifierEngine, is_ambiguous
from maistro.types.config import TaskTypeConfig


def _fresh(s: str) -> str:
    return s.encode("ascii").decode("ascii")


def test_is_ambiguous_negative_scores_three_intents_and_above_threshold() -> None:
    assert is_ambiguous({"a": 1.0, "b": -2.0}) is False
    assert is_ambiguous({"a": 1.0, "b": 1.0, "c": 1.0}) is True
    assert is_ambiguous({"a": 4.0, "b": 1.0}) is False


class _SpyLLM:
    def __init__(self, reply: str | None) -> None:
        self.reply = reply
        self.calls: int = 0

    async def complete(self, **kwargs: Any) -> dict[str, Any]:
        self.calls += 1
        return {"choices": [{"message": {"content": self.reply or ""}}]}


async def test_classifier_engine_message_selection_thresholds_fallback_and_tier_bumps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task_types = {
        "aaa": TaskTypeConfig(name="aaa", keywords=["aaa_kw"], min_tier="small"),
        "automation": TaskTypeConfig(name="automation", keywords=["lamp"], min_tier="small"),
        "code": TaskTypeConfig(name="code", keywords=["alpha"], min_tier="small"),
        "chat": TaskTypeConfig(name="chat", keywords=[], min_tier="small"),
        "frontier_task": TaskTypeConfig(
            name="frontier_task", keywords=["deep"], min_tier="frontier"
        ),
    }

    # 1. Role filtering (< "user", > "user", non-interned "user") and break on LAST user message
    engine = ClassifierEngine()
    intent_last = await engine.classify(
        [
            {"role": "user", "content": "turn on the light"},
            {"role": _fresh("user"), "content": "write a function"},
            {"role": "assistant", "content": "reply"},
            {"role": "zzzz", "content": "turn on the light"},
        ],
        task_types,
    )
    assert intent_last.task_type == "code"
    assert intent_last.user_text == "write a function"

    # 2. Empty score sets exact keyword_score == 0.0; sub-threshold score falls back to "chat"
    intent_zero = await engine.classify([{"role": "user", "content": "hello there"}], task_types)
    assert intent_zero.keyword_score == 0.0
    assert intent_zero.task_type == "chat"

    intent_sub = await engine.classify([{"role": "user", "content": "alpha"}], task_types)
    assert intent_sub.keyword_score == 1.0
    assert intent_sub.task_type == "chat"

    # 3. LLM fallback gating: exact 3.0, > 3.0, empty user_text -> NEVER call LLM
    spy = _SpyLLM("code")
    llm_calls: list[str] = []

    async def fake_llm_classify(text: str, _llm: Any, _model: str) -> str | None:
        llm_calls.append(text)
        return spy.reply

    monkeypatch.setattr("maistro.classifier.llm_fallback.llm_classify", fake_llm_classify)
    engine_llm = ClassifierEngine(llm_client=spy)  # type: ignore[arg-type]

    # Exact threshold 3.0 -> keywords win, LLM not called
    i_eq = await engine_llm.classify([{"role": "user", "content": "write a function"}], task_types)
    assert i_eq.task_type == "code" and i_eq.classified_by == "keywords"
    assert llm_calls == []

    # Above threshold 4.0 -> keywords win, LLM not called
    i_gt = await engine_llm.classify(
        [{"role": "user", "content": "write a function alpha"}], task_types
    )
    assert i_gt.task_type == "code" and i_gt.classified_by == "keywords"
    assert llm_calls == []

    # Empty user text -> LLM not called
    await engine_llm.classify([{"role": "assistant", "content": "only assistant"}], task_types)
    assert llm_calls == []

    # LLM returns unknown task_type not in task_types -> ignored (and -> or kill)
    spy.reply = "nonexistent_task"
    i_unknown = await engine_llm.classify([{"role": "user", "content": "ambiguous"}], task_types)
    assert i_unknown.task_type == "chat"
    assert i_unknown.classified_by == "keywords"

    # 4. Automation tier bump vs non-automation (< and > "automation") + fresh non-interned "automation"
    long_non_complex = "turn off living room lamp kitchen bedroom hallway porch garage"
    spy.reply = _fresh("automation")
    i_auto = await engine_llm.classify([{"role": "user", "content": long_non_complex}], task_types)
    assert i_auto.task_type == "automation"
    assert i_auto.min_tier == "medium"

    spy.reply = _fresh("aaa")
    i_aaa = await engine_llm.classify([{"role": "user", "content": long_non_complex}], task_types)
    assert i_aaa.task_type == "aaa"
    assert i_aaa.min_tier == "small"

    spy.reply = _fresh("code")
    i_code_long = await engine_llm.classify(
        [{"role": "user", "content": long_non_complex}], task_types
    )
    assert i_code_long.task_type == "code"
    assert i_code_long.min_tier == "small"

    # 5. Complex tier bump preserves frontier (never downgrades frontier to large)
    complex_text = " ".join(["word"] * 210)
    spy.reply = "frontier_task"
    i_frontier = await engine_llm.classify([{"role": "user", "content": complex_text}], task_types)
    assert i_frontier.complexity == "complex"
    assert i_frontier.min_tier == "frontier"

    # Simple task does NOT bump small -> large (kills complexity == "complex" or ...)
    i_simple = await engine.classify([{"role": "user", "content": "hi"}], task_types)
    assert i_simple.complexity == "simple"
    assert i_simple.min_tier == "small"
