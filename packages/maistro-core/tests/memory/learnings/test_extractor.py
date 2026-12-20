"""Coverage for memory/learnings/extractor.py."""

from __future__ import annotations

from typing import Any

from maistro.memory.learnings.extractor import (
    RCAExtractor,
    ToolCorrectionExtractor,
    _parse_rca_output,
)
from maistro.memory.types import MemoryScope


def test_parse_rca_output_extracts_category_and_prevention() -> None:
    text = "CATEGORY: rate_limit\nROOT CAUSE: too many requests\nPREVENTION: add backoff"
    category, prevention = _parse_rca_output(text)
    assert category == "rate_limit"
    assert prevention == "add backoff"


def test_parse_rca_output_defaults_unrecognized_category_to_unknown() -> None:
    text = "CATEGORY: not_a_real_category\nPREVENTION: x"
    category, _ = _parse_rca_output(text)
    assert category == "unknown"


def test_parse_rca_output_defaults_when_no_lines_match() -> None:
    category, prevention = _parse_rca_output("nothing useful here")
    assert category == "unknown"
    assert prevention == ""


def test_parse_rca_output_ignores_root_cause_line() -> None:
    text = "ROOT CAUSE: some cause\nCATEGORY: unknown\nPREVENTION: avoid it"
    category, prevention = _parse_rca_output(text)
    assert category == "unknown"
    assert prevention == "avoid it"


def test_extract_corrections_detects_fail_then_succeed() -> None:
    extractor = ToolCorrectionExtractor()
    history = [
        {"tool_name": "search", "result": "Error: not found", "arguments": {"q": "a"}},
        {"tool_name": "search", "result": "found it", "arguments": {"q": "b"}},
    ]
    learnings = extractor.extract_corrections("find the widget please", history)
    assert len(learnings) == 1
    learning = learnings[0]
    assert learning.category == "tool_correction"
    assert learning.tool_name == "search"
    assert learning.scope == MemoryScope.AGENT
    assert "fails with {'q': 'a'}" in learning.learning
    assert "succeeds with {'q': 'b'}" in learning.learning


def test_extract_corrections_skips_tools_with_fewer_than_two_calls() -> None:
    extractor = ToolCorrectionExtractor()
    history = [{"tool_name": "search", "result": "Error", "arguments": {}}]
    assert extractor.extract_corrections("text", history) == []


def test_extract_corrections_no_pattern_when_no_failure_then_success() -> None:
    extractor = ToolCorrectionExtractor()
    history = [
        {"tool_name": "search", "result": "ok1", "arguments": {}},
        {"tool_name": "search", "result": "ok2", "arguments": {}},
    ]
    assert extractor.extract_corrections("text", history) == []


def test_extract_corrections_no_pattern_when_failure_followed_by_failure() -> None:
    extractor = ToolCorrectionExtractor()
    history = [
        {"tool_name": "search", "result": "Error: bad", "arguments": {}},
        {"tool_name": "search", "result": "still has error", "arguments": {}},
    ]
    assert extractor.extract_corrections("text", history) == []


def test_extract_corrections_trigger_keys_filters_short_words_and_caps_at_five() -> None:
    extractor = ToolCorrectionExtractor()
    history = [
        {"tool_name": "search", "result": "Error", "arguments": {}},
        {"tool_name": "search", "result": "ok", "arguments": {}},
    ]
    learnings = extractor.extract_corrections(
        "a an the quickest brownest foxes jumped over lazy dogs", history
    )
    assert len(learnings[0].trigger_keys) == 5
    assert all(len(w) > 2 for w in learnings[0].trigger_keys)


def test_extract_positive_patterns_detects_first_try_success() -> None:
    extractor = ToolCorrectionExtractor()
    history = [{"tool_name": "search", "result": "found it", "arguments": {"q": "a"}, "round": 0}]
    learnings = extractor.extract_positive_patterns("vague query here", history)
    assert len(learnings) == 1
    learning = learnings[0]
    assert learning.category == "positive_pattern"
    assert learning.tool_name == "search"
    assert "succeeded on first try" in learning.learning


def test_extract_positive_patterns_skips_failures() -> None:
    extractor = ToolCorrectionExtractor()
    history = [{"tool_name": "search", "result": "Error: bad", "arguments": {}, "round": 0}]
    assert extractor.extract_positive_patterns("text", history) == []


def test_extract_positive_patterns_skips_non_round_zero() -> None:
    extractor = ToolCorrectionExtractor()
    history = [{"tool_name": "search", "result": "ok", "arguments": {}, "round": 1}]
    assert extractor.extract_positive_patterns("text", history) == []


