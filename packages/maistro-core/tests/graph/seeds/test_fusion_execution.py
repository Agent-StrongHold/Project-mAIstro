"""Integration tests for fusion graph execution."""

from __future__ import annotations

import pytest

from maistro.graph.nodes import get_node
from maistro.graph.seeds import fusion_seed
from maistro.graph.definitions import Graph, Node, Edge


def test_fusion_seed_executable() -> None:
    """The fusion seed can be instantiated as a Graph and validated."""
    from maistro.graph.dag_validator import validate_dag

    seed = fusion_seed()
    # Validate first
    report = validate_dag(seed)
    assert report.is_valid

    # Convert to Graph using actual Node and Edge classes
    graph = Graph(
        workspace_id="ws-test",
        project_id="proj-test",
        name=seed["name"],
        description=seed["description"],
        nodes=[
            Node(
                node_id=n["id"],
                node_type=n["kind"],
                parameters=n.get("inputs", {}),
                binding_ids=[],
                permissions={},
                policies={},
                inputs=n.get("inputs", {}),
                outputs={},
                metadata={},
            )
            for n in seed["nodes"]
        ],
        edges=[
            Edge(
                edge_id=f"{e['from_node']}-{e['to_node']}",
                from_node=e["from_node"],
                to_node=e["to_node"],
                condition=e.get("condition"),
                metadata={},
            )
            for e in seed["edges"]
        ],
        metadata={"entry_node": seed["entry_node"]},
    )

    # Graph should be valid
    assert graph.content_hash is not None
    assert len(graph.nodes) == 6
    assert len(graph.edges) == 5


def test_fusion_fan_out_node_instantiates() -> None:
    """The fusion.fan_out node can be instantiated."""
    node_cls = get_node("fusion.fan_out")
    # This will fail without required authorities, but we can check the class
    assert node_cls.kind == "fusion.fan_out"
    assert node_cls.kind_category == "composite"


def test_fusion_decide_node_instantiates() -> None:
    """The fusion.decide node can be instantiated."""
    node_cls = get_node("fusion.decide")
    assert node_cls.kind == "fusion.decide"
    assert node_cls.kind_category == "hitl"


def test_fusion_graph_structure() -> None:
    """The fusion graph structure is correct for execution."""
    seed = fusion_seed()

    # Verify all required fields for execution
    assert seed["max_cycles"] >= 6  # At least 6 cycles for 6 stages
    assert seed["entry_node"] == "fusion_fan_out"

    # Verify node kinds are all registered
    for node_spec in seed["nodes"]:
        kind = node_spec["kind"]
        node_cls = get_node(kind)
        assert node_cls is not None, f"Kind {kind} not registered"

    # Verify edge connectivity
    node_ids = {n["id"] for n in seed["nodes"]}
    for edge in seed["edges"]:
        assert edge["from_node"] in node_ids
        assert edge["to_node"] in node_ids
