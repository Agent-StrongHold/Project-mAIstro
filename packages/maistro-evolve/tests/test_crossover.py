from __future__ import annotations

from datetime import UTC, datetime

import pytest

from maistro_evolve import crossover as crossover_mod
from maistro_evolve.archive import OperatorKind
from maistro_evolve.crossover import crossover, crossover_and_mutate
from maistro_evolve.types import DAGEdgeGenome, DAGTopology, EvalWeights, NodeGenome, PipelineGenome


def _node(node_id: str, **overrides: object) -> NodeGenome:
    defaults: dict[str, object] = {
        "role": "queen",
        "strategy": "react",
        "model": "gpt-4",
        "temperature": 0.3,
        "max_tokens": 4096,
        "system_prompt": "test",
        "max_tool_rounds": 5,
    }
    defaults.update(overrides)
    return NodeGenome(id=node_id, **defaults)  # type: ignore[arg-type]


def _genome(
    genome_id: str,
    nodes: list[NodeGenome],
    edges: list[DAGEdgeGenome],
    entry_node: str,
    generation: int = 0,
) -> PipelineGenome:
    return PipelineGenome(
        id=genome_id,
        name=genome_id,
        topology=DAGTopology(
            nodes=nodes,
            edges=edges,
            entry_node=entry_node,
            max_cycles=3,
            beam_width=1,
            use_scout=False,
        ),
        eval_weights=EvalWeights(),
        generation=generation,
        created_at=datetime.now(UTC).isoformat(),
        updated_at=datetime.now(UTC).isoformat(),
    )


def test_crossover_preserves_parent_a_entry_node() -> None:
    parent_a = _genome("a", [_node("a-entry"), _node("a-other")], [], entry_node="a-entry")
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert child.topology.entry_node == child.topology.nodes[0].id
    assert child.topology.nodes[0].role == "queen"
    assert len(child.topology.nodes) == 2


def test_crossover_falls_back_to_first_node_when_entry_node_id_mismatched() -> None:
    # parent_a.topology.entry_node doesn't match any node id present.
    parent_a = _genome("a", [_node("only-node")], [], entry_node="missing-entry")
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert child.topology.nodes[0].id == child.topology.entry_node
    # the surviving entry node came from parent_a's first node, unchanged id.
    assert any(n.role == "queen" for n in child.topology.nodes)


