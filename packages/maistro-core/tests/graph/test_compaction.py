from __future__ import annotations

import pytest

from maistro.graph.compaction import CompactionConfig, ContextCompactor
from maistro.graph.types import GraphBlackboard


def _make_blackboard(**overrides) -> GraphBlackboard:
    defaults = {"task_objective": "Test objective", "workspace": "/tmp/test"}
    defaults.update(overrides)
    return GraphBlackboard(**defaults)


def _large_blackboard() -> GraphBlackboard:
    return _make_blackboard(
        task_objective="x" * 5000,
        node_annotations={f"key_{i}": "v" * 200 for i in range(20)},
        metadata={"context": "y" * 5000},
    )


class TestShouldCompact:
    @pytest.mark.ac("ADR-066/AC-9")
    def test_under_threshold(self):
        config = CompactionConfig(threshold_tokens=10000)
        compactor = ContextCompactor(config)
        bb = _make_blackboard()
        assert compactor.should_compact(bb) is False

    def test_over_threshold(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _large_blackboard()
        assert compactor.should_compact(bb) is True


class TestSimpleCompact:
    def test_truncates_long_fields(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(node_annotations={"key": "v" * 1000})
        result = compactor._simple_compact(bb)
        assert len(result.node_annotations["key"]) == 500

    def test_adds_compaction_summary(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard()
        result = compactor._simple_compact(bb)
        assert "_compaction_summary" in result.metadata

    def test_trims_optimization_history(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(optimization_history=list(range(10)))
        result = compactor._simple_compact(bb)
        assert len(result.optimization_history) == 2

    def test_preserves_task_objective(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(task_objective="Important objective")
        result = compactor._simple_compact(bb)
        assert result.task_objective == "Important objective"


class TestLlmCompact:
    def test_uses_llm_call(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(node_annotations={"k": "v" * 1000})

        def mock_llm(prompt: str) -> str:
            return "LLM summary of context"

        result = compactor.compact(bb, llm_call=mock_llm)
        assert result.metadata["_compaction_summary"] == "LLM summary of context"

    @pytest.mark.ac("ADR-066/AC-11")
    def test_stores_previous_summary(self):
        compactor = ContextCompactor(CompactionConfig(threshold_tokens=100))
        bb = _make_blackboard(node_annotations={"k": "v" * 1000})

        call_count = 0

        def mock_llm(prompt: str) -> str:
            nonlocal call_count
            call_count += 1
            return f"Summary {call_count}"

        result1 = compactor.compact(bb, llm_call=mock_llm)
        assert result1.metadata["_previous_summary"] is None
        assert result1.metadata["_compaction_summary"] == "Summary 1"

        result2 = compactor.compact(bb, llm_call=mock_llm)
        assert result2.metadata["_previous_summary"] == "Summary 1"
        assert result2.metadata["_compaction_summary"] == "Summary 2"


class TestBuildCompactionPrompt:
    def test_without_previous_summary(self):
        compactor = ContextCompactor()
        bb = _make_blackboard()
        prompt = compactor._build_compaction_prompt(None, bb)
        assert "Goal" in prompt
        assert "Test objective" in prompt
        assert "Progress So Far" not in prompt

    @pytest.mark.ac("ADR-066/AC-11")
    def test_with_previous_summary(self):
        compactor = ContextCompactor()
        bb = _make_blackboard()
        prompt = compactor._build_compaction_prompt("Previous work done", bb)
        assert "Progress So Far" in prompt
        assert "Previous work done" in prompt

    def test_includes_annotations(self):
        compactor = ContextCompactor()
        bb = _make_blackboard(node_annotations={"decision": "chose python"})
        prompt = compactor._build_compaction_prompt(None, bb)
        assert "Key Decisions Made" in prompt
        assert "chose python" in prompt

    def test_includes_metadata(self):
        compactor = ContextCompactor()
        bb = _make_blackboard(metadata={"critical": "do not delete"})
        prompt = compactor._build_compaction_prompt(None, bb)
        assert "Critical Context" in prompt
        assert "do not delete" in prompt


class TestCompactIntegration:
    def test_compact_without_llm_uses_simple(self):
        config = CompactionConfig(threshold_tokens=100)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(node_annotations={"k": "v" * 1000})
        result = compactor.compact(bb)
        assert "_compaction_summary" in result.metadata
        assert len(result.node_annotations["k"]) == 500

    def test_respects_max_summaries(self):
        config = CompactionConfig(threshold_tokens=100, max_summaries=2)
        compactor = ContextCompactor(config)
        bb = _make_blackboard(node_annotations={"k": "v" * 1000})

        compactor.compact(bb)
        compactor.compact(bb)
        compactor.compact(bb)

        assert len(compactor._summaries) == 2

    def test_defaults_token_estimation_prompt_truncation_metadata_and_llm_summary_cap(self):
        # Exact CompactionConfig defaults
        default_cfg = CompactionConfig()
        assert default_cfg.threshold_tokens == 8000
        assert default_cfg.max_summaries == 5

        # _estimate_tokens uses exact integer floor division by 4 and should_compact uses strict >
        bb = _make_blackboard(task_objective="a")
        while len(bb.model_dump_json()) % 4 == 0:
            bb = _make_blackboard(task_objective=bb.task_objective + "a")
        raw_len = len(bb.model_dump_json())
        est = ContextCompactor._estimate_tokens(bb)
        assert type(est) is int
        assert est == raw_len // 4
        assert ContextCompactor(CompactionConfig(threshold_tokens=est)).should_compact(bb) is False
        assert (
            ContextCompactor(CompactionConfig(threshold_tokens=est - 1)).should_compact(bb) is True
        )

        # Prompt truncates node_annotations and metadata values at exact 200 chars
        long_ann = "A" * 250
        long_meta = "M" * 250
        bb_prompt = _make_blackboard(
            node_annotations={"ann": long_ann},
            metadata={"meta": long_meta},
        )
        prompt = ContextCompactor()._build_compaction_prompt(None, bb_prompt)
        assert f"- ann: {'A' * 200}\n" in prompt
        assert "A" * 201 not in prompt
        assert f"- meta: {'M' * 200}\n" in prompt
        assert "M" * 201 not in prompt

        # _simple_compact preserves non-string metadata whose str() <= 500 (including exact 500)
        # and truncates metadata whose str() > 500
        exact_500_list = [1] * 165 + [123]
        assert len(str(exact_500_list)) == 500
        bb_meta = _make_blackboard(
            metadata={
                "short_int": 42,
                "exact_500": exact_500_list,
                "too_long": "X" * 600,
            }
        )
        compacted_meta = ContextCompactor()._simple_compact(bb_meta)
        assert compacted_meta.metadata["short_int"] == 42
        assert type(compacted_meta.metadata["short_int"]) is int
        assert compacted_meta.metadata["exact_500"] == exact_500_list
        assert type(compacted_meta.metadata["exact_500"]) is list
        assert compacted_meta.metadata["too_long"] == "X" * 500

        # _simple_compact does not append when len(_summaries) already exceeds max_summaries
        c_over = ContextCompactor(CompactionConfig(max_summaries=1))
        c_over._summaries = ["s1", "s2"]
        c_over._simple_compact(bb)
        assert c_over._summaries == ["s1", "s2"]

        # _llm_compact uses _summaries[-1] (not [0]) and enforces strict < max_summaries
        c_llm = ContextCompactor(CompactionConfig(max_summaries=2))
        seen_prompts: list[str] = []

        def _llm(prompt_text: str) -> str:
            seen_prompts.append(prompt_text)
            return f"S{len(seen_prompts)}"

        r1 = c_llm.compact(bb, llm_call=_llm)
        r2 = c_llm.compact(bb, llm_call=_llm)
        r3 = c_llm.compact(bb, llm_call=_llm)
        assert r1.metadata["_previous_summary"] is None
        assert r2.metadata["_previous_summary"] == "S1"
        assert r3.metadata["_previous_summary"] == "S2"
        assert c_llm._summaries == ["S1", "S2"]

        # _llm_compact does not append when len(_summaries) > max_summaries
        c_llm_over = ContextCompactor(CompactionConfig(max_summaries=1))
        c_llm_over._summaries = ["x1", "x2"]
        c_llm_over.compact(bb, llm_call=lambda _: "S3")
        assert c_llm_over._summaries == ["x1", "x2"]
