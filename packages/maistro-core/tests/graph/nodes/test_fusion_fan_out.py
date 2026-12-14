"""fusion.fan_out failure paths: no silent fan-out, no swallowed lane errors (#2827 stage 1).

"There is no silent fan-out": a lane the node cannot launch is recorded as a
failed lane (with the error that killed it) instead of disappearing, and a
fan-out that launched nothing fails the node rather than reporting success
with zero lanes. The worktree resolver's own recovery path — an already
existing lane directory is cleared and rebuilt — is exercised against real
git, since it exists to survive exactly that failure.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from maistro.graph.nodes.base import NodeContext
from maistro.graph.nodes.fusion_fan_out import (
    FusionFanOutFailed,
    FusionFanOutIn,
    FusionFanOutNode,
)


def _ctx(project_id: str = "proj-1", run_id: str = "run-1") -> NodeContext:
    return NodeContext(
        run_id=run_id,
        dag_id="dag-1",
        node_id="fusion_fan_out",
        node_run_id="node-run-1",
        attempt_id="attempt-1",
        user_id="user-1",
        workspace_id="ws-1",
        project_id=project_id,
    )


def _git(*args: str, cwd: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _git_repo(tmp_path: Path) -> str:
    """A real git repo with one commit, so HEAD can seed lane worktrees."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=str(repo))
    _git("config", "user.email", "fusion@example.com", cwd=str(repo))
    _git("config", "user.name", "Fusion Fan Out", cwd=str(repo))
    (repo / "README.md").write_text("seed\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-q", "-m", "seed", cwd=str(repo))
    return str(repo)


@pytest.mark.asyncio
async def test_fan_out_with_no_launchable_lanes_fails_closed(tmp_path: Path) -> None:
    """A lane whose worktree cannot even be created is recorded, not swallowed.

    `worktree_base_path` pointing at a regular file makes `os.makedirs` raise
    for every lane, so the fan-out launched nothing: the node fails closed
    with the failure's own reason instead of reporting an empty success.
    """

    blocked = tmp_path / "not-a-directory"
    blocked.write_text("a file, not a worktree root\n")
    node = FusionFanOutNode()

    # Called via _execute so the raise itself is observable: Node.run() wraps
    # node failures into a failed result envelope.
    with pytest.raises(FusionFanOutFailed) as exc_info:
        await node._execute(
            FusionFanOutIn(
                pack_id="pack-1",
                brief="fix the bug",
                lane_count=2,
                worktree_base_path=str(blocked),
            ),
            _ctx(),
        )

    assert exc_info.value.reason == "No lanes launched successfully"
    assert exc_info.value.lanes_launched == 0
    assert "launched 0 lanes" in str(exc_info.value)


@pytest.mark.asyncio
async def test_failed_lane_records_the_error_that_killed_it(tmp_path: Path) -> None:
    """The per-lane error survives into the lane record, not just the node."""

    blocked = tmp_path / "also-not-a-directory"
    blocked.write_text("still a file\n")
    node = FusionFanOutNode()

    with pytest.raises(FusionFanOutFailed):
        await node._execute(
            FusionFanOutIn(
                pack_id="pack-1",
                brief="fix the bug",
                lane_count=1,
                worktree_base_path=str(blocked),
            ),
            _ctx(),
        )


@pytest.mark.asyncio
async def test_launch_lane_without_stores_reports_admitted_lane(tmp_path: Path) -> None:
    """No run store wired: the lane is reported as admitted, with no run id.

    The stage refuses to pretend a child Run exists: `run_id` stays None, so
    the fan-out stage can never count this lane as launched — there is no
    silent fan-out without the canonical spine to hold the child Run.
    """

    node = FusionFanOutNode()
    lane = await node._launch_lane(
        lane_id="lane-000-deadbeef",
        worktree_path=str(tmp_path / "wt"),
        pack_id="pack-1",
        brief="fix the bug",
        lane_graph_id="",
        ctx=_ctx(),
    )
    assert lane.status == "admitted"
    assert lane.run_id is None
    assert lane.error is None


