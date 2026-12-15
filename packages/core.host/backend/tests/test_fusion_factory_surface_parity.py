"""Worksurface/API parity for the fusion DAG (#2827 AC 6).

The fusion seed is registered once, from the substrate seed registry
(``list_seeds_for("factory_fusion")``), into the shared worksurface
``DagRegistry``. Both doors then execute the *same registered descriptor*
through the *same canonical durable walker*:

- the worksurface door — ``services.dag_agents.run_registered_dag``, the seam
  the scheduler and the discovery boundary call — and
- the API door — ``POST /v1/schedules/{id}/run`` (manual fire over HTTP),
  which fires the same registered template through the same seam.

Identical outcomes means: one template identity (same registered descriptor,
same ``source_template`` id and content hash on both instantiated Graphs), the
same executed stage chain, and the same terminal disposition — here, paused at
the decide stage awaiting the human decision, with merge-back not executed (no
write reaches the Project's branch before that decision, AC 5).

Lane ids carry random suffixes and lane runs are independent copies by
contract, so parity is structural (stages, template identity, disposition),
not byte-identical lane payloads.
"""

from __future__ import annotations

import asyncio
import pathlib
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

_FUSION_DAG_ID = "fusion"
_SID = "s-fusion-parity"


async def _build_container() -> Any:
    """A real wired Container: in-memory spine, per-test scope."""
    from maistro.container import create_container
    from maistro.types.config import AgentConfig

    return await create_container(AgentConfig(router_api_key="test-key"))


async def _bind_scope(container: Any) -> tuple[str, str]:
    """A canonical Workspace the fusion runs are admitted into."""
    from services import workspace_authority

    workspace = await workspace_authority.create_workspace(
        creator_user_id="user-1",
        name="Fusion parity",
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    root = await container.project_scope_store.root_for_workspace(workspace.id)
    return workspace.id, root.project_id


def _schedule_row(scope: tuple[str, str]) -> Any:
    from models.schemas import Schedule

    now = datetime.now(UTC)
    return Schedule(
        id=_SID,
        user_id="user-1",
        workspace_id=scope[0],
        project_id=scope[1],
        name="fusion parity fire",
        description="",
        cron_expression="0 * * * *",
        mission_template_id=_FUSION_DAG_ID,
        enabled=True,
        timezone="UTC",
        max_runs=None,
        last_run=None,
        last_run_id=None,
        next_run=None,
        created_at=now,
        updated_at=now,
    )


@pytest.fixture()
def _fusion_container(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch):
    """Swap the session engine's stub port for one carrying a real Container.

    The process cwd is moved into a small throwaway git repo: the fusion
    fan-out creates lane worktrees from the current repository, and the
    monorepo checkout is far too large to clone into worktrees inside a test.
    """
    import subprocess

    import services.engine as engine_mod
    from services.dag_agents import get_registry

    repo = tmp_path / "lane-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "parity@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "Fusion Parity"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    (repo / "README.md").write_text("lane repo\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", "seed"], cwd=repo, check=True, capture_output=True)

    container = asyncio.run(_build_container())
    service = engine_mod.get_engine()
    previous = service._agent_port
    service._agent_port = SimpleNamespace(container=container)
    registry = get_registry()
    assert registry.get(_FUSION_DAG_ID) is not None, (
        "the fusion seed must be registered by the worksurface registry "
        "(from list_seeds_for('factory_fusion')) before either door runs"
    )
    monkeypatch.chdir(repo)
    try:
        container.bound_scope = asyncio.run(_bind_scope(container))
        yield container
    finally:
        service._agent_port = previous
        _remove_lane_worktrees()


def _remove_lane_worktrees() -> None:
    """Detach the lane worktrees the fusion fan-out created, then prune.

    The fan-out creates real git worktrees under the fusion scratch root;
    leaving them registered would leak admin entries into the repo's .git.
    """
    import shutil
    import subprocess

    from maistro.graph.nodes.fusion_paths import FUSION_WORKTREE_ROOT

    if not FUSION_WORKTREE_ROOT.is_dir():
        return
    for child in FUSION_WORKTREE_ROOT.iterdir():
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(child)],
            capture_output=True,
            cwd=pathlib.Path(__file__).resolve().parents[3],
        )
        shutil.rmtree(child, ignore_errors=True)
    subprocess.run(
        ["git", "worktree", "prune"],
        capture_output=True,
        cwd=pathlib.Path(__file__).resolve().parents[3],
    )


_STAGE_KINDS = [
    "fusion.fan_out",
    "fusion.test_run",
    "fusion.judge",
    "fusion.propose",
    "fusion.decide",
]


def _stage_chain(graph: Any, node_runs: list[Any]) -> list[str]:
    """The executed stage kinds, in NodeRun order.

    ``GraphTemplate.instantiate`` assigns fresh node identities per Run, so
    stage identity is the materialized node's registered kind (`node_type`),
    not the NodeRun's node id.
    """
    kind_of = {node.node_id: node.node_type for node in graph.nodes}
    seen: list[str] = []
    for node_run in sorted(node_runs, key=lambda nr: nr.ordinal):
        kind = kind_of.get(node_run.node_id)
        if kind is not None and kind not in seen:
            seen.append(kind)
    return seen