def test_extract_positive_patterns_defaults_round_to_zero_when_missing() -> None:
    extractor = ToolCorrectionExtractor()
    history = [{"tool_name": "search", "result": "ok", "arguments": {}}]
    learnings = extractor.extract_positive_patterns("text here", history)
    assert len(learnings) == 1


async def test_extract_rca_returns_none_when_no_failures() -> None:
    rca = RCAExtractor()
    result = await rca.extract_rca("text", [{"tool_name": "x", "result": "ok"}])
    assert result is None


async def test_extract_rca_returns_none_when_llm_unavailable() -> None:
    rca = RCAExtractor(llm_client=None)
    history = [{"tool_name": "search", "result": "Error: boom", "arguments": {}}]
    result = await rca.extract_rca("text", history)
    assert result is None


async def test_extract_rca_builds_learning_from_llm_response() -> None:
    class _StubClient:
        async def complete(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> dict:
            return {
                "choices": [
                    {
                        "message": {
                            "content": (
                                "CATEGORY: rate_limit\n"
                                "ROOT CAUSE: too many calls\n"
                                "PREVENTION: throttle requests"
                            )
                        }
                    }
                ]
            }

        def stream(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> Any:
            raise NotImplementedError

    rca = RCAExtractor(llm_client=_StubClient(), rca_model="fast-model")
    history = [
        {"tool_name": "search", "result": "Error: boom", "arguments": {"q": "a"}},
        {"tool_name": "fetch", "result": "ok", "arguments": {}},
    ]
    result = await rca.extract_rca("please find the thing", history)

    assert result is not None
    assert result.category == "rca"
    assert result.rca_category == "rate_limit"
    assert result.rca_prevention == "throttle requests"
    assert result.tool_name == "search"
    assert result.scope == MemoryScope.AGENT
    assert "too many calls" in result.learning


async def test_extract_rca_returns_none_when_llm_returns_empty_content() -> None:
    class _StubClient:
        async def complete(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> dict:
            return {"choices": []}

        def stream(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> Any:
            raise NotImplementedError

    rca = RCAExtractor(llm_client=_StubClient())
    history = [{"tool_name": "search", "result": "Error: boom", "arguments": {}}]
    result = await rca.extract_rca("text", history)
    assert result is None


async def test_call_llm_returns_none_when_client_is_not_llm_client_protocol() -> None:
    rca = RCAExtractor(llm_client=object())
    result = await rca._call_llm("prompt")
    assert result is None


async def test_call_llm_swallows_exceptions_and_returns_none() -> None:
    class _BrokenClient:
        async def complete(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> dict:
            raise RuntimeError("boom")

        def stream(self, messages: list[dict[str, Any]], model: str, **kwargs: Any) -> Any:
            raise NotImplementedError

    rca = RCAExtractor(llm_client=_BrokenClient())
    result = await rca._call_llm("prompt")
    assert result is None


def test_rca_categories_contains_expected_set() -> None:
    from maistro.memory.learnings.extractor import RCA_CATEGORIES

    assert (
        frozenset(
            {
                "missing_precondition",
                "tool_contract_mismatch",
                "permission_gap",
                "rate_limit",
                "input_validation",
                "ambiguous_intent",
                "unknown",
            }
        )
        == RCA_CATEGORIES
    )


class TestExtractorMutationContracts:
    """Comprehensive mutation contracts for _parse_rca_output, ToolCorrectionExtractor, and RCAExtractor."""

    def test_parse_rca_output_noise_line_and_root_cause_after_prevention(self) -> None:
        text = (
            "ignored header noise\n"
            "CATEGORY: rate_limit\n"
            "PREVENTION: keep this prevention\n"
            "ROOT CAUSE: must not overwrite prevention\n"
        )
        category, prevention = _parse_rca_output(text)
        assert category == "rate_limit"
        assert prevention == "keep this prevention"

    def test_corrections_and_positive_patterns_exact_bounds(self) -> None:
        ext = ToolCorrectionExtractor()
        user_text = "a bb ccc dddd eeeee fffff ggggg hhhhh " + ("z" * 100)
        assert len(user_text) > 100

        # Solo 1-call tool before 5-call tool kills len<2 boundaries & continue->break;
        # fail->succeed at i=1->2 and i=3->4 kills i|1, i^1, i-1, len>>1, and mid-string "error" kills or->and!
        history: list[dict[str, object]] = [
            {"tool_name": "solo", "arguments": {"s": 0}, "result": "ok"},
            {"tool_name": "multi", "arguments": {"step": 0}, "result": "ok0"},
            {"tool_name": "multi", "arguments": {"step": 1}, "result": "prefix error happened"},
            {"tool_name": "multi", "arguments": {"step": 2}, "result": "ok2"},
            {"tool_name": "multi", "arguments": {"step": 3}, "result": "Error at 3"},
            {"tool_name": "multi", "arguments": {"step": 4}, "result": "ok4"},
        ]
        learnings = ext.extract_corrections(user_text, history)
        assert len(learnings) == 2
        assert learnings[0].trigger_keys == ["ccc", "dddd", "eeeee", "fffff", "ggggg"]
        assert learnings[0].source_query == user_text[:80]
        assert f"When user says '{user_text[:80]}', " in learnings[0].learning
        assert "{'step': 2}" in learnings[0].learning
        assert "{'step': 4}" in learnings[1].learning

        # extract_positive_patterns: mid-string "error" rejected (kills and->or), round=-1 rejected (kills <=0),
        # round=0 ok accepted with exact trigger_keys & [:80] truncation
        pos_history: list[dict[str, object]] = [
            {"tool_name": "t_err", "arguments": {}, "result": "prefix error text", "round": 0},
            {"tool_name": "t_neg", "arguments": {}, "result": "ok", "round": -1},
            {"tool_name": "t_ok", "arguments": {"a": 1}, "result": "all good", "round": 0},
        ]
        positives = ext.extract_positive_patterns(user_text, pos_history)
        assert len(positives) == 1
        assert positives[0].tool_name == "t_ok"
        assert positives[0].trigger_keys == ["ccc", "dddd", "eeeee", "fffff", "ggggg"]
        assert positives[0].source_query == user_text[:80]
        assert f"For '{user_text[:80]}', tool t_ok" in positives[0].learning

    async def test_rca_extractor_exact_truncations_llm_kwargs_and_choice_index(self) -> None:
        seen_calls: list[dict[str, Any]] = []

        class _SpyLLMClient:
            async def complete(
                self,
                messages: list[dict[str, Any]],
                model: str = "",
                **kwargs: Any,
            ) -> dict[str, Any]:
                seen_calls.append({"messages": messages, "model": model, **kwargs})
                return {
                    "choices": [
                        {
                            "message": {
                                "content": (
                                    "CATEGORY: rate_limit\n"
                                    "AAA: ignored_after_category\n"
                                    "PREVENTION: add jitter\n"
                                    "DDD: ignored_after_prevention"
                                )
                            }
                        },
                        {"message": {"content": "CATEGORY: unknown\nPREVENTION: wrong choice"}},
                    ]
                }

            def stream(
                self,
                messages: list[dict[str, Any]],
                model: str = "",
                **kwargs: Any,
            ) -> Any:
                return iter(())

        user_text = "a bb ccc dddd eeeee fffff ggggg hhhhh " + ("q" * 220)
        assert len(user_text) > 220
        # "error" starts at index 45, ends at 50 (inside [:50], outside [:49], does NOT start with "Error")
        fail_res = ("a" * 45) + "error" + ("b" * 200)
        # "error" starts at 46, ends at 51 (outside [:50], inside [:51]) -> must NOT count as failure!
        non_fail_res = ("a" * 46) + "error"

        rca = RCAExtractor(llm_client=_SpyLLMClient(), rca_model="fast-model")
        # L85 (calls[i+1] vs calls[i^1]): calls[0] & calls[1] fail, calls[2] succeeds;
        # at i=1, calls[1+1]=calls[2] succeeds while calls[1^1]=calls[0] fails!
        shifted_retries = ToolCorrectionExtractor().extract_corrections(
            "deploy service",
            [
                {"tool_name": "retry_tool", "arguments": {"n": 0}, "result": "Error: first"},
                {"tool_name": "retry_tool", "arguments": {"n": 1}, "result": "Error: second"},
                {"tool_name": "retry_tool", "arguments": {"n": 2}, "result": "ok"},
            ],
        )
        assert len(shifted_retries) == 1
        assert shifted_retries[0].tool_name == "retry_tool"
        learning = await rca.extract_rca(
            user_text,
            [
                {"tool_name": "hit_tool", "arguments": {"x": 1}, "result": fail_res},
                {"tool_name": "miss_tool", "arguments": {"x": 2}, "result": non_fail_res},
            ],
        )
        assert learning is not None
        assert learning.rca_category == "rate_limit"
        assert learning.rca_prevention == "add jitter"
        assert learning.tool_name == "hit_tool"
        assert learning.trigger_keys == ["ccc", "dddd", "eeeee", "fffff", "ggggg"]
        assert learning.source_query == user_text[:200]

        assert len(seen_calls) == 1
        assert seen_calls[0]["max_tokens"] == 200
        assert seen_calls[0]["temperature"] == 0.1
        prompt = seen_calls[0]["messages"][0]["content"]
        assert f"User request: {user_text[:200]}\n\n" in prompt
        assert f"Error: {fail_res[:200]}\n" in prompt
        assert fail_res[:201] not in prompt
        assert "miss_tool" not in prompt