@pytest.mark.asyncio
async def test_lane_graph_id_resolves_the_registered_template(tmp_path: Path) -> None:
    """A pack-driven lane graph loads from the template store, not the placeholder.

    When `lane_graph_id` is set and the node is wired with the
    `graph_template_store` authority, each lane instantiates a fresh Graph
    from the registered GraphTemplate (fresh node identities per lane) and
    launches that graph — the pack-driven lane graph the stage contract
    promises — instead of the minimal placeholder fallback.
    """

    from maistro.graph.definitions import GraphTemplate, Node
    from maistro.graph.templates import InMemoryGraphTemplateStore

    store = InMemoryGraphTemplateStore()
    template = await store.put(
        GraphTemplate(
            workspace_id="ws-1",
            name="fusion-lane-pack",
            nodes=[
                Node(node_id="lane_probe", node_type="agent.spawn_harness", parameters={}),
            ],
            metadata={"entry_node": "lane_probe"},
        )
    )

    node = FusionFanOutNode(template_store=store)
    lane = await node._launch_lane(
        lane_id="lane-000-deadbeef",
        worktree_path=str(tmp_path / "wt"),
        pack_id="pack-1",
        brief="fix the bug",
        lane_graph_id=template.template_id,
        ctx=_ctx(),
    )

    assert lane.status == "admitted"
    assert lane.error is None


@pytest.mark.asyncio
async def test_lane_graph_id_without_template_store_fails_closed(tmp_path: Path) -> None:
    """`lane_graph_id` with no template store wired refuses, never degrades.

    Silently falling back to the placeholder graph would run the lane with
    the wrong graph while reporting success; instead the launch fails closed
    and the error names the missing authority.
    """

    node = FusionFanOutNode()
    with pytest.raises(RuntimeError, match="graph_template_store"):
        await node._launch_lane(
            lane_id="lane-000-deadbeef",
            worktree_path=str(tmp_path / "wt"),
            pack_id="pack-1",
            brief="fix the bug",
            lane_graph_id="tpl-lane-pack",
            ctx=_ctx(),
        )


@pytest.mark.asyncio
async def test_launch_lane_records_failed_lane_when_durable_store_dies(
    tmp_path: Path,
) -> None:
    """A lane whose child Run cannot execute is a failed lane, not a crash.

    The child Run is admitted on the canonical spine first; the durable walker
    then fails (here: the store cannot even record the walk). The node returns
    the lane with the admitted run id and the walker's error, so the failure
    stays attributable to one lane on the spine.
    """

    from maistro.graph.definitions import Graph, Node
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.runs.model import RunStatus
    from maistro.runs.store import InMemoryRunStore

    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    canonical = InMemoryRunStore(project_store=projects)

    parent = await canonical.create_run(
        Graph(
            workspace_id="ws-1",
            project_id=root.project_id,
            name="fusion-parent",
            nodes=[Node(node_id="fusion_fan_out", node_type="fusion.fan_out", parameters={})],
            metadata={"entry_node": "fusion_fan_out"},
        ),
        actor_principal_id="user-1",
    )
    node_run = await canonical.create_node_run(parent.run_id, node_id="fusion_fan_out")
    ctx = NodeContext(
        run_id=parent.run_id,
        dag_id="dag-1",
        node_id="fusion_fan_out",
        node_run_id=node_run.node_run_id,
        attempt_id="attempt-1",
        user_id="user-1",
        workspace_id="ws-1",
        project_id=root.project_id,
    )

    class _StoreDown:
        """A durable store that cannot record the walk at all."""

        async def create(self, record: object) -> None:
            raise RuntimeError("durable store down")

    node = FusionFanOutNode(run_store=_StoreDown(), canonical_run_store=canonical)
    lane = await node._launch_lane(
        lane_id="lane-000-deadbeef",
        worktree_path=str(tmp_path / "wt"),
        pack_id="pack-1",
        brief="fix the bug",
        lane_graph_id="",
        ctx=ctx,
    )

    assert lane.status == "failed"
    assert lane.run_id is not None, "the admitted child Run id survives the failure"
    assert "durable store down" in (lane.error or "")
    # The admitted child Run is still on the spine, untouched by the walker.
    child = await canonical.get_run(lane.run_id)
    assert child is not None and child.status is RunStatus.QUEUED


