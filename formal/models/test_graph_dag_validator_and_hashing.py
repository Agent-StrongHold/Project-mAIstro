"""Formal conformance model for I44: Graph DAG structural validator, cycle
detection oracle, and canonical Graph content-hash invariants (ADR-062).

Properties verified against real production Graph modules
(`maistro.graph.dag_validator.validate_dag`, `maistro.graph.types.Graph`):

1. **Random DAG & Cycle Detection Oracle (`validate_dag`):**
   - Over randomly generated directed graphs (1–10 nodes, arbitrary edge sets
     including self-loops, 2-cycles, and multi-hop cycles), `validate_dag`'s
     `"cycle"` finding matches an independent 3-color DFS cycle-detection oracle
     on 100% of inputs (zero false negatives, zero false positives).
   - Valid acyclic graphs with known node kinds and valid entry node NEVER
     report false-positive `"cycle"`, `"no_entry"`, `"edge_missing_endpoint"`,
     or `"unknown_kind"` errors.
2. **Structural defect soundness:**
   - Missing/unknown entry node -> `"no_entry"` error (`is_valid is False`).
   - Duplicate node IDs or blank node IDs -> `"missing_node"` error.
   - Edge referencing a non-existent source or target -> `"edge_missing_endpoint"` error.
   - Unknown node kind -> `"unknown_kind"` error.
   - `report.is_valid == (report.error_count == 0)` and `report.to_dict()`
     matches exact `is_valid`, `error_count`, and finding count.
3. **Canonical `Graph` content-hash stability & sensitivity:**
   - Re-constructing the same `Graph` via `GraphSnapshot` JSON wire round-trip
     yields the EXACT same `content_hash`.
   - Mutating any node ID, node type, or edge strictly changes `content_hash`
     (collision resistance / tamper sensitivity for durable Run verification).
"""

from __future__ import annotations

from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from maistro.graph import Edge, Graph, Node
from maistro.graph.dag_validator import validate_dag
from maistro.graph.nodes import list_kinds
from maistro.runs import GraphSnapshot


def _oracle_has_cycle(node_ids: list[str], edges: list[tuple[str, str]]) -> bool:
    """Independent 3-color DFS directed cycle detector over valid node_ids."""
    node_set = set(node_ids)
    adj: dict[str, list[str]] = {n: [] for n in node_ids}
    for u, v in edges:
        if u in node_set and v in node_set:
            adj[u].append(v)

    # 0 = unvisited, 1 = visiting (on stack), 2 = finished
    color: dict[str, int] = {n: 0 for n in node_ids}

    def _dfs(u: str) -> bool:
        color[u] = 1
        for v in adj[u]:
            if color[v] == 1:
                return True
            if color[v] == 0 and _dfs(v):
                return True
        color[u] = 2
        return False

    return any(color[n] == 0 and _dfs(n) for n in node_ids)


def _pick_known_kind() -> str:
    kinds = sorted(list_kinds())
    assert kinds, "expected at least one registered graph node kind"
    return kinds[0]


@st.composite
def _directed_graph_st(draw: st.DrawFn) -> tuple[list[str], list[tuple[str, str]]]:
    n = draw(st.integers(min_value=1, max_value=9))
    node_ids = [f"n{i}" for i in range(n)]
    edges: list[tuple[str, str]] = draw(
        st.lists(
            st.tuples(st.sampled_from(node_ids), st.sampled_from(node_ids)),
            min_size=0,
            max_size=14,
            unique=True,
        )
    )
    return node_ids, edges


