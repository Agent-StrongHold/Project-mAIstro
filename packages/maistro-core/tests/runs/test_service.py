from __future__ import annotations

import inspect
from typing import Any

import pytest

from maistro.graph import Graph, Node
from maistro.observability.correlation import current_execution_context
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs import (
    AttemptStatus,
    InMemoryRunStore,
    RunExecutionService,
    RunStatus,
)
from maistro.runs.execution import AttemptExecutionService
from maistro.runs.lifecycle import InvalidLifecycleTransition
from maistro.runtime import PythonExecutionRuntime
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID


async def _service() -> tuple[RunExecutionService, InMemoryRunStore, Graph]:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    project = await project_store.create(
        workspace_id="workspace-1",
        parent_project_id=root.project_id,
        name="Execution",
    )
    store = InMemoryRunStore(project_store=project_store)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())
    graph = Graph(
        graph_id="graph-1",
        workspace_id="workspace-1",
        project_id=project.project_id,
        name="Single node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    return service, store, graph


@pytest.mark.asyncio
async def test_graph_to_run_to_node_run_to_attempt_to_runtime() -> None:
    service, store, graph = await _service()
    run = await service.create_run(
        graph, provenance={"entry": "test"}, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )

    async def executor(work_item: Any, context: Any) -> dict[str, Any]:
        return {"work": work_item, "context": context}

    node_run, attempt = await service.execute_node(
        run.run_id,
        "node-1",
        "payload",
        {"run_id": run.run_id},
        executor=executor,
        executor_id="agent",
    )

    assert node_run.run_id == run.run_id
    assert node_run.node_id == "node-1"
    assert node_run.status is RunStatus.COMPLETED
    assert attempt.node_run_id == node_run.node_run_id
    assert attempt.status is AttemptStatus.COMPLETED
    assert attempt.result == {
        "work": "payload",
        "context": {"run_id": run.run_id},
    }

    stored_run = await store.get_run(run.run_id)
    assert stored_run is not None
    assert stored_run.status is RunStatus.COMPLETED
    assert stored_run.result == attempt.result
    assert stored_run.graph.content_hash == graph.content_hash


@pytest.mark.asyncio
async def test_retry_reuses_node_run_and_creates_new_attempt() -> None:
    service, store, graph = await _service()
    run = await service.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)

    async def fail(_work: Any, _context: Any) -> None:
        raise RuntimeError("transient")

    with pytest.raises(RuntimeError, match="transient"):
        await service.execute_node(
            run.run_id,
            "node-1",
            None,
            None,
            executor=fail,
        )

    node_runs = await store.list_node_runs(run.run_id)
    assert len(node_runs) == 1
    node_run = node_runs[0]
    assert node_run.status is RunStatus.WAITING

    async def succeed(_work: Any, _context: Any) -> str:
        return "ok"

    retry = await service.retry_node(
        node_run.node_run_id,
        None,
        None,
        executor=succeed,
    )

    attempts = await store.list_attempts(node_run.node_run_id)
    assert [attempt.ordinal for attempt in attempts] == [1, 2]
    assert attempts[0].status is AttemptStatus.FAILED
    assert retry.status is AttemptStatus.COMPLETED
    assert retry.node_run_id == node_run.node_run_id


# --- cancellation against a spine that moves underneath the fence ----------


async def test_cancel_run_reports_a_run_that_never_existed() -> None:
    service, _store, _graph = await _service()
    with pytest.raises(ValueError, match="does not exist"):
        await service.cancel_run("run-never-was")


class _VanishingAfterFenceStore(InMemoryRunStore):
    """The Run fence transition lands, then the record is gone."""

    async def transition_run(self, run_id: str, target: RunStatus, **kwargs: object):
        updated = await super().transition_run(run_id, target, **kwargs)  # type: ignore[arg-type]
        if target is RunStatus.CANCELLED:
            self._vanished = True  # type: ignore[attr-defined]
        return updated

    async def get_run(self, run_id: str):
        if getattr(self, "_vanished", False):
            return None
        return await super().get_run(run_id)


async def test_cancel_run_surfaces_a_run_that_vanished_after_its_fence() -> None:
    """A Run that disappears after fencing is torn state, not a cancellation.

    The fence write succeeded, so the caller believes the Run is CANCELLED;
    the re-read that should confirm it finds nothing. Reporting success would
    hide the disagreement between the transition and the record.
    """
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    store = _VanishingAfterFenceStore(project_store=project_store)
    graph = Graph(
        graph_id="graph-vanish",
        workspace_id="workspace-1",
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())

    with pytest.raises(ValueError, match="disappeared during cancellation"):
        await service.cancel_run(run.run_id)


class _FenceLosingToCompletionStore(InMemoryRunStore):
    """The Run COMPLETES in the gap before the CANCELLED fence lands."""

    async def transition_run(self, run_id: str, target: RunStatus, **kwargs: object):
        if target is RunStatus.CANCELLED:
            current = await super().get_run(run_id)
            assert current is not None
            if current.status is RunStatus.RUNNING:
                await super().transition_run(run_id, RunStatus.COMPLETED, result="late success")
            return await super().transition_run(run_id, target, **kwargs)  # type: ignore[arg-type]
        return await super().transition_run(run_id, target, **kwargs)  # type: ignore[arg-type]


