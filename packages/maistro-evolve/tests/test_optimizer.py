from __future__ import annotations

from datetime import UTC, datetime

import pytest

from maistro_evolve.optimizer import extract_signal, optimize_topology
from maistro_evolve.types import DAGTopology, EvalResult, EvalWeights, NodeGenome, PipelineGenome


def _genome(node_id: str = "q1", entry_node: str = "q1") -> PipelineGenome:
    return PipelineGenome(
        id="test-g1",
        name="test",
        topology=DAGTopology(
            nodes=[
                NodeGenome(
                    id=node_id,
                    role="queen",
                    strategy="react",
                    model="gpt-4",
                    temperature=0.3,
                    max_tokens=4096,
                    system_prompt="test",
                    max_tool_rounds=5,
                )
            ],
            edges=[],
            entry_node=entry_node,
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


def test_extract_signal_empty_results_returns_no_eval_results_default() -> None:
    signal = extract_signal(_genome(), [])
    assert signal == {"weakest_benchmark": None, "score": 0.0, "suggestion": "no eval results"}


def test_extract_signal_picks_worst_scoring_benchmark() -> None:
    results = [
        EvalResult(benchmark="proxy_ifeval", score=0.8),
        EvalResult(benchmark="proxy_bfcl", score=0.3),
    ]
    signal = extract_signal(_genome(), results)
    assert signal["weakest_benchmark"] == "proxy_bfcl"
    assert signal["score"] == 0.3
    assert "proxy_bfcl" in signal["suggestion"]
    assert signal["weakest_node_id"] == "q1"


def test_extract_signal_falls_back_to_first_node_when_entry_node_missing() -> None:
    genome = _genome(node_id="other", entry_node="missing-entry")
    signal = extract_signal(genome, [EvalResult(benchmark="proxy_ifeval", score=0.1)])
    assert signal["weakest_node_id"] == "other"


def test_extract_signal_no_nodes_yields_none_weakest_node_id() -> None:
    genome = _genome()
    genome.topology.nodes = []
    signal = extract_signal(genome, [EvalResult(benchmark="proxy_ifeval", score=0.1)])
    assert signal["weakest_node_id"] is None


@pytest.mark.asyncio
async def test_optimize_topology_uses_llm_call_when_provided() -> None:
    async def llm_call(prompt: str) -> str:
        assert "proxy_ifeval" in prompt
        return "llm suggestion"

    signal = {"score": 0.3, "weakest_benchmark": "proxy_ifeval", "suggestion": "improve it"}
    result = await optimize_topology(_genome(), signal, llm_call=llm_call)
    assert result == {"suggestion": "llm suggestion", "source": "llm"}


@pytest.mark.asyncio
async def test_optimize_topology_falls_back_to_heuristic_when_llm_call_raises() -> None:
    async def llm_call(prompt: str) -> str:
        raise RuntimeError("boom")

    signal = {"score": 0.3, "weakest_benchmark": "proxy_ifeval"}
    result = await optimize_topology(_genome(), signal, llm_call=llm_call)
    assert result["source"] == "heuristic"
    assert "proxy_ifeval" in result["suggestion"]


@pytest.mark.asyncio
async def test_optimize_topology_falls_back_to_heuristic_when_no_llm_call() -> None:
    signal = {"score": 0.3}
    result = await optimize_topology(_genome(), signal, llm_call=None)
    assert result["source"] == "heuristic"
    assert "general" in result["suggestion"]


@pytest.mark.asyncio
async def test_optimizer_mutation_contracts() -> None:
    # Multi-node genome: nodes[0].id="a_first" < nodes[1].id="z_last"
    g = _genome(node_id="a_first", entry_node="missing")
    g.topology.nodes.append(
        NodeGenome(
            id="z_last",
            role="worker",
            strategy="cot",
            model="gpt-4",
            temperature=0.3,
            max_tokens=4096,
            system_prompt="test2",
            max_tool_rounds=5,
        )
    )
    # entry_node="missing" -> falls back to nodes[0] ("a_first", NOT nodes[-1] "z_last") -> kills L22
    # Also "a_first" < "missing" kills L21 Eq_Lt & Eq_LtE!
    sig_missing = extract_signal(g, [EvalResult(benchmark="b1", score=0.2)])
    assert sig_missing["weakest_node_id"] == "a_first"

    # Non-interned equal string for entry_node kills L21 Eq_Is!
    non_interned = "".join(["z", "_", "last"])
    assert non_interned is not g.topology.nodes[1].id
    g.topology.entry_node = non_interned
    sig_match = extract_signal(g, [EvalResult(benchmark="b1", score=0.2)])
    assert sig_match["weakest_node_id"] == "z_last"

    # Prompt inspection: missing score defaults to 0.000 (kills L55 0 -> 1/-1),
    # entry strategy uses nodes[0].strategy ("react", NOT nodes[-1] "cot") (kills L57 nodes[0] -> nodes[-1]),
    # and empty nodes yields "Entry node strategy: none" (kills L57 AddNot)
    seen_prompts: list[str] = []

    async def capture_llm(prompt: str) -> str:
        seen_prompts.append(prompt)
        return "ok"

    await optimize_topology(g, {"weakest_benchmark": "b1"}, llm_call=capture_llm)
    assert "scored 0.000 on b1" in seen_prompts[-1]
    assert "Entry node strategy: react" in seen_prompts[-1]

    g_empty = _genome()
    g_empty.topology.nodes = []
    await optimize_topology(
        g_empty, {"score": 0.5, "weakest_benchmark": "b2"}, llm_call=capture_llm
    )
    assert "Entry node strategy: none" in seen_prompts[-1]

    # Passing llm_call=None must NOT call anything and must return heuristic (kills L63 AddNot)
    res_none = await optimize_topology(g, {"weakest_benchmark": "b1"}, llm_call=None)
    assert res_none["source"] == "heuristic"
