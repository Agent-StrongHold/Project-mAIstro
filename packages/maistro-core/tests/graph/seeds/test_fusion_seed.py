"""Tests for the fusion seed and node registration."""

from __future__ import annotations

from maistro.graph.dag_validator import validate_dag
from maistro.graph.nodes import get_node, list_kinds
from maistro.graph.seeds import fusion_seed, list_seeds_for


def test_fusion_seed_registered() -> None:
    """The fusion seed is registered under factory_fusion use_case."""
    seeds = list_seeds_for("factory_fusion")
    assert len(seeds) == 1
    assert seeds[0].__name__ == "fusion_seed"


def test_fusion_seed_validates() -> None:
    """The fusion seed passes DAG validation."""
    seed = fusion_seed()
    report = validate_dag(seed)
    assert report.is_valid, f"Validation errors: {[f.message for f in report.findings if f.severity == 'error']}"


def test_fusion_nodes_registered() -> None:
    """All six fusion node kinds are registered."""
    fusion_kinds = [
        "fusion.fan_out",
        "fusion.test_run",
        "fusion.judge",
        "fusion.propose",
        "fusion.decide",
        "fusion.merge_back",
    ]
    for kind in fusion_kinds:
        node_cls = get_node(kind)
        assert node_cls is not None
        assert node_cls.kind == kind


def test_fusion_seed_has_six_stages() -> None:
    """The fusion seed has exactly six nodes for the six stages."""
    seed = fusion_seed()
    assert len(seed["nodes"]) == 6
    node_ids = [n["id"] for n in seed["nodes"]]
    assert node_ids == [
        "fusion_fan_out",
        "fusion_test_run",
        "fusion_judge",
        "fusion_propose",
        "fusion_decide",
        "fusion_merge_back",
    ]


def test_fusion_seed_edges_sequential() -> None:
    """The fusion seed edges form a sequential chain."""
    seed = fusion_seed()
    edges = seed["edges"]
    assert len(edges) == 5
    # Check sequential chain
    edge_map = {e["from_node"]: e["to_node"] for e in edges}
    assert edge_map["fusion_fan_out"] == "fusion_test_run"
    assert edge_map["fusion_test_run"] == "fusion_judge"
    assert edge_map["fusion_judge"] == "fusion_propose"
    assert edge_map["fusion_propose"] == "fusion_decide"
    assert edge_map["fusion_decide"] == "fusion_merge_back"


def test_fusion_node_categories() -> None:
    """Fusion nodes have appropriate categories."""
    from maistro.graph.nodes import get_node
    from maistro.graph.nodes.base import KindCategory

    # fan_out and merge_back are composite (spawn child runs)
    assert get_node("fusion.fan_out").kind_category == "composite"
    assert get_node("fusion.merge_back").kind_category == "composite"
    # test_run and propose are sync.transform
    assert get_node("fusion.test_run").kind_category == "sync.transform"
    assert get_node("fusion.propose").kind_category == "sync.transform"
    # judge is sync.llm
    assert get_node("fusion.judge").kind_category == "sync.llm"
    # decide is hitl
    assert get_node("fusion.decide").kind_category == "hitl"


def test_fusion_node_replay_semantics() -> None:
    """Fusion nodes have appropriate replay semantics."""
    from maistro.graph.nodes import get_node
    from maistro.graph.nodes.base import ReplaySemantics

    assert get_node("fusion.fan_out").replay_semantics == ReplaySemantics.NON_RETRYABLE
    assert get_node("fusion.test_run").replay_semantics == ReplaySemantics.IDEMPOTENT
    assert get_node("fusion.judge").replay_semantics == ReplaySemantics.NON_RETRYABLE
    assert get_node("fusion.propose").replay_semantics == ReplaySemantics.PURE
    assert get_node("fusion.decide").replay_semantics == ReplaySemantics.EFFECT_KEY
    assert get_node("fusion.merge_back").replay_semantics == ReplaySemantics.NON_RETRYABLE
