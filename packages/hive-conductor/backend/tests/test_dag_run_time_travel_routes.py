"""Design Studio time-travel routes over the canonical durable spine (#1615).

GET  /v1/dag-runs/{run_id}/time-travel            — event-sequence timeline
GET  /v1/dag-runs/{run_id}/time-travel/{n}        — inspect-only view at n
POST /v1/dag-runs/{run_id}/time-travel/{n}/fork   — child Run with a reason

The suite drives the route handlers exactly as AuthMiddleware would deliver a
request (the fabricated-Request style of test_dag_run_cancel_route.py) against
a real InMemoryRunStore + CanonicalDurableRunStore bridge. It pins:

- the timeline is the #1612 durable history, keyed by sequence, with fence
  decisions as first-class rows read from the persisted human answers;
- inspection projects only evidence recorded at or before the epoch —
  eval-on-Run scores, Goal/Rubric revisions, artifact refs — never a sidecar;
- fork creates a QUEUED child through #1612 with the fork provenance fact and
  never writes the source Run; a blank reason is refused;
- the authorization shape matches cancel: scoped reads (#1174), the
  initiator/administrator mutation gate (#2466), non-disclosing 404s, and a
  503 (never a fabricated timeline) when no canonical bridge is wired.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest
from fastapi import HTTPException
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    HitlAuthorization,
    InMemoryGraphContinuationStore,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.execution_state import GraphExecutionState
from maistro.graph.nodes import BaseNode, NodeContext, pause_until
from maistro.identity import Principal
from maistro.runs import InMemoryRunStore, RunStatus
from maistro.runs.model import EvalMethod, RunEvalScore
from maistro.runs.scoped_reads import ScopedRunReader

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) in sys.path:
    sys.path.remove(str(_BACKEND))
sys.path.insert(0, str(_BACKEND))

pytestmark = [pytest.mark.contract("behavioral"), pytest.mark.scope("integration")]

_USER = "tt1615-initiator"
_PEER = "tt1615-peer"
_OUTSIDER = "tt1615-outsider"


class _ScopedRequest:
    """Just what the dag-runs handlers read off a request: `state.principal`."""

    def __init__(self, user_id: str) -> None:
        self.state = SimpleNamespace(principal=Principal(user_id=user_id, username=user_id))


class _StepIn(BaseModel):
    pass


class _StepOut(BaseModel):
    text: str = "done"


class _Counting(BaseNode[_StepIn, _StepOut]):
    kind: ClassVar[str] = "test.tt1615.counting"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _StepIn
    output_schema: ClassVar[type[BaseModel]] = _StepOut

    async def _execute(self, inputs: _StepIn, ctx: NodeContext) -> _StepOut:
        return _StepOut()


class _Ask(BaseNode[_StepIn, _StepOut]):
    kind: ClassVar[str] = "test.tt1615.ask"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _StepIn
    output_schema: ClassVar[type[BaseModel]] = _StepOut

    async def _execute(self, inputs: _StepIn, ctx: NodeContext) -> _StepOut:
        answered = ((ctx.metadata or {}).get("hitl_answers") or {}).get(ctx.node_id)
        if answered is not None:
            return _StepOut(text=str(answered.get("decision") or ""))
        pause_until("awaiting_human_review", metadata={"fence_point": "evaluate.accept"})
        return _StepOut(text="UNREACHABLE")


def _resolver() -> Any:
    nodes = {"a": _Counting(), "b": _Ask(), "c": _Counting()}
    return lambda node_id, graph: nodes[node_id]


def _chain(workspace_id: str, project_id: str) -> Graph:
    return Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="tt1615 loop",
        nodes=[
            Node(node_id="a", node_type=_Counting.kind),
            Node(node_id="b", node_type=_Ask.kind),
            Node(node_id="c", node_type=_Counting.kind),
        ],
        edges=[Edge(from_node="a", to_node="b"), Edge(from_node="b", to_node="c")],
    )


async def _completed_loop(
    user_id: str,
    monkeypatch: pytest.MonkeyPatch,
    *,
    goal_id: str | None = None,
    goal_revision: int | None = None,
    with_projection_row: bool = True,
    fence: bool = False,
) -> SimpleNamespace:
    """A completed canonical loop Run with one answered fence, bridged to the
    engine singleton the routes read, plus its projection row.

    ``goal_id``/``goal_revision`` bind the Run to a Goal through ``create_run``'s
    immutable admission fields (#1572), which is what the inspection seam
    discloses as ``goal_context``. ``fence=True`` settles the pause through the
    fence door (``accept_hitl``), so the append-only ``fence_decisions``
    ledger carries the decision; the default raw ``submit_hitl_answer`` door
    writes only ``hitl_answers`` and is deliberately not a fence decision."""
    import services.engine as engine_mod
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import canonical_store_for_tests, create_workspace

    view = await create_workspace(
        creator_user_id=user_id,
        name="TT1615",
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    workspaces = canonical_store_for_tests()
    project_store = workspaces.project_store
    root = await project_store.root_for_workspace(view.id)
    project = await project_store.create(
        workspace_id=view.id, parent_project_id=root.project_id, name="tt1615 loop"
    )
    run_store = InMemoryRunStore(project_store=project_store)
    durable = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    graph = _chain(view.id, project.project_id)
    run = await run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id=user_id,
        goal_id=goal_id,
        goal_revision=goal_revision,
        provenance=(
            {
                "goal_id": "rubric-tt1615-goal",
                "goal_revision": 1,
                "rubric_id": "rubric-tt1615",
                "rubric_revision": 2,
            }
            if fence
            else None
        ),
    )
    paused = await run_durable_graph(
        graph,
        store=durable,
        node_resolver=_resolver(),
        run_id=run.run_id,
        run_store=run_store,
        actor_principal_id=user_id,
    )
    assert paused.status is RunStatus.PAUSED

    async def _allow(_principal: str, _workspace_id: str) -> bool:
        return True

    if fence:
        authorization = HitlAuthorization(
            effective_principal=user_id,
            workspace_ids=frozenset({view.id}),
            membership_check=_allow,
        )
        # Park first, then accept: two ledger decisions at one node, so the
        # timeline proves the append-only history survives later settlement.
        await durable.park_hitl(run.run_id, "b", authorization=authorization)
        answered = await durable.accept_hitl(
            run.run_id,
            "b",
            gate_passed=True,
            authorization=authorization,
        )
    else:
        answered = await durable.submit_hitl_answer(
            run.run_id,
            "b",
            {
                "decision": "accept",
                "rubric_id": "rubric-tt1615",
                "rubric_revision": 2,
                "answered_at": datetime.now(UTC).isoformat(),
            },
            authorization=HitlAuthorization(
                effective_principal=user_id,
                workspace_ids=frozenset({view.id}),
                membership_check=_allow,
            ),
        )
    assert answered.status is RunStatus.QUEUED
    finished = await resume_durable_graph(
        run.run_id, store=durable, node_resolver=_resolver(), run_store=run_store
    )
    assert finished.status is RunStatus.COMPLETED

    reader = ScopedRunReader(run_store, workspaces, project_store)
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=run_store, run_reader=reader, graph_run_store=durable),
    )
    if with_projection_row:
        await get_dag_run_store().start_run(
            run_id="tt1615-row",
            user_id=user_id,
            workspace_id=view.id,
            canonical_run_id=run.run_id,
        )
    return SimpleNamespace(
        view=view,
        run_store=run_store,
        durable=durable,
        reader=reader,
        workspaces=workspaces,
        run_id=run.run_id,
        record=finished,
    )


async def test_timeline_lists_sequences_and_fence_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch, fence=True)
    response = await timeline_route("tt1615-row", _ScopedRequest(_USER))

    sequences = response["sequences"]
    assert sequences, "a completed loop recorded no epochs"
    assert [row["sequence"] for row in sequences] == list(range(1, len(sequences) + 1))
    assert response["latest_sequence"] == len(sequences)
    assert response["canonical_run_id"] == env.run_id
    for row in sequences:
        assert row["state_hash"] and row["graph_snapshot_hash"]

    # The answered fence surfaces as first-class rows projected from the
    # append-only decision ledger — the park AND the later accept at the same
    # node, in decision order (the resume-answer map would have collapsed to
    # one overwrite). Each row carries the rubric identity cited at decision
    # time; the raw resume answers themselves are not decision history.
    decisions = response["fence_decisions"]
    assert [row["decision"] for row in decisions] == ["park", "accept"]
    assert {row["node_id"] for row in decisions} == {"b"}
    accept_row = decisions[1]
    assert accept_row["rubric_id"] == "rubric-tt1615"
    assert accept_row["rubric_revision"] == 2
    assert accept_row["answered_at"]
    assert response["fork"] is None, "the source Run is not a fork"


async def test_inspection_projects_only_evidence_at_or_before_epoch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from routes.dag_runs import get_time_travel_inspection as inspection_route

    env = await _completed_loop(_USER, monkeypatch)
    timeline = await env.durable.state_timeline(env.run_id)
    assert len(timeline) >= 3
    interior = timeline[1]
    node_run = env.record.node_runs[0]
    attempt = env.record.attempts[0]

    def _score(eval_id: str, scored_at: datetime, revision: int) -> RunEvalScore:
        return RunEvalScore(
            eval_id=eval_id,
            run_id=env.run_id,
            node_run_id=node_run.node_run_id,
            attempt_id=attempt.attempt_id,
            goal_id="goal-tt1615",
            goal_revision=1,
            rubric_id="rubric-tt1615",
            rubric_revision=revision,
            dimension_id="clarity",
            raw_score=4.0 if revision == 1 else 5.0,
            passed=True,
            method=EvalMethod.DETERMINISTIC,
            scored_at=scored_at,
        )

    early = _score("eval-early", interior.recorded_at - timedelta(seconds=1), 1)
    # The later score lands between the interior and final epochs: visible at
    # the final position, never at position 2 — append-only Run evidence.
    midpoint = interior.recorded_at + (timeline[-1].recorded_at - interior.recorded_at) / 2
    late = _score("eval-late", midpoint, 2)
    await env.run_store.record_eval_score(early)
    await env.run_store.record_eval_score(late)

    response = await inspection_route("tt1615-row", 2, _ScopedRequest(_USER))
    assert response["sequence"] == 2
    assert response["state_hash"] == interior.state_hash
    assert response["event_count"] == 2
    # Only the score recorded at or before the epoch is evidence at position 2.
    assert [row["eval_id"] for row in response["scores"]] == ["eval-early"]
    assert response["eval_identity"] == {
        "goal_id": "goal-tt1615",
        "goal_revision": 1,
        "rubric_id": "rubric-tt1615",
        "rubric_revision": 1,
    }
    # The later score is visible at the final position — append-only evidence.
    final = await inspection_route("tt1615-row", len(timeline), _ScopedRequest(_USER))
    assert {row["eval_id"] for row in final["scores"]} == {"eval-early", "eval-late"}
    assert final["eval_identity"]["rubric_revision"] == 2


async def test_inspection_relays_blackboard_artifact_refs(monkeypatch: pytest.MonkeyPatch) -> None:
    from routes.dag_runs import get_time_travel_inspection as inspection_route

    env = await _completed_loop(_USER, monkeypatch)
    record = await env.durable.get(env.run_id)
    assert record is not None
    values = record.graph_state.model_dump(mode="json")
    artifact = {"artifact_id": "artifact-tt1615", "kind": "product_spec", "claims": []}
    values["blackboard_snapshot"] = {"artifact::req-1": artifact}
    updated = await env.durable.update(
        record.model_copy(
            update={
                "graph_state": GraphExecutionState.model_validate(values),
                "version": record.version + 1,
            }
        )
    )
    latest = len(await env.durable.state_timeline(env.run_id))
    response = await inspection_route("tt1615-row", latest, _ScopedRequest(_USER))
    assert response["artifact_refs"] == [
        {"key": "artifact::req-1", "artifact_id": "artifact-tt1615", "record": artifact}
    ]
    assert updated.run.run_id == env.run_id


async def test_fork_creates_queued_child_and_never_writes_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route

    from maistro.runs.model import DURABLE_GRAPH_FORK_PROVENANCE

    env = await _completed_loop(_USER, monkeypatch)
    before = await env.durable.get(env.run_id)
    assert before is not None
    timeline_before = len(await env.durable.state_timeline(env.run_id))

    receipt = await fork_route(
        "tt1615-row",
        1,
        TimeTravelForkRequest(reason="retry the explore wave"),
        _ScopedRequest(_USER),
    )
    assert receipt["parent_run_id"] == env.run_id
    assert receipt["status"] == "queued"
    assert receipt["source_event_sequence"] == 1
    assert receipt["reason"] == "retry the explore wave"
    child_id = receipt["child_run_id"]
    assert child_id != env.run_id

    child = await env.run_store.get_run(child_id)
    assert child is not None
    assert child.status is RunStatus.QUEUED
    assert child.parent_run_id == env.run_id
    fact = child.provenance[DURABLE_GRAPH_FORK_PROVENANCE]
    assert fact["parent_run_id"] == env.run_id
    assert fact["source_event_sequence"] == 1
    assert fact["reason"] == "retry the explore wave"
    child_record = await env.durable.get(child_id)
    assert child_record is not None
    assert child_record.graph_state.run_id == child_id
    assert child_record.graph_state.active_node_ids == ("a",)

    # The source history stays exactly as it was: same status, same NodeRuns,
    # same timeline length. Fork branches identity; it never rewrites history.
    after = await env.durable.get(env.run_id)
    assert after is not None
    assert after.run.status is before.run.status is RunStatus.COMPLETED
    assert [nr.node_run_id for nr in after.node_runs] == [nr.node_run_id for nr in before.node_runs]
    assert len(await env.durable.state_timeline(env.run_id)) == timeline_before


async def test_fork_refuses_blank_reason_and_out_of_range_positions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route

    env = await _completed_loop(_USER, monkeypatch)
    total = len(await env.durable.state_timeline(env.run_id))

    with pytest.raises(HTTPException) as blank:
        await fork_route(
            "tt1615-row", 1, TimeTravelForkRequest(reason="   "), _ScopedRequest(_USER)
        )
    assert blank.value.status_code == 422

    for bad in (0, total + 1):
        with pytest.raises(HTTPException) as out:
            await inspection_route("tt1615-row", bad, _ScopedRequest(_USER))
        assert out.value.status_code == 404
        with pytest.raises(HTTPException) as out_fork:
            await fork_route(
                "tt1615-row",
                bad,
                TimeTravelForkRequest(reason="why"),
                _ScopedRequest(_USER),
            )
        assert out_fork.value.status_code == 404

    with pytest.raises(HTTPException) as unknown:
        await inspection_route("no-such-run", 1, _ScopedRequest(_USER))
    assert unknown.value.status_code == 404


async def test_visible_run_without_graph_history_answers_honest_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route
    from services.dag_run_store import get_dag_run_store

    env = await _completed_loop(_USER, monkeypatch)
    graph = _chain(env.view.id, env.record.run.graph.project_id)
    plain = await env.run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=_USER
    )
    await get_dag_run_store().start_run(
        run_id="tt1615-plain",
        user_id=_USER,
        workspace_id=env.view.id,
        canonical_run_id=plain.run_id,
    )
    timeline = await timeline_route("tt1615-plain", _ScopedRequest(_USER))
    assert timeline["sequences"] == []
    assert timeline["latest_sequence"] == 0
    assert timeline["cause"]
    with pytest.raises(HTTPException) as exc:
        await inspection_route("tt1615-plain", 1, _ScopedRequest(_USER))
    assert exc.value.status_code == 404


async def test_reads_are_scoped_and_fork_needs_initiator_or_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    from maistro.workspaces.model import WorkspaceRole

    env = await _completed_loop(_USER, monkeypatch)
    await env.workspaces.set_membership(env.view.id, user_id=_PEER, role=WorkspaceRole.MEMBER)

    # A peer member reads the timeline (#1152: membership admits reads)...
    peer_read = await timeline_route("tt1615-row", _ScopedRequest(_PEER))
    assert peer_read["sequences"]
    # ...but the fork is a lifecycle mutation: initiator-or-administrator only
    # (#2466), refused with the same non-disclosing 404 as a missing run.
    with pytest.raises(HTTPException) as peer_fork:
        await fork_route(
            "tt1615-row", 1, TimeTravelForkRequest(reason="peer try"), _ScopedRequest(_PEER)
        )
    assert peer_fork.value.status_code == 404

    # An outsider gets the non-disclosing 404 on every surface.
    for call in (
        lambda: timeline_route("tt1615-row", _ScopedRequest(_OUTSIDER)),
        lambda: fork_route(
            "tt1615-row",
            1,
            TimeTravelForkRequest(reason="outsider try"),
            _ScopedRequest(_OUTSIDER),
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 404


async def test_routes_refuse_while_the_spine_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import services.engine as engine_mod
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch)
    # The projection stays readable, but no durable bridge is wired: the
    # routes must refuse with 503, never fabricate positions from projection.
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=env.run_store, run_reader=env.reader, graph_run_store=None),
    )
    for call in (
        lambda: timeline_route("tt1615-row", _ScopedRequest(_USER)),
        lambda: inspection_route("tt1615-row", 1, _ScopedRequest(_USER)),
        lambda: fork_route(
            "tt1615-row", 1, TimeTravelForkRequest(reason="why"), _ScopedRequest(_USER)
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 503


async def test_proof_run_opens_in_studio_time_travel_and_forks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Acceptance (#1615): Studio opens a #795/#989 proof Run, steps to an
    earlier sequence, reads why the winning variant won from timeline +
    eval-on-Run, and forks through #1612 — no sidecar.

    The real `run_design_loop_proof` scenario runs unchanged; the test only
    captures the durable store the proof builds internally so the product
    routes can be bridged to the very same spine the proof wrote.
    """
    import services.engine as engine_mod
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import canonical_store_for_tests, create_workspace

    import maistro_design.proof as proof_mod
    from maistro.ontology import InMemoryOntology
    from maistro.projects.rubric_store import RubricStore
    from maistro_design.proof import (
        PLANTED_DIMENSION_ID,
        PROOF_GOAL_ID,
        InMemoryGoalRevisionCatalog,
        run_design_loop_proof,
    )

    captured: dict[str, Any] = {}
    real_cont = proof_mod.InMemoryGraphContinuationStore
    real_store = proof_mod.CanonicalDurableRunStore

    class _CapturingCont(real_cont):  # type: ignore[misc,valid-type]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            captured["cont"] = self

    class _CapturingStore(real_store):  # type: ignore[misc,valid-type]
        def __init__(self, run_store: Any, cont: Any, *args: Any, **kwargs: Any) -> None:
            super().__init__(run_store, cont, *args, **kwargs)
            captured["durable"] = self

    monkeypatch.setattr(proof_mod, "InMemoryGraphContinuationStore", _CapturingCont)
    monkeypatch.setattr(proof_mod, "CanonicalDurableRunStore", _CapturingStore)

    view = await create_workspace(
        creator_user_id=_USER,
        name="TT1615 proof",
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    workspaces = canonical_store_for_tests()
    project_store = workspaces.project_store
    root = await project_store.root_for_workspace(view.id)
    project = await project_store.create(
        workspace_id=view.id, parent_project_id=root.project_id, name="proof"
    )
    run_store = InMemoryRunStore(project_store=project_store)
    goals = InMemoryGoalRevisionCatalog()
    rubrics = RubricStore(InMemoryOntology(), goals)
    proof = await run_design_loop_proof(
        run_store,
        rubrics,
        goals,
        workspace_id=view.id,
        project_id=project.project_id,
        actor=_USER,
    )
    durable = captured["durable"]
    reader = ScopedRunReader(run_store, workspaces, project_store)
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=run_store, run_reader=reader, graph_run_store=durable),
    )
    await get_dag_run_store().start_run(
        run_id="tt1615-proof",
        user_id=_USER,
        workspace_id=view.id,
        canonical_run_id=proof.run_id,
    )

    # The timeline opens on the proof Run. The proof settles its fences
    # through the raw #794 answer door, which writes no fence_decisions
    # ledger, so the projection honestly shows no fabricated decision rows;
    # ledger-backed rows are covered by the fence-door helper tests.
    timeline = await timeline_route("tt1615-proof", _ScopedRequest(_USER))
    assert timeline["canonical_run_id"] == proof.run_id
    assert timeline["latest_sequence"] >= 3
    assert timeline["fence_decisions"] == []

    # Stepping to the launch position is inspect-only and inclusive.
    first = await inspection_route("tt1615-proof", 1, _ScopedRequest(_USER))
    assert first["sequence"] == 1
    assert first["event_count"] == 1
    assert first["goal_context"] == {"goal_id": PROOF_GOAL_ID, "goal_revision": "1"}

    # "Why did this variant win?" is answerable from eval-on-Run alone: the
    # planted failure at Rubric v1 and the passing re-evaluation at v2 are
    # both score rows on the Run, with the exact revisions applied.
    final = await inspection_route(
        "tt1615-proof", timeline["latest_sequence"], _ScopedRequest(_USER)
    )
    planted = [row for row in final["scores"] if row["dimension_id"] == PLANTED_DIMENSION_ID]
    assert any(row["rubric_revision"] == 1 and not row["passed"] for row in planted)
    assert any(row["rubric_revision"] == 2 and row["passed"] for row in planted)
    assert final["eval_identity"]["rubric_revision"] == 2

    # Fork at the launch position through #1612: a queued child, reason durable.
    receipt = await fork_route(
        "tt1615-proof",
        1,
        TimeTravelForkRequest(reason="explore a different thesis"),
        _ScopedRequest(_USER),
    )
    assert receipt["parent_run_id"] == proof.run_id
    assert receipt["status"] == "queued"
    child = await run_store.get_run(receipt["child_run_id"])
    assert child is not None and child.parent_run_id == proof.run_id
    source = await run_store.get_run(proof.run_id)
    assert source is not None and source.status is RunStatus.COMPLETED