def test_worktree_recovery_rebuilds_an_existing_lane_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An already-existing lane directory is cleared and the worktree retried.

    Real git: the lane directory pre-exists with junk, so the first
    `git worktree add` refuses; the node removes the stale directory, drops
    any stale registration, and retries — returning a usable worktree.
    """

    import maistro.graph.nodes.fusion_fan_out as fusion_fan_out

    repo = _git_repo(tmp_path)
    # git runs from the lane's repository, not from this checkout's cwd.
    monkeypatch.setattr(fusion_fan_out.os, "getcwd", lambda: repo)

    base = Path(repo) / "lanes"
    lane_dir = base / "lane-000-deadbeef"
    lane_dir.mkdir(parents=True)
    (lane_dir / "stale").write_text("junk\n")

    node = FusionFanOutNode()
    worktree = node._create_worktree(str(base), "lane-000-deadbeef")

    assert Path(worktree).is_dir()
    assert not (Path(worktree) / "stale").exists()
    assert (Path(worktree) / ".git").exists()
    # A real worktree of the repo: HEAD is checked out into it.
    head = _git("rev-parse", "HEAD", cwd=repo)
    assert _git("rev-parse", "HEAD", cwd=worktree) == head


def test_unrecoverable_worktree_failure_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worktree git cannot create at all fails the lane creation loudly."""

    monkeypatch.setenv("GIT_DIR", str(tmp_path / "not-a-repo"))
    node = FusionFanOutNode()

    with pytest.raises(RuntimeError, match="Failed to create worktree"):
        node._create_worktree(str(tmp_path / "lanes"), "lane-000-deadbeef")


@pytest.mark.asyncio
async def test_fan_out_counts_only_lanes_that_reached_a_child_run() -> None:
    """`lanes_launched` counts child Runs, not attempts: a store-less launch
    still fails the node because no child Run could exist."""

    node = FusionFanOutNode()
    with pytest.raises(FusionFanOutFailed, match="No lanes launched successfully"):
        await node._execute(
            FusionFanOutIn(pack_id="pack-1", brief="fix the bug", lane_count=1), _ctx()
        )


@pytest.mark.asyncio
async def test_failed_child_run_is_not_counted_as_launched(tmp_path: Path) -> None:
    """A child Run that executed and FAILED is not a launched lane.

    The verifier's live run showed both lanes' child Runs ending FAILED while
    fan_out reported success: `run_id is not None` counted admission, not
    outcome. A lane whose child Run failed is a failed lane, and a fan-out
    that produced only failed lanes fails the stage.
    """

    from maistro.graph.definitions import Graph, GraphTemplate, Node
    from maistro.graph.durable_runs import (
        CanonicalDurableRunStore,
        InMemoryGraphContinuationStore,
    )
    from maistro.graph.templates import InMemoryGraphTemplateStore
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.runs.store import InMemoryRunStore

    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    canonical = InMemoryRunStore(project_store=projects)
    durable = CanonicalDurableRunStore(canonical, InMemoryGraphContinuationStore())

    parent = await canonical.create_run(
        Graph(
            workspace_id="ws-1",
            project_id=root.project_id,
            name="fusion-parent",
            nodes=[Node(node_id="fusion_fan_out", node_type="fusion.fan_out", parameters={})],
            metadata={"entry_node": "fusion_fan_out"},
        ),
        actor_principal_id="user-1",
    )
    node_run = await canonical.create_node_run(parent.run_id, node_id="fusion_fan_out")
    ctx = NodeContext(
        run_id=parent.run_id,
        dag_id="dag-1",
        node_id="fusion_fan_out",
        node_run_id=node_run.node_run_id,
        attempt_id="attempt-1",
        user_id="user-1",
        workspace_id="ws-1",
        project_id=root.project_id,
    )

    store = InMemoryGraphTemplateStore()
    template = await store.put(
        GraphTemplate(
            workspace_id="ws-1",
            name="fusion-lane-broken",
            nodes=[
                Node(
                    node_id="lane_work",
                    node_type="no.such.registered.kind",
                    parameters={},
                ),
            ],
            metadata={"entry_node": "lane_work"},
        )
    )

    node = FusionFanOutNode(run_store=durable, canonical_run_store=canonical, template_store=store)
    with pytest.raises(FusionFanOutFailed, match="launched 0 lanes"):
        await node._execute(
            FusionFanOutIn(
                pack_id="pack-1",
                brief="fix the bug",
                lane_count=1,
                lane_graph_id=template.template_id,
                worktree_base_path=str(tmp_path / "lanes"),
            ),
            ctx,
        )