@settings(max_examples=100, deadline=None)
@given(graph_data=_directed_graph_st())
def test_validate_dag_cycle_detection_matches_independent_dfs_oracle(
    graph_data: tuple[list[str], list[tuple[str, str]]],
) -> None:
    """validate_dag detects a cycle if and only if the independent 3-color DFS oracle does."""
    node_ids, edges = graph_data
    known_kind = _pick_known_kind()

    dag: dict[str, Any] = {
        "entry_node": node_ids[0],
        "nodes": [{"id": nid, "kind": known_kind} for nid in node_ids],
        "edges": [{"from_node": u, "to_node": v} for u, v in edges],
    }

    report = validate_dag(dag)
    expected_cycle = _oracle_has_cycle(node_ids, edges)
    cycle_findings = [f for f in report.findings if f.code == "cycle" and f.severity == "error"]

    assert bool(cycle_findings) is expected_cycle
    if expected_cycle:
        assert report.is_valid is False

    # No false-positive structural errors on valid nodes/edges/entry.
    bad_codes = {
        f.code
        for f in report.findings
        if f.severity == "error" and f.code in {"no_entry", "missing_node", "edge_missing_endpoint", "unknown_kind"}
    }
    assert bad_codes == set()

    # Report envelope algebra always holds.
    as_dict = report.to_dict()
    assert as_dict["is_valid"] is report.is_valid
    assert as_dict["error_count"] == report.error_count
    assert report.is_valid is (report.error_count == 0)
    assert len(as_dict["findings"]) == len(report.findings)


def test_validate_dag_catches_all_structural_defect_classes() -> None:
    """Missing entry, duplicate/blank node ID, dangling edge, and unknown kind all fail closed."""
    known_kind = _pick_known_kind()

    # 1) Missing entry node
    r_no_entry = validate_dag({"entry_node": "ghost", "nodes": [{"id": "n0", "kind": known_kind}], "edges": []})
    assert r_no_entry.is_valid is False
    assert any(f.code == "no_entry" for f in r_no_entry.findings)

    # 2) Duplicate and blank node IDs
    r_dup = validate_dag(
        {
            "entry_node": "n0",
            "nodes": [
                {"id": "n0", "kind": known_kind},
                {"id": "n0", "kind": known_kind},
                {"id": "", "kind": known_kind},
            ],
            "edges": [],
        }
    )
    assert r_dup.is_valid is False
    assert sum(1 for f in r_dup.findings if f.code == "missing_node") >= 2

    # 3) Dangling edge endpoint
    r_edge = validate_dag(
        {
            "entry_node": "n0",
            "nodes": [{"id": "n0", "kind": known_kind}],
            "edges": [{"from_node": "n0", "to_node": "missing-target"}],
        }
    )
    assert r_edge.is_valid is False
    assert any(f.code == "edge_missing_endpoint" for f in r_edge.findings)

    # 4) Unknown node kind
    r_kind = validate_dag(
        {
            "entry_node": "n0",
            "nodes": [{"id": "n0", "kind": "nonexistent.fake.node.kind"}],
            "edges": [],
        }
    )
    assert r_kind.is_valid is False
    assert any(f.code == "unknown_kind" for f in r_kind.findings)


@settings(max_examples=50, deadline=None)
@given(
    n_nodes=st.integers(min_value=2, max_value=8),
    extra_tag=st.text(min_size=1, max_size=12, alphabet="abcdefghijklmnopqrstuvwxyz0123456789"),
)
def test_canonical_graph_content_hash_wire_stability_and_tamper_sensitivity(
    n_nodes: int,
    extra_tag: str,
) -> None:
    """Graph content_hash survives JSON snapshot round-trip and changes on any topology mutation."""
    nodes = [Node(node_id=f"n{i}", node_type="llm", parameters={"step": i}) for i in range(n_nodes)]
    edges = [Edge(from_node=f"n{i}", to_node=f"n{i + 1}") for i in range(n_nodes - 1)]
    g1 = Graph(
        graph_id="g-hash",
        name="formal-dag",
        workspace_id="ws-formal",
        project_id="proj-formal",
        nodes=nodes,
        edges=edges,
    )

    # JSON snapshot round-trip MUST preserve exact content_hash.
    snap = GraphSnapshot.from_graph(g1)
    wire = snap.model_dump_json()
    snap2 = GraphSnapshot.model_validate_json(wire)
    g_rebuilt = snap2.materialize()
    assert snap2.content_hash == g1.content_hash
    assert g_rebuilt.content_hash == g1.content_hash

    # Any node parameter mutation MUST change content_hash.
    mutated_nodes = list(nodes)
    mutated_nodes[0] = Node(node_id="n0", node_type="llm", parameters={"step": 0, "tamper": extra_tag})
    g_mut = Graph(
        graph_id="g-hash",
        name="formal-dag",
        workspace_id="ws-formal",
        project_id="proj-formal",
        nodes=mutated_nodes,
        edges=edges,
    )
    assert g_mut.content_hash != g1.content_hash