async def test_canonical_only_run_answers_all_three_surfaces_without_a_projection_row(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The production path for AC1's proof Run: #795/#989 proofs write no
    dag-run projection row at all, so Studio reaches the Run through the
    inspection seam's canonical fallback (`_canonical_only_detail`) — the
    detail a scoped-reader-authorized Run itself supplies. All three
    time-travel surfaces must answer over that detail, keyed by the canonical
    id the Run carries; no projection row is minted to make the route work."""
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch, with_projection_row=False, fence=True)
    timeline = await timeline_route(env.run_id, _ScopedRequest(_USER))
    assert timeline["run_id"] == env.run_id
    assert timeline["canonical_run_id"] == env.run_id
    assert timeline["sequences"], "the completed loop recorded no epochs"
    decisions = {row["decision"] for row in timeline["fence_decisions"]}
    assert decisions == {"park", "accept"}

    latest = timeline["latest_sequence"]
    inspection = await inspection_route(env.run_id, latest, _ScopedRequest(_USER))
    assert inspection["sequence"] == latest
    assert inspection["event_count"] == len(await env.durable.state_timeline(env.run_id))
    assert inspection["goal_context"] == {"goal_id": "rubric-tt1615-goal", "goal_revision": "1"}

    receipt = await fork_route(
        env.run_id,
        1,
        TimeTravelForkRequest(reason="fork from the canonical-only surface"),
        _ScopedRequest(_USER),
    )
    assert receipt["parent_run_id"] == env.run_id
    assert receipt["status"] == "queued"
    child = await env.run_store.get_run(receipt["child_run_id"])
    assert child is not None and child.parent_run_id == env.run_id
    source = await env.run_store.get_run(env.run_id)
    assert source is not None and source.status is RunStatus.COMPLETED


async def test_routes_refuse_with_503_while_no_engine_is_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a started EngineService there is no bridge to resolve at all:
    every surface answers the spine-unavailable 503, never a projection-shaped
    timeline or inspection. The read seam still sees the row (its Workspace
    authority is the request's own), so what refuses below is the bridge, not
    the read boundary."""
    import services.engine as engine_mod
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route
    from services.dag_run_store import get_dag_run_store

    env = await _completed_loop(_USER, monkeypatch)
    # The projection row stays readable (the engine singleton is what the
    # routes resolve the canonical bridge through; the read seam's Workspace
    # authority is the request's own in-memory store).
    monkeypatch.setattr(engine_mod, "_singleton", None)
    assert env.run_id  # the durable Run exists; only the engine is gone
    await get_dag_run_store().start_run(
        run_id="tt1615-no-engine",
        user_id=_USER,
        workspace_id=env.view.id,
        canonical_run_id=env.run_id,
    )

    for call in (
        lambda: timeline_route("tt1615-no-engine", _ScopedRequest(_USER)),
        lambda: inspection_route("tt1615-no-engine", 1, _ScopedRequest(_USER)),
        lambda: fork_route(
            "tt1615-no-engine", 1, TimeTravelForkRequest(reason="why"), _ScopedRequest(_USER)
        ),
    ):
        with pytest.raises(HTTPException) as exc:
            await call()
        assert exc.value.status_code == 503
        assert exc.value.detail == "canonical execution spine unavailable"


async def test_reads_fail_closed_when_the_authority_layer_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attribution that cannot be ANSWERED is a refusal, not an unattributed
    timeline: a scoped reader or an embedded Run store that errors while
    resolving the canonical Run fails the read closed (the seam's one
    non-disclosing 404), exactly like a resolution that comes back foreign or
    absent. A link that names no real Run is refused the same way — the
    timeline is never served for an unattributable id."""
    import services.engine as engine_mod
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch)

    class _ExplodingReader:
        async def get_run(self, _run_id: str, *, principal_id: str) -> Any:
            raise RuntimeError("reader lost mid-request")

    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(
            run_store=env.run_store, run_reader=_ExplodingReader(), graph_run_store=env.durable
        ),
    )
    for call in (
        lambda: timeline_route("tt1615-row", _ScopedRequest(_USER)),
        lambda: inspection_route("tt1615-row", 1, _ScopedRequest(_USER)),
    ):
        with pytest.raises(HTTPException) as refused:
            await call()
        assert refused.value.status_code == 404

    class _VanishingStore:
        async def get_run(self, _run_id: str) -> None:
            return None

    # Degraded-embedded leg: the Run store stands in for the reader, and a
    # link that resolves to nothing is as unattributable as an error.
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=_VanishingStore(), run_reader=None, graph_run_store=env.durable),
    )
    with pytest.raises(HTTPException) as unattributed:
        await timeline_route("tt1615-row", _ScopedRequest(_USER))
    assert unattributed.value.status_code == 404
    assert env.run_id  # the Run itself still exists; only the link refuses


async def test_inspection_without_a_run_store_still_answers_the_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Attribution rides the scoped reader when the canonical Run store is
    absent from the bridge: the durable state answers, and the eval-on-Run
    evidence is honestly absent — there is no store to read score rows from,
    so none are invented."""
    import services.engine as engine_mod
    from routes.dag_runs import get_time_travel_inspection as inspection_route

    env = await _completed_loop(_USER, monkeypatch)
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=None, run_reader=env.reader, graph_run_store=env.durable),
    )
    response = await inspection_route("tt1615-row", 1, _ScopedRequest(_USER))
    assert response["sequence"] == 1
    assert response["scores"] == []
    assert response["eval_identity"] is None


