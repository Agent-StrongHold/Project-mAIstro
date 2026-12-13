"""Fusion DAG crash recovery and replay from recorded artifacts (#2827 AC 1/AC 7).

AC 7: killing the process mid-fusion recovers without applying anything
undecided. The durable record is the only thing that survives a process loss,
so the crash is modeled the way recovery itself models it: the walk returned at
the human-decision pause, the record persisted, and the process is gone.

AC 1: the graph replays deterministically from recorded artifacts. The
post-decision behavior — which hunks merge-back applies, in which order, onto
which branch content — is a pure function of what was recorded on the Run: the
decided answer joined to the proposal it decided on. Nothing re-derives,
re-ranks, or re-asks on the way back up.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.hitl import HitlAuthorization
from maistro.graph.nodes import get_node
from maistro.graph.nodes.fusion_fan_out import FusionFanOutNode
from maistro.graph.nodes.fusion_merge_back import FusionMergeBackNode
from maistro.graph.seeds import fusion_seed
from maistro.graph.template_adapter import snapshot_to_template
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import InMemoryRunStore
from maistro.runs.model import RunStatus

_WS = "ws-fusion-crash"


async def _allow_membership(_principal: str, _workspace_id: str) -> bool:
    return True


_AUTHORIZATION = HitlAuthorization(
    effective_principal="test-fusion-operator",
    workspace_ids=frozenset({_WS}),
    membership_check=_allow_membership,
)


def _git(*args: str, cwd: str) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)
    return result.stdout.strip()


def _repo(tmp_path: Path) -> str:
    """A real git repo on `main` with one tracked file, configured for commits."""
    repo = tmp_path / "project"
    repo.mkdir()
    _git("init", "-q", "-b", "main", cwd=str(repo))
    _git("config", "user.email", "fusion@example.com", cwd=str(repo))
    _git("config", "user.name", "Fusion Crash", cwd=str(repo))
    (repo / "src").mkdir()
    (repo / "src" / "x.py").write_text("line1\nline2\nline3\n")
    _git("add", "-A", cwd=str(repo))
    _git("commit", "-q", "-m", "seed", cwd=str(repo))
    return str(repo)


def _fusion_graph(project_id: str) -> Any:
    """The fusion DAG, instantiated from the recorded seed template."""
    template = snapshot_to_template(
        fusion_seed(), workspace_id=_WS, template_id="fusion", version=1
    )
    return template.instantiate(project_id=project_id)


async def _spine() -> tuple[CanonicalDurableRunStore, InMemoryRunStore, str]:
    """The canonical spine: Run store + continuation store, and its project."""
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(_WS)
    run_store = InMemoryRunStore(project_store=projects)
    durable = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    return durable, run_store, root.project_id


def _resolver(durable: CanonicalDurableRunStore, run_store: InMemoryRunStore) -> Any:
    """The node resolver: fusion composite stages wired to the canonical spine."""

    def resolve(node_id: str, graph: Any) -> Any:
        spec = next(node for node in graph.nodes if node.node_id == node_id)
        if spec.node_type == "fusion.fan_out":
            return FusionFanOutNode(run_store=durable, canonical_run_store=run_store)
        if spec.node_type == "fusion.merge_back":
            return FusionMergeBackNode(run_store=durable, canonical_run_store=run_store)
        return get_node(spec.node_type)()

    return resolve


def _recorded_answer(
    *,
    hunks: list[dict[str, Any]],
    file_path: str = "src/x.py",
) -> dict[str, Any]:
    """The per-file decision an Attention surface serializes for one proposal.

    The answer names the hunk and echoes the payload the human decided on —
    the proposal the decide pause displayed (`proposed_files` in the pause
    metadata) is where content and candidate provenance come from.
    """
    return {
        "file_decisions": [{"file_path": file_path, "hunks": hunks}],
    }


@pytest.mark.asyncio
async def test_killing_fusion_mid_run_recovers_without_applying_anything_undecided(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A process loss at the decision pause recovers; the branch is untouched.

    The crash leaves a PAUSED Run whose recorded artifacts name no decision.
    Recovery resumes exactly the paused stage with the recorded answer, and
    merge-back applies only what that answer accepted — here, nothing: every
    hunk was deferred, so the Project's branch never moves.
    """
    repo = _repo(tmp_path)
    monkeypatch.chdir(repo)
    tip_before = _git("rev-parse", "main", cwd=repo)

    durable, run_store, project_id = await _spine()
    graph = _fusion_graph(project_id)
    run = await run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id="user-1"
    )

    # --- mid-fusion process loss: the walk stops at the decision pause ---
    crashed = await run_durable_graph(
        graph,
        store=durable,
        node_resolver=_resolver(durable, run_store),
        run_id=run.run_id,
        run_store=run_store,
        actor_principal_id="user-1",
    )
    assert crashed.run.status is RunStatus.PAUSED
    decide_spec = next(node for node in graph.nodes if node.node_type == "fusion.decide")
    merge_spec = next(node for node in graph.nodes if node.node_type == "fusion.merge_back")
    decide_runs = [nr for nr in crashed.node_runs if nr.node_id == decide_spec.node_id]
    assert decide_runs and decide_runs[-1].status is RunStatus.PAUSED
    assert not [nr for nr in crashed.node_runs if nr.node_id == merge_spec.node_id], (
        "merge-back must never be reached while the decision is undecided"
    )
    assert _git("rev-parse", "main", cwd=repo) == tip_before

    # --- recovery: the recorded answer (all deferred) drives the resume ---
    await durable.submit_hitl_answer(
        crashed.run_id,
        decide_spec.node_id,
        _recorded_answer(
            hunks=[{"hunk_index": 0, "decision": "defer", "reason": "not reviewed yet"}]
        ),
        authorization=_AUTHORIZATION,
    )
    recovered = await resume_durable_graph(
        crashed.run_id,
        store=durable,
        node_resolver=_resolver(durable, run_store),
        run_store=run_store,
    )

    assert recovered.run.status is RunStatus.COMPLETED
    # Upstream stages were not re-executed: their recorded NodeRuns stand.
    fan_out_spec = next(node for node in graph.nodes if node.node_type == "fusion.fan_out")
    for spec in (fan_out_spec, decide_spec, merge_spec):
        runs = [nr for nr in recovered.node_runs if nr.node_id == spec.node_id]
        assert runs, f"{spec.node_type} has no recorded NodeRun"
    # Nothing undecided was applied: the branch did not move.
    assert _git("rev-parse", "main", cwd=repo) == tip_before
    assert _git("show", "main:src/x.py", cwd=repo) == "line1\nline2\nline3"


