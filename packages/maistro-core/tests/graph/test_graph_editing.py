"""The canonical Graph editing tool (M4 #783).

One versioned Graph authority, three mutation modes, one promotion door.
The invariants under test are the issue's own acceptance lines: bounded
direct edits, evidence-driven evolve and hill-climb, goal-scoped tactics that
cannot resolve as reusable production behavior, promotion-only durability,
no implicit authorization expansion, and historical Runs keeping the exact
Graph version they were admitted against after later mutations.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from maistro.governance.promotion import (
    PromotionApproval,
    PromotionContract,
    PromotionRefused,
    PromotionScope,
)
from maistro.graph.definitions import Edge, Graph, Node
from maistro.graph.editing import (
    MAX_DIRECT_OPS,
    AddEdge,
    AddNode,
    GraphCandidate,
    GraphEditError,
    GraphEditMode,
    GraphEditor,
    GraphEditRefused,
    GraphEditRequest,
    GraphEditScope,
    GraphVersion,
    GraphVersionStore,
    ImplicitAuthorizationExpansion,
    InMemoryGraphVersionStore,
    MissingEvidence,
    NoOpEdit,
    RemoveEdge,
    RemoveNode,
    SetGraphMetadata,
    UnknownVersion,
    UpdateNode,
)
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.store import InMemoryRunStore

WS = "ws-editor"
PROJECT = "proj-editor"
AUTHOR = "agent:root-overseer"


def _node(node_id: str, name: str = "", **extra: Any) -> Node:
    return Node(node_id=node_id, node_type="transform.format_markdown", name=name, **extra)


def _graph(name: str = "draft pipeline", nodes: list[Node] | None = None) -> Graph:
    return Graph(
        workspace_id=WS,
        project_id=PROJECT,
        name=name,
        nodes=nodes if nodes is not None else [_node("n1", "format")],
    )


def _request(**overrides: Any) -> GraphEditRequest:
    kwargs: dict[str, Any] = {
        "graph_id": "g1",
        "workspace_id": WS,
        "project_id": PROJECT,
        "author": AUTHOR,
    }
    kwargs.update(overrides)
    return GraphEditRequest(**kwargs)


def _editor(store: InMemoryGraphVersionStore, **overrides: Any) -> GraphEditor:
    return GraphEditor(store, **overrides)


def _file(store: InMemoryGraphVersionStore, graph: Graph | None = None) -> Graph:
    """File a Graph's first version (v1) through a direct edit's minting path."""
    graph = graph or _graph()
    request = _request()
    outcome = GraphEditor(store)._mint(
        request,
        graph,
        mode=GraphEditMode.DIRECT,
        score_before=None,
        score_after=None,
    )
    assert outcome.version.version == 1
    return graph


def _mint_first(store: InMemoryGraphVersionStore, graph: Graph) -> Any:
    """Mint v1 of ``graph`` under its own identity (used by the Run tests)."""
    return (
        GraphEditor(store)
        ._mint(
            _request(graph_id=graph.graph_id, project_id=graph.project_id),
            graph,
            mode=GraphEditMode.DIRECT,
            score_before=None,
            score_after=None,
        )
        .version
    )


# --- direct / manual mode -------------------------------------------------------


def test_direct_edit_appends_next_version_and_keeps_history() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    outcome = _editor(store).apply_direct(_request(), [AddNode(node=_node("n2", "review"))])

    assert outcome.version.version == 2
    assert outcome.version.parent_version == 1
    assert outcome.version.mode is GraphEditMode.DIRECT
    assert outcome.version.author == AUTHOR
    assert [v.version for v in store.versions("g1")] == [1, 2]
    # The incumbent is untouched: history is immutable by value.
    assert len(store.get("g1", 1).materialize().nodes) == 1
    assert len(store.get("g1", 2).materialize().nodes) == 2


def test_direct_edit_refuses_unknown_graph_and_empty_requests() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(UnknownVersion):
        _editor(store).apply_direct(_request(graph_id="missing"), [AddNode(node=_node("x"))])
    with pytest.raises(GraphEditRefused, match="mutates nothing"):
        _editor(store).apply_direct(_request(), [])


def test_direct_edit_true_no_op_is_refused_by_hash_equality() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(NoOpEdit):
        # Remove the only node and re-add a byte-identical one: same content,
        # so nothing may mint.
        _editor(store).apply_direct(
            _request(),
            [
                RemoveNode(node_id="n1"),
                AddNode(node=_node("n1", "format")),
            ],
        )


def test_adding_a_node_that_already_exists_is_refused() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(GraphEditRefused, match="already exists"):
        _editor(store).apply_direct(_request(), [AddNode(node=_node("n1", "again"))])
    assert store.current("g1").version == 1


def test_updating_a_node_the_graph_does_not_have_is_refused() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(GraphEditRefused, match="no node 'ghost'"):
        _editor(store).apply_direct(_request(), [UpdateNode(node_id="ghost", name="x")])
    assert store.current("g1").version == 1


def test_update_node_may_rename_without_touching_parameters() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    outcome = _editor(store).apply_direct(_request(), [UpdateNode(node_id="n1", name="renamed")])
    node = outcome.version.materialize().nodes[0]
    assert node.name == "renamed"
    assert node.parameters == {}


def test_removing_a_node_the_graph_does_not_have_is_refused() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(GraphEditRefused, match="no node 'ghost'"):
        _editor(store).apply_direct(_request(), [RemoveNode(node_id="ghost")])
    assert store.current("g1").version == 1


def test_adding_an_edge_that_already_exists_is_refused() -> None:
    store = InMemoryGraphVersionStore()
    _file(store, _graph(nodes=[_node("n1"), _node("n2")]))
    edge = Edge(from_node="n1", to_node="n2", edge_id="e1")
    _editor(store).apply_direct(_request(), [AddEdge(edge=edge)])
    with pytest.raises(GraphEditRefused, match="edge 'e1' already exists"):
        _editor(store).apply_direct(_request(), [AddEdge(edge=edge)])
    assert store.current("g1").version == 2


def test_removing_an_edge_removes_that_edge_and_only_that_edge() -> None:
    store = InMemoryGraphVersionStore()
    _file(store, _graph(nodes=[_node("n1"), _node("n2"), _node("n3")]))
    _editor(store).apply_direct(
        _request(),
        [
            AddEdge(edge=Edge(from_node="n1", to_node="n2", edge_id="e1")),
            AddEdge(edge=Edge(from_node="n2", to_node="n3", edge_id="e2")),
        ],
    )
    outcome = _editor(store).apply_direct(_request(), [RemoveEdge(edge_id="e1")])
    remaining = [e.edge_id for e in outcome.version.materialize().edges]
    assert remaining == ["e2"]
    # Naming an edge that is not there is a refusal, not a silent mint.
    with pytest.raises(GraphEditRefused, match="no edge 'ghost-edge'"):
        _editor(store).apply_direct(_request(), [RemoveEdge(edge_id="ghost-edge")])


def test_an_op_outside_the_edit_vocabulary_is_refused_by_name() -> None:
    """Ops arrive from a boundary (tool calls, deserialized payloads), so the
    dispatcher must refuse an unknown shape itself rather than crash or,
    worse, mint."""
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(GraphEditRefused, match="unsupported edit op"):
        _editor(store).apply_direct(_request(), ["drop the whole graph"])  # type: ignore[list-item]
    assert store.current("g1").version == 1


def test_direct_edit_is_bounded() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    ops = [SetGraphMetadata(key=f"k{i}", value=i) for i in range(MAX_DIRECT_OPS + 1)]
    with pytest.raises(GraphEditRefused, match="exceed the bounded direct edit limit"):
        _editor(store).apply_direct(_request(), ops)
    # An explicit tighter bound is honored too.
    editor = GraphEditor(store, max_direct_ops=2)
    with pytest.raises(GraphEditRefused):
        editor.apply_direct(
            _request(),
            [
                SetGraphMetadata(key="a", value=1),
                SetGraphMetadata(key="b", value=2),
                SetGraphMetadata(key="c", value=3),
            ],
        )


def test_direct_edit_rejects_malformed_ops_via_graph_validation() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    # An edge whose endpoints do not exist fails the Graph's own validator
    # when the draft is re-validated — the version never mints.
    with pytest.raises(ValidationError):
        _editor(store).apply_direct(
            _request(),
            [
                AddNode(node=_node("n2")),
                AddEdge(edge=Edge(from_node="n2", to_node="ghost")),
            ],
        )
    assert store.current("g1").version == 1


def test_remove_node_also_removes_incident_edges() -> None:
    store = InMemoryGraphVersionStore()
    _file(store, _graph(nodes=[_node("n1"), _node("n2")]))
    GraphEditor(store).apply_direct(_request(), [AddEdge(edge=Edge(from_node="n1", to_node="n2"))])
    outcome = _editor(store).apply_direct(_request(), [RemoveNode(node_id="n1")])
    draft = outcome.version.materialize()
    assert [n.node_id for n in draft.nodes] == ["n2"]
    assert draft.edges == []


def test_operation_bound_expansion_only_raises_and_mutates_in_place() -> None:
    """Turing's expansion path widens the editor the root Agent already holds.

    The one legitimate caller raises a bound on the *same* editor (never a
    replacement copy), a value at or below the current bound is a no-op
    rather than a silent tightening, and a non-positive bound is an error.
    """
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = GraphEditor(store, max_direct_ops=4)
    with pytest.raises(GraphEditError, match="at least 1"):
        editor.expand_operation_bound(0)
    # At or below the current bound: unchanged, still the same editor.
    assert editor.expand_operation_bound(4) is editor
    assert editor.expand_operation_bound(2) is editor
    assert editor.expand_operation_bound(64) is editor
    # The expanded bound is the one the boundary now enforces: an edit that
    # the old bound of 4 would refuse goes through.
    ops = [SetGraphMetadata(key=f"k{i}", value=i) for i in range(32)]
    with pytest.raises(GraphEditRefused, match="exceed the bounded direct edit limit"):
        GraphEditor(store, max_direct_ops=4).apply_direct(_request(), ops)
    outcome = editor.apply_direct(_request(), ops)
    assert outcome.version.version == 2


def test_a_request_must_name_its_author_and_respect_scope_pairing() -> None:
    with pytest.raises(ValueError, match="must name the path"):
        _request(author="   ")
    # goal_id belongs to Goal-scoped edits only: a Workspace request carrying
    # one is misstating its scope, not narrowing it.
    with pytest.raises(ValueError, match="not Goal-local"):
        _request(goal_id="goal-7")


def test_goal_scoped_edit_requires_goal_and_records_it() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(ValueError, match="must name its goal_id"):
        _request(scope=GraphEditScope.GOAL)
    outcome = _editor(store).apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"),
        [UpdateNode(node_id="n1", parameters_patch={"tone": "terse"})],
    )
    assert outcome.version.scope is GraphEditScope.GOAL
    assert outcome.version.goal_id == "goal-7"
    # The tactical version exists, but it is not what reuse resolves to.
    assert store.current("g1").scope is GraphEditScope.GOAL
    assert store.current_reusable("g1").version == 1


def test_workspace_edit_does_not_inherit_a_goals_tactical_version() -> None:
    """A Goal's parameter tweak must not be minted as reusable behavior.

    The next edit's incumbent resolves within the requested edit scope: a
    Workspace edit starts from the latest reusable version (not the chain
    tip, which may be some Goal's tactical adaptation), and a Goal edit
    starts from its own Goal-local line or the reusable baseline — never
    from another Goal's tactics.
    """
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    # goal-7 tactically retunes n1's parameters (v2, GOAL-scoped).
    editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"),
        [UpdateNode(node_id="n1", parameters_patch={"tone": "terse"})],
    )
    # A Workspace metadata edit mints v3 from the reusable base, not v2.
    outcome = editor.apply_direct(_request(), [SetGraphMetadata(key="review", value="on")])
    assert outcome.version.scope is GraphEditScope.WORKSPACE
    assert outcome.prior_version == 2  # linear parent is the chain tip
    assert outcome.version.materialize().nodes[0].parameters == {}  # no 'tone' leak
    # A second Goal does not inherit goal-7's tactics either.
    other = editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-8"),
        [UpdateNode(node_id="n1", parameters_patch={"retries": 2})],
    )
    assert other.version.materialize().nodes[0].parameters == {"retries": 2}
    # goal-7's own next tactical edit still continues its own line.
    own = editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"),
        [UpdateNode(node_id="n1", parameters_patch={"tone": "terse", "depth": 3})],
    )
    assert own.version.materialize().nodes[0].parameters == {"tone": "terse", "depth": 3}


def test_workspace_edit_with_only_tactical_versions_has_no_incumbent() -> None:
    """Tactical versions are not reusable material: nothing to inherit from.

    With no reusable version filed, a Workspace edit is refused rather than
    silently minting a Goal's tactics as Workspace behavior.
    """
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"),
        [UpdateNode(node_id="n1", parameters_patch={"tone": "terse"})],
    )
    fresh = _graph()
    store.append(
        GraphVersion(
            graph_id="g2",
            workspace_id=WS,
            project_id=PROJECT,
            version=1,
            content_hash=fresh.content_hash,
            definition_json=fresh.model_dump_json(),
            scope=GraphEditScope.GOAL,
            mode=GraphEditMode.DIRECT,
            author=AUTHOR,
            parent_version=None,
            goal_id="goal-9",
        )
    )
    with pytest.raises(UnknownVersion, match="no filed Graph"):
        editor.apply_direct(_request(graph_id="g2"), [SetGraphMetadata(key="review", value="on")])


# --- implicit authorization -------------------------------------------------------


def test_edit_cannot_introduce_bindings_outside_authorization() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    request = _request(authorized_binding_ids=frozenset({"bind-search"}))
    with pytest.raises(ImplicitAuthorizationExpansion, match="bind-shell"):
        _editor(store).apply_direct(
            request, [AddNode(node=_node("n2", binding_ids=["bind-shell"]))]
        )
    # The same edit passes when the binding is explicitly authorized.
    outcome = _editor(store).apply_direct(
        _request(authorized_binding_ids=frozenset({"bind-search", "bind-shell"})),
        [AddNode(node=_node("n2", binding_ids=["bind-shell"]))],
    )
    assert outcome.version.version == 2


def test_edits_without_declared_authorization_are_denied() -> None:
    # An empty authorized set is a real fact: the actor may reference no
    # bindings, so the zero-permission case is at least as restrictive as a
    # nonempty one. Human unrestricted editing must opt in explicitly.
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(ImplicitAuthorizationExpansion, match="bind-search"):
        _editor(store).apply_direct(
            _request(), [AddNode(node=_node("n2", binding_ids=["bind-search"]))]
        )


def test_unrestricted_human_editor_may_skip_binding_authorization() -> None:
    # The human-editor path opts out explicitly rather than by leaving the
    # authorized set empty.
    store = InMemoryGraphVersionStore()
    _file(store)
    outcome = _editor(store).apply_direct(
        _request(unrestricted_bindings=True), [AddNode(node=_node("n2"))]
    )
    assert outcome.version.version == 2


# --- evolve mode -------------------------------------------------------------------


def _producer(candidates: list[Graph]):
    def produce(incumbent: Graph, n: int) -> list[GraphCandidate]:
        return [GraphCandidate(graph=c, origin="test-producer") for c in candidates[:n]]

    return produce


def test_evolve_commits_the_best_improving_candidate() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    better = _graph(nodes=[_node("n1"), _node("n2")])
    worse = _graph(name="worse")
    editor = _editor(
        store,
        candidate_producer=_producer([worse, better]),
        objective=lambda g: float(len(g.nodes)),
    )
    outcome = editor.apply_evolve(_request(), population=2)

    assert outcome.version.version == 2
    assert outcome.version.mode is GraphEditMode.EVOLVE
    assert outcome.score_before == 1.0
    assert outcome.score_after == 2.0
    # The committed version is byte-for-byte the evaluated candidate.
    assert outcome.version.content_hash == better.content_hash


def test_evolve_keeps_incident_when_no_candidate_improves() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(
        store, candidate_producer=_producer([_graph(name="a")]), objective=lambda g: 1.0
    )
    with pytest.raises(MissingEvidence, match="no candidate beat the incumbent"):
        editor.apply_evolve(_request())
    assert store.current("g1").version == 1


def test_evolve_is_pessimistic_about_missing_measurements() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)

    def broken_objective(graph: Graph) -> float:
        raise RuntimeError("evaluator down")

    editor = _editor(
        store,
        candidate_producer=_producer([_graph(nodes=[_node("n1"), _node("n2")])]),
        objective=broken_objective,
    )
    with pytest.raises(MissingEvidence, match="evaluator down"):
        editor.apply_evolve(_request())
    with pytest.raises(MissingEvidence, match="no objective"):
        _editor(store, candidate_producer=_producer([_graph()])).apply_evolve(_request())
    assert store.current("g1").version == 1


def test_search_modes_refuse_unknown_graphs_and_missing_producers() -> None:
    """The search fence is one fence: no filed Graph to improve, or no
    producer to propose candidates, refuses both search modes alike."""
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(UnknownVersion, match="no filed Graph"):
        _editor(
            store, candidate_producer=_producer([_graph()]), objective=lambda g: 1.0
        ).apply_evolve(_request(graph_id="missing"))
    with pytest.raises(UnknownVersion, match="no filed Graph"):
        _editor(
            store, candidate_producer=_producer([_graph()]), objective=lambda g: 1.0
        ).apply_hill_climb(_request(graph_id="missing"))
    with pytest.raises(GraphEditRefused, match="no candidate producer"):
        _editor(store).apply_evolve(_request())
    with pytest.raises(GraphEditRefused, match="no candidate producer"):
        _editor(store).apply_hill_climb(_request())


def test_evolve_is_never_goal_scoped() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store, candidate_producer=_producer([_graph()]), objective=lambda g: 2.0)
    with pytest.raises(GraphEditRefused, match="not Goal-local"):
        editor.apply_evolve(_request(scope=GraphEditScope.GOAL, goal_id="goal-7"))


# --- hill-climb mode -----------------------------------------------------------------


def test_evolve_refuses_an_empty_candidate_population() -> None:
    """A producer that proposes nothing has measured nothing: refusal, not
    a silent keep-old that would look like an accepted no-op."""
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store, candidate_producer=_producer([]), objective=lambda g: 1.0)
    with pytest.raises(MissingEvidence, match="proposed no candidates"):
        editor.apply_evolve(_request())
    assert store.current("g1").version == 1


def test_evolve_never_commits_a_byte_identical_candidate() -> None:
    """Measurement alone is not a mutation: a candidate that scores strictly
    higher but is byte-for-byte the incumbent is refused by the hash fence
    even though selection picked it."""
    store = InMemoryGraphVersionStore()
    _file(store)
    calls = {"n": 0}

    def objective(graph: Graph) -> float:
        calls["n"] += 1
        return 1.0 if calls["n"] == 1 else 2.0

    editor = _editor(store, candidate_producer=_producer([_graph()]), objective=objective)
    with pytest.raises(NoOpEdit, match="byte-identical"):
        editor.apply_evolve(_request())
    assert store.current("g1").version == 1


def test_hill_climb_climbs_one_version_per_accepted_step() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    step1 = _graph(nodes=[_node("n1"), _node("n2")])
    step2 = _graph(nodes=[_node("n1"), _node("n2"), _node("n3")])
    seen: list[Graph] = []

    def produce(incumbent: Graph, n: int) -> list[GraphCandidate]:
        seen.append(incumbent)
        if len(seen) == 1:
            return [GraphCandidate(graph=step1)]
        return [GraphCandidate(graph=step2)]

    editor = _editor(store, candidate_producer=produce, objective=lambda g: float(len(g.nodes)))
    outcome = editor.apply_hill_climb(_request())

    assert outcome.steps == 2
    assert outcome.score_before == 1.0
    assert outcome.score_after == 3.0
    # Each accepted step minted its own addressable version.
    assert [v.version for v in store.versions("g1")] == [1, 2, 3]
    assert store.get("g1", 2).mode is GraphEditMode.HILL_CLIMB
    assert store.get("g1", 3).mode is GraphEditMode.HILL_CLIMB


def test_hill_climb_stops_at_a_local_optimum_and_keeps_the_incumbent() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(
        store,
        candidate_producer=_producer([_graph(name="no improvement")]),
        objective=lambda g: 5.0,
    )
    with pytest.raises(MissingEvidence, match="incumbent kept"):
        editor.apply_hill_climb(_request())
    assert store.current("g1").version == 1


def test_hill_climb_respects_its_step_bound() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    calls: list[int] = []

    def produce(incumbent: Graph, n: int) -> list[GraphCandidate]:
        calls.append(len(calls))
        # Each round proposes one more node than the last, so the candidate is
        # always strictly better under the node-count objective.
        candidate = _graph(nodes=[_node("n1"), *(_node(f"extra{i}") for i in range(len(calls)))])
        return [GraphCandidate(graph=candidate)]

    editor = _editor(store, candidate_producer=produce, objective=lambda g: float(len(g.nodes)))
    outcome = editor.apply_hill_climb(_request(), max_steps=2)
    assert outcome.steps == 2
    assert len(calls) == 2


# --- historical Run provenance -------------------------------------------------------


async def test_historical_runs_keep_their_exact_graph_version_after_mutations() -> None:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WS)
    project = await projects.create(
        workspace_id=WS, parent_project_id=root.project_id, name="Editing"
    )
    runs = InMemoryRunStore(project_store=projects)
    store = InMemoryGraphVersionStore()

    v1_graph = Graph(
        workspace_id=WS,
        project_id=project.project_id,
        name="the version that ran",
        nodes=[_node("n1", "format")],
    )
    _mint_first(store, v1_graph)  # files v1
    run = await runs.create_run(v1_graph, actor_principal_id="user:editor-test")

    # The root Agent mutates the Graph twice after the Run was admitted.
    editor = GraphEditor(store)
    editor.apply_direct(
        _request(graph_id=v1_graph.graph_id, project_id=project.project_id),
        [AddNode(node=_node("n2"))],
    )
    editor.apply_direct(
        _request(graph_id=v1_graph.graph_id, project_id=project.project_id),
        [SetGraphMetadata(key="tuned", value="hill-climb round")],
    )

    admitted = await runs.get_run(run.run_id)
    # The Run still names the exact definition it was admitted against —
    # not the current version, not a hash pointing at latest state.
    assert admitted.graph.content_hash == v1_graph.content_hash
    materialized = admitted.graph.materialize()
    assert materialized.name == "the version that ran"
    assert len(materialized.nodes) == 1
    # Each stored version likewise resolves to its own pinned bytes: v2 keeps
    # the node it added and none of v3's metadata, v3 keeps its own.
    v2 = store.get(v1_graph.graph_id, 2)
    v3 = store.get(v1_graph.graph_id, 3)
    assert len(v2.materialize().nodes) == 2
    assert "tuned" not in v2.materialize().metadata
    assert v3.materialize().metadata["tuned"] == "hill-climb round"
    assert v2.materialize().content_hash == v2.content_hash
    assert v3.materialize().content_hash == v3.content_hash
    assert store.current(v1_graph.graph_id).version == 3
    assert store.current(v1_graph.graph_id).content_hash != admitted.graph.content_hash


# --- the promotion door ----------------------------------------------------------------


_PROTECTED: dict[PromotionScope, frozenset[str]] = {scope: frozenset() for scope in PromotionScope}


def _contract() -> PromotionContract:
    return PromotionContract(protected_refs=_PROTECTED)


def test_goal_scoped_version_cannot_enter_the_promotion_door() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"), [AddNode(node=_node("n2"))]
    )
    tactical = store.current("g1")
    with pytest.raises(GraphEditRefused, match="not a reusable candidate"):
        editor.to_promotion_candidate(
            tactical.graph_id,
            tactical.version,
            subject="tuned pipeline",
            evaluator_run_ids=("run-1",),
            evaluator_versions={"eval": "1.0"},
        )


def test_promotion_door_emits_a_contract_candidate_with_independent_evidence() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    outcome = editor.apply_direct(_request(), [AddNode(node=_node("n2"))])

    candidate = editor.to_promotion_candidate(
        "g1",
        outcome.version.version,
        subject="review pipeline",
        evaluator_run_ids=("eval-run-1", "eval-run-2"),
        evaluator_versions={"fitness": "1.2", "security": "3.0"},
    )
    assert candidate.scope is PromotionScope.TEMPLATE
    assert candidate.author == AUTHOR
    assert candidate.provenance == "graph-editor:direct"
    assert candidate.proposed_content_hash == outcome.version.content_hash
    assert candidate.evidence.evaluation_run_ids == ("eval-run-1", "eval-run-2")

    # Independent authority + evidence: the door opens.
    record = _contract().evaluate(
        candidate,
        PromotionApproval(approver="human:operator", reason="measured on held-out runs"),
        current_version=candidate.base_version,
        current_content_hash=candidate.base_content_hash,
    )
    assert record.new_version == candidate.base_version + 1


def test_promoting_the_filing_version_is_refused_for_want_of_a_base() -> None:
    """Version 1 is the reusable baseline itself: production resolves nothing
    earlier, so the door's base search finds no base — and the candidate
    contract refuses a candidate carrying an empty base hash. The first
    filing is not promotable material; a later version derived from it is."""
    store = InMemoryGraphVersionStore()
    _file(store)
    with pytest.raises(ValueError, match="must carry both base and proposed content hashes"):
        _editor(store).to_promotion_candidate(
            "g1",
            1,
            subject="initial filing",
            evaluator_run_ids=("run-1",),
            evaluator_versions={"fitness": "1.0"},
        )


def test_a_goal_tactic_between_reusable_versions_is_skipped_as_base() -> None:
    """The promotion door's base is the newest *reusable* version before the
    candidate — goal-7's tactical v2 is not what production resolves, so the
    candidate's base is v1, not the tactical line it was minted beside."""
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    editor.apply_direct(
        _request(scope=GraphEditScope.GOAL, goal_id="goal-7"), [AddNode(node=_node("n2"))]
    )
    outcome = editor.apply_direct(_request(), [AddNode(node=_node("n3"))])
    assert outcome.version.version == 3
    candidate = editor.to_promotion_candidate(
        "g1",
        outcome.version.version,
        subject="review pipeline",
        evaluator_run_ids=("run-1",),
        evaluator_versions={"fitness": "1.0"},
    )
    assert candidate.base_version == 1


def test_self_authorization_is_refused_at_the_contract() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    outcome = editor.apply_direct(_request(), [AddNode(node=_node("n2"))])
    candidate = editor.to_promotion_candidate(
        "g1",
        outcome.version.version,
        subject="review pipeline",
        evaluator_run_ids=("eval-run-1",),
        evaluator_versions={"fitness": "1.2"},
    )
    # The authoring path cannot also be the deciding authority — and the
    # check fires on the original principal, not the editor-prefixed string:
    # the author who produced the edit cannot approve the candidate under
    # their own identity just because the candidate carries tool provenance.
    with pytest.raises(PromotionRefused, match="self-approval"):
        _contract().evaluate(
            candidate,
            PromotionApproval(approver=AUTHOR, reason="I made it, I like it"),
            current_version=candidate.base_version,
            current_content_hash=candidate.base_content_hash,
        )
    with pytest.raises(PromotionRefused, match="self-approval"):
        _contract().evaluate(
            candidate,
            PromotionApproval(approver=candidate.author, reason="same principal, again"),
            current_version=candidate.base_version,
            current_content_hash=candidate.base_content_hash,
        )


def test_promotion_requires_evaluation_evidence() -> None:
    store = InMemoryGraphVersionStore()
    _file(store)
    editor = _editor(store)
    outcome = editor.apply_direct(_request(), [AddNode(node=_node("n2"))])
    candidate = editor.to_promotion_candidate(
        "g1",
        outcome.version.version,
        subject="review pipeline",
        evaluator_run_ids=(),
        evaluator_versions={"fitness": "1.2"},
    )
    with pytest.raises(PromotionRefused, match="evidence"):
        _contract().evaluate(
            candidate,
            PromotionApproval(approver="human:operator", reason="looks good"),
            current_version=candidate.base_version,
            current_content_hash=candidate.base_content_hash,
        )


# --- store contract ---------------------------------------------------------------------


def test_store_is_append_only_and_refuses_rewrites() -> None:
    store: GraphVersionStore = InMemoryGraphVersionStore()
    _file(store)
    v1 = store.get("g1", 1)

    def rewritten(version: int) -> GraphVersion:
        return GraphVersion(
            graph_id="g1",
            workspace_id=WS,
            project_id=PROJECT,
            version=version,
            content_hash="0" * 64,
            definition_json=v1.definition_json,
            scope=GraphEditScope.WORKSPACE,
            mode=GraphEditMode.DIRECT,
            author="attacker",
            parent_version=None,
        )

    with pytest.raises(GraphEditError, match="append-only"):
        store.append(rewritten(version=1))  # rewriting history
    with pytest.raises(GraphEditError, match="append-only"):
        store.append(rewritten(version=3))  # skipping the next version


def test_unknown_version_read_is_a_named_error() -> None:
    store = InMemoryGraphVersionStore()
    with pytest.raises(UnknownVersion):
        store.get("g1", 4)
    assert store.current("g1") is None
    assert store.current_reusable("g1") is None