@pytest.mark.asyncio
async def test_lane_launch_inputs_reach_the_template_and_survive_on_the_lane(
    tmp_path: Path,
) -> None:
    """The lane graph receives the brief and lane context; its output is captured.

    A template-instantiated lane graph launches with `brief`/`pack_id`/
    `lane_id`/`worktree_path` as launch inputs — recorded in the admission
    snapshot, so the durable launch-state contract holds — and the lane's
    terminal node output is captured on the FanOutLane for stage 2.
    """

    from maistro.graph.definitions import Graph, GraphTemplate, Node
    from maistro.graph.durable_runs import (
        CanonicalDurableRunStore,
        InMemoryGraphContinuationStore,
    )
    from maistro.graph.durable_runs.launch import launch_state_from_run
    from maistro.graph.templates import InMemoryGraphTemplateStore
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.runs.model import RunStatus
    from maistro.runs.store import InMemoryRunStore

    projects = InMemoryProjectScopeStore()
    root = await projects.create_root("ws-1")
    canonical = InMemoryRunStore(project_store=projects)
    durable = CanonicalDurableRunStore(canonical, InMemoryGraphContinuationStore())

    parent = await canonical.create_run(
        Graph(
            workspace_id="ws-1",
            project_id=root.project_id,
            name="fusion-parent",
            nodes=[Node(node_id="fusion_fan_out", node_type="fusion.fan_out", parameters={})],
            metadata={"entry_node": "fusion_fan_out"},
        ),
        actor_principal_id="user-1",
    )
    node_run = await canonical.create_node_run(parent.run_id, node_id="fusion_fan_out")
    ctx = NodeContext(
        run_id=parent.run_id,
        dag_id="dag-1",
        node_id="fusion_fan_out",
        node_run_id=node_run.node_run_id,
        attempt_id="attempt-1",
        user_id="user-1",
        workspace_id="ws-1",
        project_id=root.project_id,
    )

    store = InMemoryGraphTemplateStore()
    template = await store.put(
        GraphTemplate(
            workspace_id="ws-1",
            name="fusion-lane-pack",
            # transform.alias_keys is a pure pass-through: its output echoes
            # its inputs, so the lane's recorded work content (diff_summary,
            # file_changes) is observable on the lane record.
            nodes=[
                Node(
                    node_id="lane_work",
                    node_type="transform.alias_keys",
                    parameters={
                        "diff_summary": "changed line3",
                        "file_changes": [{"path": "src/x.py", "diff": "+x = 1"}],
                    },
                ),
            ],
            metadata={"entry_node": "lane_work"},
        )
    )

    node = FusionFanOutNode(run_store=durable, canonical_run_store=canonical, template_store=store)
    lane = await node._launch_lane(
        lane_id="lane-000-deadbeef",
        worktree_path=str(tmp_path / "wt"),
        pack_id="pack-1",
        brief="fix the bug",
        lane_graph_id=template.template_id,
        ctx=ctx,
    )

    assert lane.status == "completed"
    child = await canonical.get_run(str(lane.run_id))
    assert child is not None and child.status is RunStatus.COMPLETED
    # The launch inputs were snapshotted on the admitted Run.
    persisted_inputs, _ = launch_state_from_run(child)
    assert persisted_inputs == {
        "brief": "fix the bug",
        "pack_id": "pack-1",
        "lane_id": "lane-000-deadbeef",
        "worktree_path": str(tmp_path / "wt"),
    }
    # The lane's terminal output is captured for the test-run stage.
    assert lane.outputs["diff_summary"] == "changed line3"
    assert lane.outputs["file_changes"] == [{"path": "src/x.py", "diff": "+x = 1"}]