@pytest.mark.asyncio
async def test_recovery_applies_exactly_the_recorded_accepted_hunk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Replay from the recorded artifacts: decisions decide, merge-back applies.

    The recorded answer accepts one content-bearing hunk and rejects another.
    The recovered merge-back applies exactly the accepted one — the recorded
    new content lands on the branch, the rejected change does not — and the
    merge-back is a canonical child Run of the fusion Run.
    """
    repo = _repo(tmp_path)
    monkeypatch.chdir(repo)
    tip_before = _git("rev-parse", "main", cwd=repo)

    durable, run_store, project_id = await _spine()
    graph = _fusion_graph(project_id)
    run = await run_store.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id="user-1"
    )
    crashed = await run_durable_graph(
        graph,
        store=durable,
        node_resolver=_resolver(durable, run_store),
        run_id=run.run_id,
        run_store=run_store,
        actor_principal_id="user-1",
    )
    assert crashed.run.status is RunStatus.PAUSED
    decide_spec = next(node for node in graph.nodes if node.node_type == "fusion.decide")

    accepted_hunk = {
        "hunk_index": 0,
        "decision": "accept",
        "reason": "tests pass on the lane",
        "candidate_lane_id": "lane-001-4f19c2ab",
        "old_content": "line3\n",
        "new_content": "line3-changed\n",
    }
    rejected_hunk = {
        "hunk_index": 1,
        "decision": "reject",
        "reason": "wrong direction",
        "old_content": "",
        "new_content": "line9-added\n",
    }
    await durable.submit_hitl_answer(
        crashed.run_id,
        decide_spec.node_id,
        _recorded_answer(hunks=[accepted_hunk, rejected_hunk]),
        authorization=_AUTHORIZATION,
    )
    recovered = await resume_durable_graph(
        crashed.run_id,
        store=durable,
        node_resolver=_resolver(durable, run_store),
        run_store=run_store,
    )

    assert recovered.run.status is RunStatus.COMPLETED
    # The replayed post-decision behavior is the recorded artifact, exactly:
    # accepted hunks in canonical hunk order, content joined from the record.
    decide_run = next(nr for nr in recovered.node_runs if nr.node_id == decide_spec.node_id)
    accepted = decide_run.result["accepted_hunks"]
    assert [hunk["hunk_index"] for hunk in accepted] == [0]
    assert accepted[0]["old_content"] == "line3\n"
    assert accepted[0]["new_content"] == "line3-changed\n"
    assert accepted[0]["candidate_lane_id"] == "lane-001-4f19c2ab"

    # The branch moved to the merge commit and carries the accepted change —
    # and only the accepted change.
    tip_after = _git("rev-parse", "main", cwd=repo)
    assert tip_after != tip_before
    content = _git("show", "main:src/x.py", cwd=repo)
    assert "line3-changed" in content
    assert "line9-added" not in content

    # Merge-back is itself a canonical Run: a completed child of the fusion Run.
    merge_spec = next(node for node in graph.nodes if node.node_type == "fusion.merge_back")
    merge_run = next(nr for nr in recovered.node_runs if nr.node_id == merge_spec.node_id)
    assert merge_run.status is RunStatus.COMPLETED
    assert merge_run.result["merged_files"] == 1
    child_run = await run_store.get_run(str(merge_run.result["child_run_id"]))
    assert child_run is not None and child_run.status is RunStatus.COMPLETED
    assert child_run.parent_run_id == recovered.run.run_id

    # The throwaway merge worktree is gone.
    assert "fusion-merge" not in _git("worktree", "list", cwd=repo)
