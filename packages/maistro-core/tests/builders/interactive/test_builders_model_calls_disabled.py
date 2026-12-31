"""Builders direct model calls stay disabled until the client uses maistro-server."""

from __future__ import annotations

import pytest

from maistro.builders.agent_loop import AgentLoopConfig, TurnRunner
from maistro.builders.errors import BuildersModelCallsDisabled
from maistro.builders.sandbox import LocalWorktreeSandbox
from maistro.builders.session import BuilderSession


@pytest.mark.asyncio
async def test_turn_runner_without_an_injected_llm_does_not_call_the_gateway(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    constructed: list[object] = []
    posted: list[object] = []

    class _ForbiddenCallable:
        def __init__(self, *args: object, **kwargs: object) -> None:
            constructed.append((args, kwargs))

        def __call__(self, *args: object, **kwargs: object) -> dict[str, str]:
            posted.append((args, kwargs))
            return {"content": "gateway", "stop_reason": "end_turn"}

    monkeypatch.setattr("maistro.builders.responses_callable.LiteLLMCallable", _ForbiddenCallable)
    monkeypatch.setattr(
        "maistro.builders.responses_callable._post",
        lambda *args, **kwargs: posted.append((args, kwargs)),
    )

    session = BuilderSession(sandbox=LocalWorktreeSandbox(tmp_path))
    runner = TurnRunner(session=session, config=AgentLoopConfig())

    with pytest.raises(BuildersModelCallsDisabled, match="#3385"):
        await runner.execute_turn(messages=[{"role": "user", "content": "hi"}])

    assert constructed == []
    assert posted == []


@pytest.mark.asyncio
async def test_a_canonical_turn_without_a_model_client_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    from maistro.builders.interactive import CanonicalInteractiveTurnExecutor
    from maistro.graph.durable_runs import (
        CanonicalDurableRunStore,
        InMemoryGraphContinuationStore,
    )
    from maistro.projects.scope_store import InMemoryProjectScopeStore
    from maistro.runs.model import RunStatus
    from maistro.runs.store import InMemoryRunStore

    posted: list[object] = []
    monkeypatch.setattr(
        "maistro.builders.responses_callable._post",
        lambda *args, **kwargs: posted.append((args, kwargs)),
    )

    projects = InMemoryProjectScopeStore()
    await projects.create_root("builders-cli")
    project = await projects.root_for_workspace("builders-cli")
    runs = InMemoryRunStore(project_store=projects)
    executor = CanonicalInteractiveTurnExecutor(
        run_store=runs,
        durable_store=CanonicalDurableRunStore(runs, InMemoryGraphContinuationStore()),
        workspace_id="builders-cli",
        project_id=project.project_id,
    )
    session = BuilderSession(sandbox=LocalWorktreeSandbox(tmp_path))
    runner = TurnRunner(session=session, config=AgentLoopConfig())

    result = await executor.execute(
        session_id="session-1",
        repo=str(tmp_path),
        prompt="edit the file",
        messages=[{"role": "user", "content": "edit the file"}],
        runner=runner,
    )

    assert result.status is RunStatus.FAILED
    assert "#3385" in result.error
    assert posted == []
    stored = await runs.get_run(result.run_id)
    assert stored is not None
    assert stored.status is RunStatus.FAILED