async def test_cancel_run_yields_to_a_run_that_completed_first() -> None:
    """A fence that loses a race to COMPLETED returns the survivor, not CANCELLED.

    The Run reached a *successful* terminal state between the caller's read
    and the fence write. The completion is durable truth; cancellation of an
    already-finished Run must report the finished record unchanged.
    """
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    store = _FenceLosingToCompletionStore(project_store=project_store)
    graph = Graph(
        graph_id="graph-race",
        workspace_id="workspace-1",
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())

    survivor = await service.cancel_run(run.run_id)
    assert survivor.status is RunStatus.COMPLETED
    assert survivor.result == "late success"


async def test_cancel_run_probes_attempts_when_no_local_owner_exists() -> None:
    """A Run with live Attempts but no in-process owner still sweeps them.

    The owner probe is what makes run-level cancellation reach a registered
    execution; when there is none, the cancel must still complete the fence
    and the settled-NodeRun sweep without inventing an owner.
    """
    from datetime import timedelta

    service, store, graph = await _service()
    run = await service.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    node_run = await store.create_node_run(run.run_id, node_id="node-1")
    attempt = await store.create_attempt(
        node_run.node_run_id,
        runtime_id="test",
        lease_holder="test",
        lease_ttl=timedelta(seconds=30),
    )
    assert attempt.execution_lease is not None
    await store.transition_attempt(
        attempt.attempt_id,
        AttemptStatus.RUNNING,
        fencing_token=attempt.execution_lease.fencing_token,
    )

    cancelled = await service.cancel_run(run.run_id)
    assert cancelled.status is RunStatus.CANCELLED
    # No local owner was registered, so the live Attempt keeps its epoch.
    persisted = await store.get_attempt(attempt.attempt_id)
    assert persisted is not None
    assert persisted.status is AttemptStatus.RUNNING


class _FenceRejectedThenVanishedStore(InMemoryRunStore):
    """The fence is rejected (the Run moved on) and the record is then gone."""

    async def transition_run(self, run_id: str, target: RunStatus, **kwargs: object):
        if target is RunStatus.CANCELLED:
            self._vanished = True  # type: ignore[attr-defined]
            raise InvalidLifecycleTransition("illegal transition: running -> cancelled")
        return await super().transition_run(run_id, target, **kwargs)  # type: ignore[arg-type]

    async def get_run(self, run_id: str):
        if getattr(self, "_vanished", False):
            return None
        return await super().get_run(run_id)