async def test_inspection_relays_the_seam_disclosed_goal_binding_verbatim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the inspection seam discloses a Goal binding (a Run admitted with
    the immutable #1572 fields), the inspection relays it verbatim — the seam
    is the one Goal-binding reader; the time-travel projection never re-derives
    a competing binding from provenance beside it."""
    from routes.dag_runs import get_time_travel_inspection as inspection_route

    env = await _completed_loop(_USER, monkeypatch, goal_id="goal-tt1615-bound", goal_revision=3)
    latest = len(await env.durable.state_timeline(env.run_id))
    for sequence in (1, latest):
        response = await inspection_route("tt1615-row", sequence, _ScopedRequest(_USER))
        assert response["goal_context"] == {"goal_id": "goal-tt1615-bound", "goal_revision": "3"}


async def test_fork_through_a_degraded_bridge_resolves_the_embedded_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A bridge with a Run store but no wired scoped reader (the degraded mode
    the cancel control also serves) still admits the initiator's fork: the
    mutation gate runs over the embedded Workspace authority, the fork is the
    same #1612 child, and the source is untouched."""
    import services.engine as engine_mod
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route

    env = await _completed_loop(_USER, monkeypatch)
    before = await env.durable.get(env.run_id)
    assert before is not None
    timeline_before = len(await env.durable.state_timeline(env.run_id))
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=env.run_store, run_reader=None, graph_run_store=env.durable),
    )

    receipt = await fork_route(
        "tt1615-row", 1, TimeTravelForkRequest(reason="degraded bridge"), _ScopedRequest(_USER)
    )
    assert receipt["parent_run_id"] == env.run_id
    assert receipt["status"] == "queued"
    child = await env.run_store.get_run(receipt["child_run_id"])
    assert child is not None and child.parent_run_id == env.run_id
    after = await env.durable.get(env.run_id)
    assert after is not None and after.run.status is before.run.status
    assert after.version == before.version
    assert len(await env.durable.state_timeline(env.run_id)) == timeline_before