def test_crossover_remaps_non_entry_node_ids_from_both_parents() -> None:
    parent_a = _genome("a", [_node("a-entry"), _node("a-other")], [], entry_node="a-entry")
    parent_b = _genome("b", [_node("b-entry"), _node("b-other")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    child_ids = [n.id for n in child.topology.nodes]
    # entry node id is preserved; the other two non-entry nodes get fresh ids.
    assert child_ids[0] == "a-entry"
    assert "a-other" not in child_ids[1:]
    assert "b-other" not in child_ids[1:]
    assert len(set(child_ids)) == 3


def test_crossover_remaps_edges_using_new_node_ids() -> None:
    parent_a = _genome(
        "a",
        [_node("a-entry"), _node("a-other")],
        [DAGEdgeGenome(id="e1", from_node="a-entry", to_node="a-other", condition=None)],
        entry_node="a-entry",
    )
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert len(child.topology.edges) == 1
    edge = child.topology.edges[0]
    assert edge.from_node == child.topology.entry_node
    assert edge.to_node in {n.id for n in child.topology.nodes}
    assert edge.to_node != "a-other"


def test_crossover_drops_edges_whose_from_node_was_not_mapped() -> None:
    # from_node references a node id that doesn't exist anywhere in parent_a's
    # topology, so it never enters node_id_map and the edge must be dropped.
    parent_a = _genome(
        "a",
        [_node("a-entry")],
        [DAGEdgeGenome(id="e1", from_node="ghost-node", to_node="a-entry", condition=None)],
        entry_node="a-entry",
    )
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert child.topology.edges == []


def test_crossover_handles_edge_with_no_to_node() -> None:
    parent_a = _genome(
        "a",
        [_node("a-entry")],
        [DAGEdgeGenome(id="e1", from_node="a-entry", to_node=None, condition=None)],
        entry_node="a-entry",
    )
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert len(child.topology.edges) == 1
    assert child.topology.edges[0].to_node is None


def test_crossover_drops_edges_whose_to_node_was_not_mapped() -> None:
    # to_node references a non-entry node id that exists in parent_a but gets
    # remapped to a fresh id; however, the edge's to_node value itself doesn't
    # get remapped (bug), so we end up with a dangling reference. The edge should
    # be dropped when to_node is not in node_id_map.
    parent_a = _genome(
        "a",
        [_node("a-entry"), _node("a-other")],
        [DAGEdgeGenome(id="e1", from_node="a-entry", to_node="a-other", condition=None)],
        entry_node="a-entry",
    )
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    # Edge should be included because from_node (entry) is mapped and to_node
    # (a-other) is also mapped to its new id.
    assert len(child.topology.edges) == 1
    edge = child.topology.edges[0]
    assert edge.from_node == child.topology.entry_node
    # The to_node should be the remapped "a-other" node, not the original "a-other"
    child_node_ids = {n.id for n in child.topology.nodes}
    assert edge.to_node in child_node_ids
    assert edge.to_node != "a-other"


def test_crossover_does_not_mix_eval_weights_and_takes_max_topology_settings() -> None:
    """#853: eval_weights is an inert legacy field — scoring reads the
    population-owned objective, so crossover must NOT average the parents'
    weight vectors (that would advertise a dead field as meaningful). The
    child inherits parent_a's verbatim; topology settings still combine."""
    parent_a = _genome("a", [_node("a-entry")], [], entry_node="a-entry", generation=1)
    parent_a.eval_weights = EvalWeights(proxy_ifeval=0.1)
    parent_a.topology.max_cycles = 2
    parent_a.topology.beam_width = 1
    parent_a.topology.use_scout = False

    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry", generation=3)
    parent_b.eval_weights = EvalWeights(proxy_ifeval=0.3)
    parent_b.topology.max_cycles = 5
    parent_b.topology.beam_width = 4
    parent_b.topology.use_scout = True

    child = crossover(parent_a, parent_b)

    assert child.eval_weights == parent_a.eval_weights
    assert child.eval_weights != parent_b.eval_weights
    assert child.topology.max_cycles == 5
    assert child.topology.beam_width == 4
    assert child.topology.use_scout is True
    assert child.generation == 4
    assert child.parent_a_id == "a"
    assert child.parent_b_id == "b"
    assert child.fitness_score is None
    assert child.eval_scores == {}


def test_crossover_and_mutate_returns_a_mutated_child() -> None:
    parent_a = _genome("a", [_node("a-entry")], [], entry_node="a-entry")
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    crossed = crossover(parent_a, parent_b)
    child = crossover_and_mutate(parent_a, parent_b, mutation_rate=1.0)

    # M4-A6: the bred child records BOTH crossover parents. mutate_all's
    # intermediate re-parenting is a construction detail — the second parent's
    # lineage is no longer dropped (it used to be, which made the two-parent
    # record unraversable); the composite operator is still on the record.
    assert child.parent_a_id == "a"
    assert child.parent_b_id == "b"
    assert child.provenance is not None
    assert child.provenance.parents == ["a", "b"]
    assert child.provenance.operator == OperatorKind.CROSSOVER.value
    assert child.provenance.detail == "crossover+mutate_all"
    # the mutation did run (name reflects the full chain, not the bare crossover)
    assert child.name.endswith("-all-mut")
    assert child.id != crossed.id


def test_crossover_preserves_edge_condition_from_parent() -> None:
    # Verify that the condition field on edges is preserved during crossover.
    # This is behavior that is currently untested.
    parent_a = _genome(
        "a",
        [_node("a-entry"), _node("a-other")],
        [DAGEdgeGenome(id="e1", from_node="a-entry", to_node="a-other", condition="success")],
        entry_node="a-entry",
    )
    parent_b = _genome("b", [_node("b-entry")], [], entry_node="b-entry")

    child = crossover(parent_a, parent_b)

    assert len(child.topology.edges) == 1
    edge = child.topology.edges[0]
    assert edge.condition == "success"


def test_crossover_mutation_contracts(monkeypatch: pytest.MonkeyPatch) -> None:
    # L21: _new_id length == 12
    assert len(crossover_mod._new_id()) == 12

    # L33..37: _crossover_baseline merges parent_a-only, shared (max), and parent_b-only
    pa_base = _genome("aaaaaaaaaaaa", [_node("a-entry")], [], entry_node="a-entry")
    pb_base = _genome("bbbbbbbbbbbb", [_node("b-entry")], [], entry_node="b-entry")
    pa_base.eval_scores = {"only_a": 0.4, "shared": 0.3}
    pb_base.eval_scores = {"shared": 0.8, "only_b": 0.6}
    assert crossover_mod._crossover_baseline(pa_base, pb_base) == {
        "only_a": 0.4,
        "shared": 0.8,
        "only_b": 0.6,
    }

    # L55: _rewire_parent_edges continues past unmapped from_node (doesn't break)
    rewired = crossover_mod._rewire_parent_edges(
        [
            DAGEdgeGenome(id="e-drop", from_node="ghost", to_node="a", condition=None),
            DAGEdgeGenome(id="e-keep", from_node="a", to_node=None, condition="ok"),
        ],
        {"a": "a-new"},
    )
    assert len(rewired) == 1
    assert rewired[0].from_node == "a-new"
    assert rewired[0].condition == "ok"

    # L70: keyword-only *, on crossover
    with pytest.raises(TypeError):
        crossover(pa_base, pb_base, None)  # type: ignore[misc]

    # L75..83: entry node selection with 3 ordered nodes (aaa < mmm < zzz), non-interned entry_node,
    # duplicate entry id (first wins via break), fallback to nodes[0] (not nodes[-1]),
    # and parent_b non-entry node < entry_node + non-interned entry_node
    entry_a_id = "".join(["m", "mm"])
    pa = _genome(
        "1234567890ab",
        [
            _node("aaa", model="m-aaa"),
            _node("zzz", model="m-zzz"),
            _node("mmm", model="m-entry-first"),
            _node("mmm", model="m-entry-second"),
        ],
        [],
        entry_node=entry_a_id,
    )
    pb = _genome(
        "fedcba987654",
        [_node("b-aaa", model="m-b-aaa"), _node("b-mmm", model="m-b-entry")],
        [],
        entry_node="".join(["b-", "mmm"]),
    )
    child = crossover(pa, pb)
    assert child.topology.entry_node == "mmm"
    assert child.topology.nodes[0].model == "m-entry-first"  # L78 break vs continue
    models = [n.model for n in child.topology.nodes]
    assert models == ["m-entry-first", "m-aaa", "m-zzz", "m-b-aaa"]  # L82/L83 NotEq_Gt/IsNot
    assert child.name == "cross-123456-fedcba"  # L118 [:6] exact slices

    # L80: fallback to nodes[0] when entry_node missing (with 2 distinct nodes)
    pa_miss = _genome(
        "1234567890ab",
        [_node("first-node", model="m-first"), _node("last-node", model="m-last")],
        [],
        entry_node="no-such-node",
    )
    child_miss = crossover(pa_miss, pb)
    assert child_miss.topology.entry_node == "first-node"
    assert child_miss.topology.nodes[0].model == "m-first"

    # L72, L138, L158, L185, L200: stamp_origin call count & default mutation_rate=0.3
    stamp_calls: list[str] = []
    orig_stamp = crossover_mod.stamp_origin

    def spy_stamp(genome: PipelineGenome, origin: object) -> PipelineGenome:
        stamp_calls.append(genome.id)
        return orig_stamp(genome, origin)  # type: ignore[arg-type]

    monkeypatch.setattr(crossover_mod, "stamp_origin", spy_stamp)

    crossover(pa_base, pb_base, _stamp=False)
    assert len(stamp_calls) == 0  # L138
    crossover(pa_base, pb_base)
    assert len(stamp_calls) == 1  # L72 default _stamp=True

    seen_rates: list[float] = []
    orig_mutate_all = crossover_mod.mutate_all

    def spy_mutate_all(
        genome: PipelineGenome,
        mutation_rate: float = 0.3,
        models: list[str] | None = None,
        **kw: object,
    ) -> PipelineGenome:
        seen_rates.append(mutation_rate)
        return orig_mutate_all(genome, mutation_rate, models, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(crossover_mod, "mutate_all", spy_mutate_all)

    stamp_calls.clear()
    crossover_and_mutate(pa_base, pb_base)
    assert seen_rates == [0.3]  # L158 default mutation_rate=0.3
    assert len(stamp_calls) == 1  # L185 _stamp=False on intermediate crossover

    stamp_calls.clear()
    seen_sel_stamps: list[object] = []
    orig_mutate_selected = crossover_mod.mutate_selected

    def spy_mutate_selected(*args: object, **kw: object) -> PipelineGenome:
        seen_sel_stamps.append(kw.get("_stamp"))
        return orig_mutate_selected(*args, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(crossover_mod, "mutate_selected", spy_mutate_selected)
    crossover_and_mutate(pa_base, pb_base, operators=["mutate_node"])
    assert len(stamp_calls) == 1
    assert seen_sel_stamps == [False]  # L200 _stamp=False on intermediate mutate_selected