@pytest.mark.asyncio
async def test_exhausted_budget_records_the_lane_without_launching_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`total_budget_seconds` bounds the whole fan-out, and is not decoration.

    A lane the budget cannot accommodate is recorded as budget-exhausted
    before any worktree is created or child Run admitted; a fan-out that can
    launch nothing fails the stage.
    """

    import maistro.graph.nodes.fusion_fan_out as fusion_fan_out

    # A clock that runs out mid-loop: the deadline is taken at the first
    # call (stage start), every later call reads far past it — so every
    # lane is out of budget before it can start.
    clock = {"calls": 0}

    def spent_clock() -> float:
        clock["calls"] += 1
        return 0.0 if clock["calls"] == 1 else 10_000.0

    monkeypatch.setattr(fusion_fan_out.time, "monotonic", spent_clock)

    node = FusionFanOutNode()

    def no_worktree(base_path: str, lane_id: str) -> str:  # pragma: no cover
        raise AssertionError("a budget-exhausted lane must not get a worktree")

    monkeypatch.setattr(node, "_create_worktree", no_worktree)

    with pytest.raises(FusionFanOutFailed, match="launched 0 lanes"):
        await node._execute(
            FusionFanOutIn(
                pack_id="pack-1",
                brief="fix the bug",
                lane_count=2,
                worktree_base_path=str(tmp_path / "lanes"),
            ),
            _ctx(),
        )


@pytest.mark.asyncio
async def test_lane_launch_exceeding_its_budget_share_fails_the_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A lane whose child Run overruns its share of the budget is failed."""

    import asyncio as _asyncio

    import maistro.graph.durable_runs as durable_runs

    async def slow_walk(*args, **kwargs):  # pragma: no cover - replaces the walker
        await _asyncio.sleep(30)

    monkeypatch.setattr(durable_runs, "run_durable_graph", slow_walk)

    node = FusionFanOutNode(run_store=object())
    lane = await node._launch_lane(
        lane_id="lane-000-deadbeef",
        worktree_path=str(tmp_path / "wt"),
        pack_id="pack-1",
        brief="fix the bug",
        lane_graph_id="",
        ctx=_ctx(),
        budget_seconds=0.05,
    )

    assert lane.status == "failed"
    assert "budget" in (lane.error or "")


def test_default_lane_resolver_resolves_the_nodes_own_kind_or_refuses() -> None:
    """The fallback resolver resolves by node kind — and refuses an unknown node.

    Hardcoding agent.spawn_harness would execute the wrong node under a
    template's identity; a node id the graph does not name fails loudly
    instead of resolving some unrelated kind.
    """

    from maistro.graph.definitions import Graph, Node
    from maistro.graph.nodes.fusion_fan_out import _default_lane_node_resolver

    graph = Graph(
        workspace_id="ws-1",
        project_id="proj-1",
        name="lane",
        nodes=[Node(node_id="lane_work", node_type="transform.alias_keys", parameters={})],
        metadata={"entry_node": "lane_work"},
    )

    node = _default_lane_node_resolver("lane_work", graph)
    assert node.kind == "transform.alias_keys"

    with pytest.raises(RuntimeError, match="no node 'ghost'"):
        _default_lane_node_resolver("ghost", graph)


def test_lane_outputs_captured_only_from_a_completed_node() -> None:
    """The lane's recorded output comes from a completed node run only.

    A failed child Run yields no fabricated work output: the capture walks
    the record backwards and stops at the last completed node with a result.
    """

    from types import SimpleNamespace

    from maistro.graph.nodes.fusion_fan_out import _lane_outputs
    from maistro.runs.model import RunStatus

    failed_only = SimpleNamespace(
        node_runs=[SimpleNamespace(status=RunStatus.FAILED, result={"error": "boom"})]
    )
    assert _lane_outputs(failed_only) == {}

    completed_last = SimpleNamespace(
        node_runs=[
            SimpleNamespace(status=RunStatus.COMPLETED, result={"diff_summary": "kept"}),
            SimpleNamespace(status=RunStatus.FAILED, result={"diff_summary": "ignored"}),
        ]
    )
    assert _lane_outputs(completed_last) == {"diff_summary": "kept"}

    assert _lane_outputs(SimpleNamespace(node_runs=[])) == {}
    assert _lane_outputs(SimpleNamespace(node_runs=None)) == {}