def _assert_fusion_outcome(record: Any, graph: Any) -> None:
    """The outcome shape both doors must produce identically."""
    from maistro.runs.model import RunStatus

    template = graph.source_template
    assert template is not None and template.template_id == _FUSION_DAG_ID

    # Paused at the human decision: fan_out, test_run, judge and propose ran;
    # decide is waiting; merge-back never started (nothing applied undecided).
    assert record.run.status is RunStatus.PAUSED
    chain = _stage_chain(graph, record.node_runs)
    assert chain == _STAGE_KINDS
    merge_back_ids = {node.node_id for node in graph.nodes if node.node_type == "fusion.merge_back"}
    assert not any(node_run.node_id in merge_back_ids for node_run in record.node_runs)


def test_worksurface_and_api_run_fusion_with_identical_outcomes(_fusion_container) -> None:
    """AC 6: the worksurface door and the API door, one registered fusion DAG."""
    from services.dag_agents import run_registered_dag

    container = _fusion_container
    workspace, project = container.bound_scope

    # --- the worksurface door: the registry seam, called directly ---
    ws_graph, ws_record = asyncio.run(
        run_registered_dag(
            _FUSION_DAG_ID,
            workspace_id=workspace,
            project_id=project,
            user_id="user-1",
        )
    )

    # --- the API door: manual fire of the same registered template ---
    import stores

    stores.schedules._data[_SID] = _schedule_row(container.bound_scope)  # type: ignore[attr-defined]
    try:
        from services.dag_agents import get_registry

        registry = get_registry()
        template_identity = registry.get(_FUSION_DAG_ID)
        assert template_identity is not None

        import asyncio as _asyncio

        from services.scheduler import ScheduleNotFireable, fire_now

        try:
            _asyncio.run(fire_now(_SID, requester_id="admin"))
        except ScheduleNotFireable as exc:  # pragma: no cover - wiring regression
            pytest.fail(f"the API door could not fire the registered fusion DAG: {exc}")

        api_run_id = stores.schedules._data[_SID].last_run_id  # type: ignore[attr-defined]
        assert api_run_id, "the API door must name the canonical Run it produced"

        # The admitted schedule Run is consumed by the operator cadence
        # (ADR-019): the single-node consumer tick leaves multi-node Runs to
        # the durable Graph traversal, whose recovery owner is
        # `recover_stranded_registered_dag_runs`. Tick it here the way the
        # `dag_recovery` cadence ticks it in production.
        from services.registered_dag_recovery import recover_stranded_registered_dag_runs

        recovered = _asyncio.run(recover_stranded_registered_dag_runs())
        assert recovered == 1, (
            "the durable Graph traversal must own and execute the schedule-admitted fusion Run"
        )

        async def read_api_run() -> Any:
            run = await container.run_store.get_run(api_run_id)
            assert run is not None
            return run

        api_run = asyncio.run(read_api_run())
    finally:
        stores.schedules._data.pop(_SID, None)  # type: ignore[attr-defined]

    # --- identical outcomes ---
    # One template identity: both doors resolved the same registered
    # descriptor; the API run's persisted graph snapshot materializes to the
    # same template identity (id, version, content hash).
    api_graph = api_run.graph.materialize()
    api_template = api_graph.source_template
    assert api_template is not None and api_template.template_id == _FUSION_DAG_ID
    ws_template = ws_graph.source_template
    assert ws_template is not None
    assert api_template.template_id == ws_template.template_id == _FUSION_DAG_ID
    assert api_template.template_version == ws_template.template_version
    assert api_template.template_hash == ws_template.template_hash

    # Same canonical spine: both runs are admitted canonical Runs with
    # NodeRuns recorded on it, each stamped with its own door's admission
    # provenance (the worksurface seam vs a schedule manual fire — provenance
    # is what differs between doors, the executed walker is not).
    assert ws_record.run.provenance.get("executor") == "durable_graph"
    assert api_run.provenance.get("admission_source") == "schedule"

    async def api_node_runs() -> list[Any]:
        return await container.run_store.list_node_runs(api_run_id)

    api_node_run_rows = asyncio.run(api_node_runs())
    assert len(api_node_run_rows) > 0 and len(ws_record.node_runs) > 0
    assert api_run.workspace_id == workspace and api_run.project_id == project
    assert ws_record.run.workspace_id == workspace

    _assert_fusion_outcome(ws_record, ws_graph)
    # Identical stage chain across the two doors: same registered descriptor,
    # same executed stages, in the same order.
    assert _stage_chain(api_graph, api_node_run_rows) == _stage_chain(ws_graph, ws_record.node_runs)
    _assert_api_fusion_outcome(api_run, api_graph, api_node_run_rows)


def _assert_api_fusion_outcome(api_run: Any, graph: Any, node_runs: list[Any]) -> None:
    """The API run shows the same stage chain and the same pause point."""
    from maistro.runs.model import RunStatus

    assert api_run.status is RunStatus.PAUSED
    kind_of = {node.node_id: node.node_type for node in graph.nodes}
    kinds = {kind_of.get(node_run.node_id) for node_run in node_runs}
    assert set(_STAGE_KINDS) <= kinds
    assert "fusion.merge_back" not in kinds