async def test_fork_answers_503_when_the_workspace_authority_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Authority loss at the mutation gate is 503, not the seam's 404 (#2466):
    translating `EmbeddedRuntimeUnavailable` into "run not found" would tell an
    initiator their Run does not exist because authorization broke. Reads keep
    working through the authority the request started with, so what fails is
    the fork's re-resolution — the mid-request loss this pins."""
    import services.engine as engine_mod
    import services.workspace_authority as workspace_authority
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch)

    async def authority_lost() -> Any:
        raise workspace_authority.EmbeddedRuntimeUnavailable(
            "a database is configured but the maistro-core Container holding the "
            "canonical Workspace store is not running"
        )

    # A degraded bridge (Run store wired, no scoped reader): with a None Run
    # store the route would answer 503 before the gate, and the test would
    # pass for the wrong reason.
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=env.run_store, run_reader=None, graph_run_store=env.durable),
    )
    # Only the fork-time authority lookup is lost: reads still answer.
    timeline = await timeline_route("tt1615-row", _ScopedRequest(_USER))
    assert timeline["sequences"]
    monkeypatch.setattr(workspace_authority, "canonical_workspace_store", authority_lost)

    with pytest.raises(HTTPException) as unavailable:
        await fork_route(
            "tt1615-row", 1, TimeTravelForkRequest(reason="why"), _ScopedRequest(_USER)
        )
    assert unavailable.value.status_code == 503
    assert unavailable.value.detail == "canonical execution spine unavailable"
    # No child was admitted: the Workspace still holds exactly the source Run.
    assert [run.run_id for run in await env.run_store.list_recent_runs(env.view.id)] == [env.run_id]


