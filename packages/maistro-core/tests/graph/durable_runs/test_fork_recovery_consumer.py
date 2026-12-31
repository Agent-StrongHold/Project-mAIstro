"""Container.recover_queued_fork_runs owns canonical forks and leaves Hive forks (#3338)."""

from __future__ import annotations

from typing import Any

import pytest

from maistro.container import Container
from maistro.graph import Graph, Node
from maistro.runs.model import GraphSnapshot, Run, RunStatus
from maistro.runs.sources import DURABLE_GRAPH_FORK_SOURCE


def _container(**overrides: Any) -> Container:
    values = {
        "config": None,
        "router": None,
        "classifier": None,
        "quota_tracker": None,
        "learning_store": None,
        "learning_extractor": None,
        "outcome_store": None,
        "session_store": None,
        "warden": None,
        "gate": None,
        "sentinel": None,
        "context_builder": None,
        "intent_registry": None,
    }
    values.update(overrides)
    return Container(**values)


def _run(*, legacy: bool) -> Run:
    metadata = {"legacy_node": {"id": "n1"}} if legacy else {}
    graph = Graph(
        workspace_id="ws-1",
        project_id="project-1",
        name="fork",
        nodes=[Node(node_id="n1", node_type="test.fork", metadata=metadata)],
        edges=[],
    )
    return Run(
        run_id="run-fork",
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        status=RunStatus.QUEUED,
        actor_principal_id="user-1",
        provenance={"admission_source": DURABLE_GRAPH_FORK_SOURCE},
    )


async def test_fork_recovery_is_a_noop_without_a_graph_store_or_budget() -> None:
    container = _container()
    assert await container.recover_queued_fork_runs() == 0
    container.graph_run_store = object()  # type: ignore[assignment]
    assert await container.recover_queued_fork_runs(limit=0) == 0


async def test_fork_recovery_executes_canonical_forks_and_skips_legacy_hive_forks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, Any] = {}

    async def _recover(**kwargs: Any) -> int:
        captured.update(kwargs)
        return 4

    container = _container(graph_run_store=object(), run_store=object())
    monkeypatch.setattr(container, "node_resolver", lambda: "resolver")
    monkeypatch.setattr(container, "_recovery_events", lambda: "events")
    monkeypatch.setattr(
        "maistro.graph.durable_runs.recovery.recover_queued_graph_runs",
        _recover,
    )

    assert await container.recover_queued_fork_runs(limit=7) == 4
    assert captured["admission_source"] == DURABLE_GRAPH_FORK_SOURCE
    assert captured["limit"] == 7
    assert captured["events"] == "events"
    assert captured["node_resolver_factory"](_run(legacy=False)) == "resolver"
    assert captured["eligible"](_run(legacy=False)) is True
    assert captured["eligible"](_run(legacy=True)) is False
    foreign = _run(legacy=False)
    foreign = foreign.model_copy(update={"provenance": {"admission_source": "hive_legacy_dag"}})
    assert captured["eligible"](foreign) is False
    assert captured["scan"] is container._fork_recovery_scan
    first_scan = container._fork_recovery_scan
    assert await container.recover_queued_fork_runs(limit=7) == 4
    assert container._fork_recovery_scan is first_scan