async def test_cancel_run_surfaces_a_run_that_rejected_the_fence_and_vanished() -> None:
    """A rejected fence followed by a vanished record is a disagreement.

    The transition was refused because the Run had already moved on, and the
    re-read that should say where it moved found nothing at all. There is no
    honest cancellation answer to return.
    """
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    store = _FenceRejectedThenVanishedStore(project_store=project_store)
    graph = Graph(
        graph_id="graph-reject",
        workspace_id="workspace-1",
        project_id=root.project_id,
        name="One node",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await store.transition_run(run.run_id, RunStatus.QUEUED)
    await store.transition_run(run.run_id, RunStatus.RUNNING)
    service = RunExecutionService(store=store, runtime=PythonExecutionRuntime())

    with pytest.raises(ValueError, match="disappeared during cancellation"):
        await service.cancel_run(run.run_id)


async def test_run_execution_service_mutation_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # L48/72/75/102/152/158/205/227 keyword-only parameters & exact defaults
    for fn, kw_name in (
        (RunExecutionService.__init__, "store"),
        (RunExecutionService.create_run, "parent_run_id"),
        (RunExecutionService.execute_node, "executor"),
        (RunExecutionService.retry_node, "executor"),
        (RunExecutionService._fence_cancelled_run, "error"),
        (RunExecutionService.cancel_run, "error"),
    ):
        assert inspect.signature(fn).parameters[kw_name].kind is inspect.Parameter.KEYWORD_ONLY
    assert (
        inspect.signature(RunExecutionService.create_run).parameters["allow_cross_project"].default
        is False
    )
    assert (
        inspect.signature(RunExecutionService.retry_node).parameters["reconcile_logical"].default
        is True
    )

    # L181 retry_node binds run_id when node_run exists (kills `if not node_run`)
    service, store, graph = await _service()
    run = await service.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    seen_run_ids: list[str | None] = []

    async def _cap_exec(work_item: Any, context: Any) -> dict[str, Any]:
        seen_run_ids.append(current_execution_context().run_id)
        return {"ok": True}

    nr = await store.create_node_run(run.run_id, node_id="node-1")
    await service.retry_node(nr.node_run_id, {}, {}, executor=_cap_exec)
    assert seen_run_ids == [run.run_id]

    # L217 _fence_cancelled_run distinguishes early return (non-CANCELLED) vs fallthrough (CANCELLED)
    class _FenceRaceStore(InMemoryRunStore):
        def __init__(self, *a: Any, winner_status: RunStatus, **k: Any) -> None:
            super().__init__(*a, **k)
            self._winner = winner_status
            self.get_after_reject = 0

        async def transition_run(self, run_id: str, target: RunStatus, **kw: Any) -> Any:
            if target is RunStatus.CANCELLED:
                await super().transition_run(run_id, self._winner)
                raise InvalidLifecycleTransition("lost race")
            return await super().transition_run(run_id, target, **kw)

        async def get_run(self, run_id: str) -> Any:
            r = await super().get_run(run_id)
            if r is not None and r.status is self._winner:
                self.get_after_reject += 1
            return r

    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    g2 = Graph(
        graph_id="g-race",
        workspace_id="workspace-1",
        project_id=root.project_id,
        name="n",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )

    # Case A: concurrent COMPLETED wins -> _fence_cancelled_run returns immediately (1 read after reject)
    # and cancel_run returns COMPLETED without calling cancel_registered_run (kills L217 & L249)
    st_comp = _FenceRaceStore(project_store=project_store, winner_status=RunStatus.COMPLETED)
    r_comp = await st_comp.create_run(g2, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await st_comp.transition_run(r_comp.run_id, RunStatus.QUEUED)
    await st_comp.transition_run(r_comp.run_id, RunStatus.RUNNING)
    svc_comp = RunExecutionService(store=st_comp, runtime=PythonExecutionRuntime())

    reg_run_calls: list[str] = []

    async def _spy_cancel_run(rid: str) -> tuple[bool, dict[str, bool]]:
        reg_run_calls.append(rid)
        return False, {}

    monkeypatch.setattr(
        AttemptExecutionService, "cancel_registered_run_evidence", staticmethod(_spy_cancel_run)
    )
    out_comp = await svc_comp.cancel_run(r_comp.run_id)
    assert out_comp.status is RunStatus.COMPLETED
    assert st_comp.get_after_reject == 2
    assert reg_run_calls == []

    # Case B: concurrent CANCELLED wins -> _fence_cancelled_run falls through
    # and cancel_run proceeds to cancel_registered_run_evidence
    st_can = _FenceRaceStore(project_store=project_store, winner_status=RunStatus.CANCELLED)
    r_can = await st_can.create_run(g2, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
    await st_can.transition_run(r_can.run_id, RunStatus.QUEUED)
    await st_can.transition_run(r_can.run_id, RunStatus.RUNNING)
    svc_can = RunExecutionService(store=st_can, runtime=PythonExecutionRuntime())
    out_can = await svc_can.cancel_run(r_can.run_id)
    assert out_can.status is RunStatus.CANCELLED
    assert st_can.get_after_reject >= 2
    assert reg_run_calls == [r_can.run_id]


@pytest.mark.asyncio
async def test_run_execution_service_signal_local_owners_contracts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_store = InMemoryProjectScopeStore()
    root = await project_store.create_root("workspace-1")
    g2 = Graph(
        graph_id="g-race",
        workspace_id="workspace-1",
        project_id=root.project_id,
        name="n",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    # _signal_local_owners probes cancel_registered_evidence only for attempts not already signaled
    for signaled_by_run, expected_attempt_cancels in (({"att-1": True}, []), ({}, ["att-1"])):
        st_own = InMemoryRunStore(project_store=project_store)
        r_own = await st_own.create_run(g2, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
        await st_own.transition_run(r_own.run_id, RunStatus.QUEUED)
        await st_own.transition_run(r_own.run_id, RunStatus.RUNNING)
        nr_own = await st_own.create_node_run(r_own.run_id, node_id="node-1")
        await st_own.transition_node_run(nr_own.node_run_id, RunStatus.QUEUED)
        await st_own.transition_node_run(nr_own.node_run_id, RunStatus.RUNNING)
        att_own = await st_own.create_attempt(nr_own.node_run_id)
        await st_own.transition_attempt(att_own.attempt_id, AttemptStatus.RUNNING)
        svc_own = RunExecutionService(store=st_own, runtime=PythonExecutionRuntime())

        att_calls: list[str] = []
        run_signals = {att_own.attempt_id: True} if signaled_by_run else {}
        expected = [att_own.attempt_id] if expected_attempt_cancels else []

        async def _fake_run_cancel(
            _rid: str, _sig: dict[str, bool] = run_signals
        ) -> tuple[bool, dict[str, bool]]:
            return bool(_sig), dict(_sig)

        async def _fake_att_cancel(aid: str, _calls: list[str] = att_calls) -> bool:
            _calls.append(aid)
            return True

        monkeypatch.setattr(
            AttemptExecutionService,
            "cancel_registered_run_evidence",
            staticmethod(_fake_run_cancel),
        )
        monkeypatch.setattr(
            AttemptExecutionService,
            "cancel_registered_evidence",
            staticmethod(_fake_att_cancel),
        )
        await svc_own.cancel_run(r_own.run_id)
        assert att_calls == expected