async def test_fork_answers_503_and_reads_refuse_when_the_engine_has_no_run_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fork is a lifecycle mutation: a bridge with the durable Graph store
    but no canonical Run store cannot admit a child Run, so it refuses with the
    spine-unavailable 503 — the same answer the cancel control gives. The reads
    refuse too, and for a different reason: with neither a scoped reader nor a
    Run store wired, the row's canonical link cannot be attributed to any
    Workspace at all, and the durable spine is never read unattributed — a
    404, never an unattributed timeline."""
    import services.engine as engine_mod
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route

    env = await _completed_loop(_USER, monkeypatch)
    monkeypatch.setattr(
        engine_mod,
        "_singleton",
        SimpleNamespace(run_store=None, run_reader=None, graph_run_store=env.durable),
    )
    with pytest.raises(HTTPException) as unattributed:
        await timeline_route("tt1615-row", _ScopedRequest(_USER))
    assert unattributed.value.status_code == 404
    assert unattributed.value.detail == "run not found"

    with pytest.raises(HTTPException) as unavailable:
        await fork_route(
            "tt1615-row", 1, TimeTravelForkRequest(reason="why"), _ScopedRequest(_USER)
        )
    assert unavailable.value.status_code == 503
    assert unavailable.value.detail == "canonical execution spine unavailable"


async def test_cross_workspace_projection_row_cannot_delegate_a_fork_or_a_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#2466 for the fork, and the read-side attribution twin for the GETs: a
    projection row filed in Workspace X linked to a canonical Run filed in
    Workspace Y cannot delegate the mutation, even for the Run's own initiator
    — who clears the mutation gate against Y and is then refused by the
    row-to-Run attribution check — and it cannot delegate the reads either,
    because ``detail["canonical_run_id"]`` alone is not read authorization
    (the invariant routes/eval_judge.py states for the verdict overlay): the
    Y Run's durable history must never surface through an X row. Every refusal
    is the seam's one non-disclosing 404, no child is admitted, and the Y Run
    never moves."""
    from routes.dag_runs import TimeTravelForkRequest
    from routes.dag_runs import fork_time_travel as fork_route
    from routes.dag_runs import get_run as get_run_route
    from routes.dag_runs import get_time_travel_inspection as inspection_route
    from routes.dag_runs import get_time_travel_timeline as timeline_route
    from services.dag_run_store import get_dag_run_store
    from services.workspace_authority import create_workspace

    # Workspace Y holds the canonical Run; its initiator is the caller.
    env = await _completed_loop(_USER, monkeypatch)
    # Workspace X: the caller owns it, so the read seam serves the row.
    foreign = await create_workspace(
        creator_user_id=_USER,
        name="TT1615 foreign row",
        persona_template_id="pm_fleet",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    assert foreign.id != env.view.id
    await get_dag_run_store().start_run(
        run_id="tt1615-cross-link",
        user_id=_USER,
        workspace_id=foreign.id,
        canonical_run_id=env.run_id,
    )
    detail = await get_run_route("tt1615-cross-link", _ScopedRequest(_USER))
    assert detail["workspace_id"] == foreign.id
    assert detail["canonical_run_id"] == env.run_id

    # The read seam serves the row (its Workspace is the caller's), but the
    # row cannot delegate READS into the Y Run's durable spine: both GET
    # surfaces answer the same non-disclosing 404 as a missing run, and
    # nothing about the foreign Run's history is confirmed.
    with pytest.raises(HTTPException) as timeline_refused:
        await timeline_route("tt1615-cross-link", _ScopedRequest(_USER))
    assert timeline_refused.value.status_code == 404
    with pytest.raises(HTTPException) as inspection_refused:
        await inspection_route("tt1615-cross-link", 1, _ScopedRequest(_USER))
    assert inspection_refused.value.status_code == 404

    before = await env.durable.get(env.run_id)
    assert before is not None
    timeline_before = len(await env.durable.state_timeline(env.run_id))
    with pytest.raises(HTTPException) as refused:
        await fork_route(
            "tt1615-cross-link",
            1,
            TimeTravelForkRequest(reason="cross-workspace attempt"),
            _ScopedRequest(_USER),
        )
    assert refused.value.status_code == 404
    assert refused.value.detail == "run not found"

    # No child was admitted anywhere, and the Y Run keeps its history.
    assert [run.run_id for run in await env.run_store.list_recent_runs(env.view.id)] == [env.run_id]
    after = await env.durable.get(env.run_id)
    assert after is not None
    assert after.run.status is before.run.status is RunStatus.COMPLETED
    assert after.version == before.version
    assert len(await env.durable.state_timeline(env.run_id)) == timeline_before


async def test_malformed_durable_records_never_fabricate_rows_or_facts() -> None:
    """The projection helpers fail closed on malformed durable records: a
    non-mapping answer block, a non-mapping answer, a blank decision, a
    non-mapping provenance, and a non-mapping blackboard each yield no row —
    never a partially invented fence decision, fork fact, or artifact ref."""
    from services.dag_run_time_travel import _artifact_refs, _fence_decisions, _fork_fact

    def _record(metadata: object) -> Any:
        return SimpleNamespace(graph_state=SimpleNamespace(metadata=metadata))

    assert _fence_decisions(None) == []
    assert _fence_decisions(_record(None)) == []
    assert _fence_decisions(_record("not-a-mapping")) == []
    assert _fence_decisions(_record(["not", "a", "mapping"])) == []
    assert _fence_decisions(_record({"fence_decisions": ["not", "a", "mapping"]})) == []
    assert _fence_decisions(_record({"fence_decisions": {"b": "not-a-mapping"}})) == []
    # A malformed entry fails closed without fabricating a row; a
    # well-formed sibling on the same ledger still surfaces.
    rows = _fence_decisions(
        _record(
            {
                "fence_decisions": [
                    "not-a-mapping",
                    {"run_id": "r"},
                    {
                        "run_id": "r",
                        "node_id": "b",
                        "node_run_id": "nr",
                        "decision": "accept",
                        "goal_id": "g",
                        "goal_revision": 1,
                        "rubric_id": "r",
                        "rubric_revision": 1,
                        "gate_passed": True,
                        "decided_by": "u",
                        "decided_at": "2026-01-01T00:00:00",
                    },
                ]
            }
        )
    )
    assert [row["node_id"] for row in rows] == ["b"]
    assert rows[0]["decision"] == "accept"
    assert rows[0]["source"] == "fence_decisions"

    assert _fork_fact(None) is None
    assert _fork_fact("not-a-mapping") is None
    assert _artifact_refs(None) == []
    assert _artifact_refs(["artifact::x"]) == []
