"""route_request() admits and closes a canonical Run (#131).

The chat half of #41. A turn now enters the same spine a task does: admitted as
a Run, moved to running, terminalized whichever way the turn ends, and reported
back additively as `run_id`. These go through `create_container()` specifically,
because the wiring is the thing being tested -- constructing a `ChatRunAdmitter`
directly proves nothing about whether the container reaches for it.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest

from maistro.container import Container, create_container
from maistro.runs.admission import ADMISSION_SOURCE
from maistro.runs.chat_admission import (
    ADMISSION_INCOMPLETE,
    CHAT_SOURCE,
    EXECUTION_NEVER_STARTED,
    SESSION_ID_KEY,
    ChatRunAdmitter,
)
from maistro.runs.chat_refusal import ChatTurnRefused
from maistro.runs.lifecycle import InvalidLifecycleTransition
from maistro.runs.model import TERMINAL_RUN_STATUSES, Run, RunStatus
from maistro.runs.store import RunIntegrityError, RunNotFound
from maistro.security._types import ANONYMOUS_AUTH
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership
from maistro.types.config import AgentConfig
from maistro.workspaces import WorkspaceRole


async def _container() -> Container:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    workspace_id = container.config.workspace_id
    for user_id in (DEFAULT_TEST_ACTOR_PRINCIPAL_ID, "operator-9"):
        if await container.workspace_store.get_membership(workspace_id, user_id=user_id) is None:
            await container.workspace_store.set_membership(
                workspace_id, user_id=user_id, role=WorkspaceRole.CONTRIBUTOR
            )
    return container


class _Conduit:
    """Stands in for the real Conduit, which needs agents this test has not."""

    def __init__(self, *, raises: BaseException | None = None) -> None:
        self.calls: list[list[dict[str, str]]] = []
        self._raises = raises

    async def route_request(self, messages, **_kwargs):
        self.calls.append(messages)
        if self._raises is not None:
            raise self._raises
        return {"choices": [{"message": {"role": "assistant", "content": "hi"}}]}


@pytest.mark.ac("ADR-082326-c126/AC-3")
async def test_a_turn_yields_a_run_id_that_resolves() -> None:
    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request(
        [{"role": "user", "content": "what broke?"}],
        session_id="sess-1",
        request_id="req-1",
    )

    run = await container.run_store.get_run(result["run_id"])
    assert run is not None
    assert run.provenance[ADMISSION_SOURCE] == CHAT_SOURCE
    assert run.provenance[SESSION_ID_KEY] == "sess-1"
    assert run.provenance["request_id"] == "req-1"


@pytest.mark.ac("ADR-082326-c126/AC-3")
async def test_an_authenticated_turn_admits_through_run_authorization() -> None:
    """A caller that crossed the auth boundary admits as that identity (#1152).

    The container must construct a `RunAuthorization` from the authenticated
    principal -- not copy the actor string into every identity field -- so the
    store's scope and owned-agent checks actually run on production admissions.
    """

    class _Auth:
        user_id = "operator-9"

    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request(
        [{"role": "user", "content": "what broke?"}],
        auth=_Auth(),
    )

    run = await container.run_store.get_run(result["run_id"])
    assert run.initiating_principal_id == "operator-9"
    assert run.acting_principal_id == "operator-9"
    assert run.actor_principal_id == "operator-9"
    workspace_id, project_id = await container.chat_admitter.admission_scope()
    assert (run.workspace_id, run.project_id) == (workspace_id, project_id)


async def _provisioned_root(container, workspace_id: str) -> str:
    """A scratch Workspace provisioned through the canonical authority (#37).

    The container's Project store verifies Workspace existence before minting
    a Root, so test scaffolding provisions the Workspace the same way the
    product does — through `workspace_store.create` — instead of asking the
    scope store to mint scope for an id nothing owns.
    """
    if await container.workspace_store.get(workspace_id) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace_id, workspace_id=workspace_id
        )
    await grant_workspace_membership(container.workspace_store, workspace_id)
    if (
        await container.workspace_store.get_membership(
            workspace_id, user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
        )
        is None
    ):
        await container.workspace_store.set_membership(
            workspace_id,
            user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
            role=WorkspaceRole.CONTRIBUTOR,
        )
    return (await container.project_scope_store.create_root(workspace_id)).project_id


async def test_an_anonymous_turn_keeps_the_legacy_admission_path() -> None:
    container = await _container()
    assert await container._chat_run_authorization(ANONYMOUS_AUTH) is None
    assert await container._chat_run_authorization(None) is None


async def test_the_openai_shape_is_untouched() -> None:
    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request([{"role": "user", "content": "hi"}])

    assert result["choices"][0]["message"]["content"] == "hi"
    # Additive, not replacing: a caller that only reads `choices` is unaffected.
    assert set(result) == {"choices", "run_id"}


async def test_the_run_is_completed_when_the_turn_ends() -> None:
    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request([{"role": "user", "content": "hi"}])

    run = await container.run_store.get_run(result["run_id"])
    assert run is not None
    assert run.status is RunStatus.COMPLETED


async def test_a_raising_turn_still_closes_its_run() -> None:
    """A Run left RUNNING is what recovery reads as a process that died."""
    container = await _container()
    container.conduit = _Conduit(raises=RuntimeError("upstream exploded"))

    with pytest.raises(RuntimeError, match="upstream exploded"):
        await container.route_request([{"role": "user", "content": "hi"}])

    runs = [run for run in _chat_runs(container) if run.provenance[ADMISSION_SOURCE] == CHAT_SOURCE]
    assert len(runs) == 1
    assert runs[0].status is RunStatus.FAILED
    assert runs[0].status in TERMINAL_RUN_STATUSES


async def test_cancelled_turn_observes_cancelled_run_without_false_terminalization_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    container = await _container()
    container.conduit = _Conduit(raises=asyncio.CancelledError())

    with (
        caplog.at_level(logging.WARNING, logger="maistro.container"),
        pytest.raises(asyncio.CancelledError),
    ):
        await container.route_request([{"role": "user", "content": "disconnect"}])

    runs = [run for run in _chat_runs(container) if run.provenance[ADMISSION_SOURCE] == CHAT_SOURCE]
    assert len(runs) == 1
    assert runs[0].status is RunStatus.CANCELLED
    assert "could not be terminalized" not in caplog.text


async def test_cancelled_close_rejects_error_payload() -> None:
    """Cancellation is a terminal cause, not a second failure payload."""
    container = await _container()
    run = await container.chat_admitter.admit(
        [{"role": "user", "content": "hi"}],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )

    with pytest.raises(ValueError, match="cannot carry error or result"):
        await container._close_chat_run(run, cancelled=True, error="provider_error")

    unchanged = await container.run_store.get_run(run.run_id)
    assert unchanged is not None
    assert unchanged.status is RunStatus.CREATED


class _BrokenAdmitter:
    async def admit(self, *_args, **_kwargs):
        raise RuntimeError("no project")


async def test_a_turn_whose_admission_fails_is_refused_and_never_dispatched() -> None:
    """No canonical Run, no answer (#1108 owner decision): refuse, retryably."""
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit
    container.chat_admitter = _BrokenAdmitter()  # type: ignore[assignment]

    with pytest.raises(ChatTurnRefused) as refused:
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []
    assert refused.value.retry_after_s > 0
    assert not [run for run in _chat_runs(container) if run.status is RunStatus.RUNNING]


async def test_no_chat_admitter_means_the_turn_is_refused() -> None:
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit
    container.chat_admitter = None  # type: ignore[assignment]

    with pytest.raises(ChatTurnRefused):
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []


async def test_no_run_store_means_an_adopted_run_is_refused() -> None:
    """A Run with nowhere to record its Attempt is not a licence to dispatch."""
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit
    run = await container._admit_chat_turn([{"role": "user", "content": "hi"}])
    container.run_store = None  # type: ignore[assignment]

    with pytest.raises(ChatTurnRefused):
        await container._execute_chat_turn(run, [], conduit.route_request)

    assert conduit.calls == []


async def test_a_pre_dispatch_integrity_failure_is_refused_not_redispatched() -> None:
    """The mutation check for #1108: restoring `return await dispatch()` fails this.

    The store vetoes the Attempt create, so the spine fails before the Attempt
    ever starts -- provably before the model. The turn is refused and the Run
    closed, rather than answered outside the record.
    """
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit
    store = container.run_store

    async def _veto_attempt(*_args, **_kwargs):
        raise RunIntegrityError("attempt write vetoed")

    store.create_attempt = _veto_attempt  # type: ignore[method-assign]

    with pytest.raises(ChatTurnRefused) as refused:
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []
    assert isinstance(refused.value.__cause__, RunIntegrityError)
    (run,) = _chat_runs(container)
    assert run.status in TERMINAL_RUN_STATUSES


async def test_a_pre_dispatch_driver_failure_is_refused_too() -> None:
    """A store outage before the Attempt is not a RunIntegrityError, and no
    less pre-dispatch: refused retryably, not a 500."""
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit

    async def _connection_lost(*_args, **_kwargs):
        raise ConnectionError("database went away")

    container.run_store.create_attempt = _connection_lost  # type: ignore[method-assign]

    with pytest.raises(ChatTurnRefused):
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []


async def test_an_integrity_error_raised_by_the_dispatch_is_not_a_retryable_refusal() -> None:
    """The model was reached, so telling the caller to retry would dispatch twice."""
    container = await _container()
    conduit = _Conduit(raises=RunIntegrityError("stale fence inside the agent"))
    container.conduit = conduit

    with pytest.raises(RunIntegrityError) as raised:
        await container.route_request([{"role": "user", "content": "hi"}])

    assert not isinstance(raised.value, ChatTurnRefused)
    assert len(conduit.calls) == 1


async def test_the_chat_admitter_is_wired_by_the_container() -> None:
    container = await _container()

    assert container.chat_admitter is not None
    assert container.chat_admitter.retained == 0


@pytest.mark.ac("ADR-082326-c126/AC-3")
async def test_terminalized_concurrent_chat_burst_is_swept() -> None:
    """The bound still holds when no later admission arrives to sweep."""
    container = await _container()
    container.chat_admitter = ChatRunAdmitter(
        container.run_store,
        workspace_id=container.config.workspace_id,
        project_store=container.project_scope_store,
        max_retained=2,
    )
    container.conduit = _Conduit()

    results = await asyncio.gather(
        *(container.route_request([{"role": "user", "content": f"turn {i}"}]) for i in range(8))
    )

    assert all("run_id" in result for result in results)
    assert container.chat_admitter.retained <= 2
    terminal_chat_runs = [
        run for run in _chat_runs(container) if run.provenance[ADMISSION_SOURCE] == CHAT_SOURCE
    ]
    assert len(terminal_chat_runs) <= 2
    assert all(run.status in TERMINAL_RUN_STATUSES for run in terminal_chat_runs)


async def test_stalled_admissions_cannot_grow_the_store_past_the_window() -> None:
    """Admission alone, never executed, must not grow the store past the bound.

    The repro: three turns through `_admit_chat_turn` that never reach an
    executor leave three RUNNING Runs with nothing under them, over a window
    of two. The sweep may not skip every non-terminal Run — a stalled turn
    will never terminalize on its own, and a window that shields it grows
    without limit exactly when the process is misbehaving.
    """
    container = await _container()
    container.chat_admitter = ChatRunAdmitter(
        container.run_store,
        workspace_id=container.config.workspace_id,
        project_store=container.project_scope_store,
        max_retained=2,
    )

    admitted = [
        await container._admit_chat_turn([{"role": "user", "content": f"turn {index}"}])
        for index in range(3)
    ]

    assert all(run.status is RunStatus.RUNNING for run in admitted)
    assert container.chat_admitter.retained <= 2
    stored = [run for run in admitted if await container.run_store.get_run(run.run_id) is not None]
    assert [run.run_id for run in stored] == [admitted[1].run_id, admitted[2].run_id]


def _chat_runs(container: Container):
    """Every Run in the container's store. Private access on purpose: the point
    is to see the Run the caller was *not* handed, because the turn raised."""
    return list(container.run_store._runs.values())  # type: ignore[attr-defined]


# --- review findings ------------------------------------------------------


async def test_the_run_records_the_answer_the_turn_gave() -> None:
    """The ADR promises a refused turn's answer is on the record."""
    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request([{"role": "user", "content": "hi"}])

    run = await container.run_store.get_run(result["run_id"])
    assert run is not None
    assert run.result is not None
    assert run.result["answer"] == "hi"
    assert run.result["finish_reason"] is None


async def test_terminalization_survives_the_request_being_cancelled() -> None:
    """`CancelledError` is not an `Exception`, so the write is shielded."""
    import asyncio

    container = await _container()
    started = asyncio.Event()
    finished = asyncio.Event()

    class _SlowStore:
        """A store whose terminal write is slow enough to cancel mid-flight."""

        def __init__(self, inner):
            self._inner = inner
            self.terminal: list[str] = []

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def transition_run(self, run_id, target, **kwargs):
            if target not in TERMINAL_RUN_STATUSES:
                return await self._inner.transition_run(run_id, target, **kwargs)
            started.set()
            await asyncio.sleep(0.05)
            run = await self._inner.transition_run(run_id, target, **kwargs)
            self.terminal.append(run_id)
            finished.set()
            return run

    store = _SlowStore(container.run_store)
    container.run_store = store  # type: ignore[assignment]
    container.conduit = _Conduit()

    turn = asyncio.create_task(container.route_request([{"role": "user", "content": "hi"}]))
    await started.wait()
    turn.cancel()
    await asyncio.gather(turn, return_exceptions=True)

    # The shield detaches the write from the cancelled request rather than
    # completing it synchronously, so the turn ends first and the write lands
    # just after — which is the point: the Run does not stay RUNNING.
    await asyncio.wait_for(finished.wait(), timeout=5)
    assert len(store.terminal) == 1
    run = await store.get_run(store.terminal[0])
    assert run is not None
    assert run.status in TERMINAL_RUN_STATUSES


async def test_admission_defers_the_agent_when_no_hint_is_given() -> None:
    from maistro.runs.chat_admission import AGENT_SELECTION_KEY, DEFERRED_AGENT_SELECTION

    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request([{"role": "user", "content": "hi"}])

    run = await container.run_store.get_run(result["run_id"])
    assert run is not None
    assert run.provenance[AGENT_SELECTION_KEY] == DEFERRED_AGENT_SELECTION


async def test_a_caller_supplied_run_is_adopted_rather_than_duplicated() -> None:
    """The seam a caller needs when it must name the Run before the answer.

    `/v1/chat/completions` puts the run_id in a response header, and a
    streaming response's headers are sent before the first byte — so it admits
    the Run itself and hands it over. Without this, the turn would carry two:
    the one the header advertised, and the one this method admitted and closed.
    """
    container = await _container()
    container.conduit = _Conduit()
    mine = await container.chat_admitter.admit(
        [{"role": "user", "content": "hi"}],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await container.run_store.transition_run(mine.run_id, RunStatus.QUEUED)
    await container.run_store.transition_run(mine.run_id, RunStatus.RUNNING)

    result = await container.route_request([{"role": "user", "content": "hi"}], run=mine)

    assert result["run_id"] == mine.run_id
    runs = [run for run in _chat_runs(container) if run.provenance[ADMISSION_SOURCE] == CHAT_SOURCE]
    assert len(runs) == 1, "a second Run was admitted for a turn that already had one"


async def test_an_adopted_run_is_still_terminalized_here() -> None:
    """Adopting it means owning it. A caller that hands its Run over and then
    also closed it would be racing this method for the same transition; one
    that hands it over and closes nothing would leave it RUNNING, which is what
    recovery reads as a process that died."""
    container = await _container()
    container.conduit = _Conduit()
    mine = await container.chat_admitter.admit(
        [{"role": "user", "content": "hi"}],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    await container.run_store.transition_run(mine.run_id, RunStatus.QUEUED)
    await container.run_store.transition_run(mine.run_id, RunStatus.RUNNING)

    await container.route_request([{"role": "user", "content": "hi"}], run=mine)

    closed = await container.run_store.get_run(mine.run_id)
    assert closed is not None
    assert closed.status is RunStatus.COMPLETED


# --- #338: admission failures are compensated, never stranded ---------------


class _VetoStore:
    """Refuses one chosen lifecycle transition once, then behaves normally."""

    def __init__(self, inner, veto: RunStatus) -> None:
        self._inner = inner
        self._veto: RunStatus | None = veto

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def transition_run(self, run_id, target, **kwargs):
        if target is self._veto:
            self._veto = None
            raise RuntimeError("store hiccup")
        return await self._inner.transition_run(run_id, target, **kwargs)


@pytest.mark.ac("ADR-082826-08f0/AC-6")
async def test_a_failure_persisting_running_cancels_the_queued_run() -> None:
    """#338's exact reproduction: QUEUED persists, RUNNING raises.

    The Run used to stay QUEUED forever — admission swallowed the exception and
    returned None, so `_close_chat_run` had nothing to settle and no sweeper
    owns a QUEUED chat Run. Compensation cancels it with a sanitized category
    before the turn is refused.
    """
    container = await _container()
    container.run_store = _VetoStore(container.run_store, RunStatus.RUNNING)  # type: ignore[assignment]
    conduit = _Conduit()
    container.conduit = conduit

    # Refused, not answered ungoverned (#1108) -- and compensated first.
    with pytest.raises(ChatTurnRefused):
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []
    (run,) = _chat_runs(container)
    assert run.status is RunStatus.CANCELLED
    assert run.error == ADMISSION_INCOMPLETE


async def test_a_failure_persisting_queued_cancels_the_created_run() -> None:
    """The hop before: admit() persisted CREATED, QUEUED raises."""
    container = await _container()
    container.run_store = _VetoStore(container.run_store, RunStatus.QUEUED)  # type: ignore[assignment]
    conduit = _Conduit()
    container.conduit = conduit

    with pytest.raises(ChatTurnRefused):
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []
    (run,) = _chat_runs(container)
    assert run.status is RunStatus.CANCELLED
    assert run.error == ADMISSION_INCOMPLETE


@pytest.mark.parametrize("target", [RunStatus.QUEUED, RunStatus.RUNNING])
@pytest.mark.parametrize("cancelled", [False, True])
async def test_a_committed_admission_write_with_lost_response_is_compensated(
    target: RunStatus, cancelled: bool
) -> None:
    """The caller never dispatches after a write committed but failed to return."""
    container = await _container()
    conduit = _Conduit()
    container.conduit = conduit

    class _CommitThenRaise:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def transition_run(self, run_id, status, **kwargs):
            result = await self._inner.transition_run(run_id, status, **kwargs)
            if status is target:
                if cancelled:
                    raise asyncio.CancelledError
                raise ConnectionError("private database response was lost")
            return result

    container.run_store = _CommitThenRaise(container.run_store)  # type: ignore[assignment]
    with pytest.raises(asyncio.CancelledError if cancelled else ChatTurnRefused):
        await container.route_request([{"role": "user", "content": "hi"}])

    assert conduit.calls == []
    (run,) = _chat_runs(container)
    assert run.status is RunStatus.CANCELLED
    assert run.error == ADMISSION_INCOMPLETE
    assert await container.run_store.list_node_runs(run.run_id) == []


async def test_node_creation_winning_the_final_recovery_race_is_not_cancelled() -> None:
    """A NodeRun committed after the last read still defeats compensation."""
    container = await _container()
    stranded = await _stranded_running_chat_run(container)
    node_id = stranded.graph.materialize().nodes[0].node_id

    class _StartsBeforeCancel:
        def __init__(self, inner):
            self._inner = inner
            self._started = False

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def _start(self):
            if not self._started:
                self._started = True
                await self._inner.create_node_run(stranded.run_id, node_id=node_id)

        async def transition_run(self, run_id, status, **kwargs):
            if status is RunStatus.CANCELLED:
                await self._start()
            return await self._inner.transition_run(run_id, status, **kwargs)

        async def cancel_unstarted_chat_run(self, expected, *, error):
            await self._start()
            return await self._inner.cancel_unstarted_chat_run(expected, error=error)

    container.run_store = _StartsBeforeCancel(container.run_store)  # type: ignore[assignment]
    assert await container.recover_stranded_chat_admissions() == 0
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None and current.status is RunStatus.RUNNING
    (node,) = await container.run_store.list_node_runs(stranded.run_id)
    assert node.status is RunStatus.CREATED


async def test_lost_admission_compensation_race_does_not_sweep_live_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A rejected compare-and-cancel must not trigger retention housekeeping."""
    container = await _container()
    run = await _stranded_running_chat_run(container)
    node_id = run.graph.materialize().nodes[0].node_id
    sweeps: list[bool] = []

    async def _sweep():
        sweeps.append(True)

    monkeypatch.setattr(container, "_sweep_chat_runs", _sweep)

    class _NodeWins:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def cancel_unstarted_chat_run(self, expected, *, error):
            await self._inner.create_node_run(expected.run_id, node_id=node_id)
            return await self._inner.cancel_unstarted_chat_run(expected, error=error)

    container.run_store = _NodeWins(container.run_store)  # type: ignore[assignment]
    await container._cancel_incomplete_admission(run, admission_failed=True)

    assert sweeps == []
    current = await container.run_store.get_run(run.run_id)
    assert current is not None and current.status is RunStatus.RUNNING
    (node,) = await container.run_store.list_node_runs(run.run_id)
    assert node.status is RunStatus.CREATED


@pytest.mark.ac("ADR-082826-08f0/AC-6")
async def test_repeated_compensation_is_idempotent_and_respects_settled_runs() -> None:
    """Compensating twice, or after the Run settled, changes nothing."""
    container = await _container()
    container.conduit = _Conduit()

    result = await container.route_request([{"role": "user", "content": "hi"}])
    settled = await container.run_store.get_run(result["run_id"])
    assert settled is not None
    assert settled.status is RunStatus.COMPLETED

    await container._cancel_incomplete_admission(settled)
    await container._cancel_incomplete_admission(settled)

    current = await container.run_store.get_run(settled.run_id)
    assert current is not None
    assert current.status is RunStatus.COMPLETED
    assert current.error is None


async def test_cancellation_during_admission_compensates_and_propagates() -> None:
    """A client disconnecting mid-admission must not strand the QUEUED Run.

    `CancelledError` is not an `Exception`, so without its own handler the old
    code path never even logged — the Run stayed QUEUED and the cancellation
    escaped before the turn's own shielded terminalization could see a Run.
    """
    import asyncio

    container = await _container()
    started = asyncio.Event()

    class _SlowRunning:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def transition_run(self, run_id, target, **kwargs):
            if target is RunStatus.RUNNING:
                started.set()
                await asyncio.sleep(0.05)
            return await self._inner.transition_run(run_id, target, **kwargs)

    container.run_store = _SlowRunning(container.run_store)  # type: ignore[assignment]
    container.conduit = _Conduit()

    turn = asyncio.create_task(container.route_request([{"role": "user", "content": "hi"}]))
    await started.wait()
    turn.cancel()
    results = await asyncio.gather(turn, return_exceptions=True)
    assert isinstance(results[0], asyncio.CancelledError)

    async def _compensated() -> bool:
        (run,) = _chat_runs(container)
        return run.status is RunStatus.CANCELLED

    # The shield detaches the compensating write from the cancelled request,
    # so it lands just after the turn ends rather than being aborted with it.
    for _ in range(100):
        if await _compensated():
            break
        await asyncio.sleep(0.01)
    (run,) = _chat_runs(container)
    assert run.status is RunStatus.CANCELLED
    assert run.error == ADMISSION_INCOMPLETE


async def test_compensation_declines_a_run_already_past_queued() -> None:
    """A Run at RUNNING returned from admission, so it is `_close_chat_run`'s
    to settle — compensation must observe and step away, not cancel live work."""
    from maistro.graph import Graph, Node

    container = await _container()
    project_id = await _provisioned_root(container, "compensation")
    graph = Graph(
        workspace_id="compensation",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await container.run_store.create_run(
        graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    await container.run_store.transition_run(run.run_id, RunStatus.QUEUED)
    running = await container.run_store.transition_run(run.run_id, RunStatus.RUNNING)

    await container._cancel_incomplete_admission(running)

    current = await container.run_store.get_run(run.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING
    assert current.error is None


async def test_compensation_failure_is_logged_never_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Compensation must not replace the turn's answer: a store that breaks
    during the compensating write itself is logged, and nothing propagates."""
    container = await _container()
    container.conduit = _Conduit()
    result = await container.route_request([{"role": "user", "content": "hi"}])
    run = await container.run_store.get_run(result["run_id"])
    assert run is not None

    class _BrokenGet:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def get_run(self, run_id):
            raise RuntimeError("store down")

    container.run_store = _BrokenGet(container.run_store)  # type: ignore[assignment]
    with caplog.at_level(logging.WARNING):
        await container._cancel_incomplete_admission(run)

    assert "could not be compensated" in caplog.text


# --- #338: RUNNING chat admission with no NodeRun (crash after admission) -


async def _stranded_running_chat_run(
    container: Container,
    *,
    age: timedelta = timedelta(minutes=10),
) -> Run:
    """A chat Run admitted for real, then backdated to RUNNING with no NodeRun.

    Uses the real `chat_admitter` rather than a hand-built Graph so the shape
    (single node, provenance) matches what `_admit_chat_turn` actually
    produces. `ChatAttemptExecutor.execute()` is never called, which is the
    point: this is what a process crash between admission returning and the
    turn's first NodeRun being persisted leaves behind — durable RUNNING
    state a request handler never got the chance to compensate.
    """
    admitted = await container.chat_admitter.admit(
        [{"role": "user", "content": "hi"}],
        session_id=None,
        intent_hint="",
        known_task_types=container.config.task_types,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert admitted is not None
    at = datetime.now(UTC) - age
    await container.run_store.transition_run(admitted.run_id, RunStatus.QUEUED, at=at)
    running = await container.run_store.transition_run(admitted.run_id, RunStatus.RUNNING, at=at)
    return running


async def test_stranded_running_admission_with_no_noderun_is_cancelled() -> None:
    container = await _container()
    stranded = await _stranded_running_chat_run(container)

    recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 1
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None
    assert current.status is RunStatus.CANCELLED
    assert current.error == EXECUTION_NEVER_STARTED


@pytest.mark.parametrize("stage", [RunStatus.CREATED, RunStatus.QUEUED])
async def test_an_admission_stranded_before_running_is_cancelled(stage: RunStatus) -> None:
    """A crash between `create_run` and the RUNNING write strands the Run
    earlier, and it holds an active-root slot all the same (#1182)."""
    container = await _container()
    admitted = await container.chat_admitter.admit(  # type: ignore[union-attr]
        [{"role": "user", "content": "hi"}],
        known_task_types=container.config.task_types,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    if stage is RunStatus.QUEUED:
        await container.run_store.transition_run(admitted.run_id, RunStatus.QUEUED)

    assert await container.recover_stranded_chat_admissions() == 0
    recovered = await container.recover_stranded_chat_admissions(
        now=datetime.now(UTC) + timedelta(hours=1)
    )

    assert recovered == 1
    current = await container.run_store.get_run(admitted.run_id)
    assert current is not None
    assert current.status is RunStatus.CANCELLED
    assert current.error == ADMISSION_INCOMPLETE


async def test_a_running_admission_still_within_its_grace_period_is_left_alone() -> None:
    """A turn that started a moment ago is in flight, not stranded."""
    container = await _container()
    fresh = await _stranded_running_chat_run(container, age=timedelta(seconds=1))

    recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 0
    current = await container.run_store.get_run(fresh.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING
    assert current.error is None


async def test_a_running_chat_run_with_a_noderun_already_is_left_alone() -> None:
    """Old and RUNNING is not on its own stranded — a long turn looks the same
    until its NodeRun is checked, which is why the sweep checks it."""
    container = await _container()
    running = await _stranded_running_chat_run(container)
    node_id = running.graph.materialize().nodes[0].node_id
    await container.run_store.create_node_run(running.run_id, node_id=node_id)

    recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 0
    current = await container.run_store.get_run(running.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING


async def test_a_stranded_admission_from_a_non_chat_source_is_left_alone() -> None:
    """Scoped to `CHAT_SOURCE`: a schedule Run claims its NodeRun and Attempt
    atomically with RUNNING (#251), so this state is not schedule's defect to
    fix here even if it somehow arose."""
    from maistro.graph import Graph, Node

    container = await _container()
    project_id = await _provisioned_root(container, "non-chat")
    graph = Graph(
        workspace_id="non-chat",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    run = await container.run_store.create_run(
        graph,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={ADMISSION_SOURCE: "schedule"},
    )
    at = datetime.now(UTC) - timedelta(minutes=10)
    await container.run_store.transition_run(run.run_id, RunStatus.QUEUED, at=at)
    await container.run_store.transition_run(run.run_id, RunStatus.RUNNING, at=at)

    recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 0
    current = await container.run_store.get_run(run.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING


async def test_stranded_admission_recovery_is_idempotent() -> None:
    container = await _container()
    stranded = await _stranded_running_chat_run(container)

    first = await container.recover_stranded_chat_admissions()
    second = await container.recover_stranded_chat_admissions()

    assert first == 1
    assert second == 0
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None
    assert current.status is RunStatus.CANCELLED
    assert current.error == EXECUTION_NEVER_STARTED


async def test_stranded_admission_recovery_respects_the_limit() -> None:
    container = await _container()
    stranded = [await _stranded_running_chat_run(container) for _ in range(3)]

    recovered = await container.recover_stranded_chat_admissions(limit=2)
    assert recovered == 2

    statuses = {
        run.run_id: (await container.run_store.get_run(run.run_id)).status  # type: ignore[union-attr]
        for run in stranded
    }
    assert sorted(statuses.values(), key=lambda status: status.value) == sorted(
        [RunStatus.CANCELLED, RunStatus.CANCELLED, RunStatus.RUNNING],
        key=lambda status: status.value,
    )

    remaining = await container.recover_stranded_chat_admissions()
    assert remaining == 1


async def test_a_run_advanced_after_listing_is_not_cancelled() -> None:
    """Recovery cannot apply its stale RUNNING snapshot to newer lifecycle state."""
    container = await _container()
    stranded = await _stranded_running_chat_run(container)

    class _AdvancesBeforeCancel:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def cancel_unstarted_chat_run(self, expected, *, error):
            await self._inner.transition_run(expected.run_id, RunStatus.WAITING)
            return await self._inner.cancel_unstarted_chat_run(expected, error=error)

    container.run_store = _AdvancesBeforeCancel(container.run_store)  # type: ignore[assignment]
    assert await container.recover_stranded_chat_admissions() == 0
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None and current.status is RunStatus.WAITING


class _AlreadyTerminalStore:
    """Refuses conditional cancellation as though another path won."""

    def __init__(self, inner) -> None:
        self._inner = inner

    def __getattr__(self, name):
        return getattr(self._inner, name)

    async def cancel_unstarted_chat_run(self, expected, *, error):
        raise InvalidLifecycleTransition("already terminal")


async def test_a_race_to_terminal_during_compensation_is_logged_and_skipped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A Run settled through another path between the eligibility check and
    this sweep's write is not this sweep's to re-litigate."""
    container = await _container()
    await _stranded_running_chat_run(container)
    container.run_store = _AlreadyTerminalStore(container.run_store)  # type: ignore[assignment]

    with caplog.at_level(logging.WARNING):
        recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 0
    assert "could not be compensated" in caplog.text


async def test_the_grace_window_is_judged_against_an_injected_now() -> None:
    """`now` exists so an operator scheduler can drive the tick from a clock
    it controls (ADR-019 shape): the grace window must be measured against
    the injected moment, not the wall clock that keeps moving underneath."""
    container = await _container()
    stranded = await _stranded_running_chat_run(container, age=timedelta(minutes=10))

    # An injected now 8 minutes back reads the backdated Run as 2 minutes
    # old -- inside the 5-minute grace -- so the same durable state the
    # default clock would compensate is left alone here.
    recovered = await container.recover_stranded_chat_admissions(
        now=datetime.now(UTC) - timedelta(minutes=8)
    )
    assert recovered == 0
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING

    # An injected now 3 minutes back reads the very same Run as 7 minutes
    # old -- past grace -- and the sweep compensates it, judged entirely by
    # the injected clock.
    recovered = await container.recover_stranded_chat_admissions(
        now=datetime.now(UTC) - timedelta(minutes=3)
    )
    assert recovered == 1
    current = await container.run_store.get_run(stranded.run_id)
    assert current is not None
    assert current.status is RunStatus.CANCELLED
    assert current.error == EXECUTION_NEVER_STARTED


async def test_the_sweep_asks_the_store_for_chat_runs_only() -> None:
    """The ownership fact goes into the query, not just the per-candidate check.

    Both SQL backends push `admission_source` down, so a deployment whose
    RUNNING set is mostly scheduled work must not make this bounded tick read
    every one of those rows before rejecting them (Codex review).
    """
    container = await _container()
    await _stranded_running_chat_run(container)
    sources: list[str | None] = []

    class _RecordsTheFilter:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def list_by_status(self, status, **kwargs):
            sources.append(kwargs.get("admission_source"))
            return await self._inner.list_by_status(status, **kwargs)

    container.run_store = _RecordsTheFilter(container.run_store)  # type: ignore[assignment]

    await container.recover_stranded_chat_admissions()

    assert sources and set(sources) == {CHAT_SOURCE}


async def test_a_store_that_ignores_the_source_filter_still_spares_a_foreign_run() -> None:
    """The per-candidate source check is defense in depth, not a duplicate.

    The query filters, but a backend that ignored the predicate must still not
    get a schedule Run cancelled with `execution_never_started`.
    """
    from maistro.graph import Graph, Node

    container = await _container()
    project_id = await _provisioned_root(container, "ignores-filter")
    graph = Graph(
        workspace_id="ignores-filter",
        project_id=project_id,
        name="g",
        nodes=[Node(node_id="n1", node_type="agent")],
    )
    foreign = await container.run_store.create_run(
        graph,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={ADMISSION_SOURCE: "schedule"},
    )
    at = datetime.now(UTC) - timedelta(minutes=10)
    await container.run_store.transition_run(foreign.run_id, RunStatus.QUEUED, at=at)
    await container.run_store.transition_run(foreign.run_id, RunStatus.RUNNING, at=at)

    class _IgnoresTheFilter:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def list_by_status(self, status, **kwargs):
            kwargs.pop("admission_source", None)
            return await self._inner.list_by_status(status, **kwargs)

    container.run_store = _IgnoresTheFilter(container.run_store)  # type: ignore[assignment]

    recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 0
    current = await container.run_store.get_run(foreign.run_id)
    assert current is not None
    assert current.status is RunStatus.RUNNING
    assert current.error is None


async def test_a_run_deleted_mid_tick_does_not_abort_the_rest_of_the_sweep(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """`RunNotFound` is a `KeyError`, so letting it out abandoned every later
    candidate for one Run that no longer needed recovering (Codex review).

    Another worker terminalizes a listed Run and retention deletes it before
    this tick's own lookup reaches it. That is a settled race; the Runs behind
    it are still stranded and still this tick's to compensate.
    """
    container = await _container()
    vanished = await _stranded_running_chat_run(container)
    survivor = await _stranded_running_chat_run(container)

    class _VanishesOnLookup:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        async def cancel_unstarted_chat_run(self, expected, *, error):
            if expected.run_id == vanished.run_id:
                raise RunNotFound(expected.run_id)
            return await self._inner.cancel_unstarted_chat_run(expected, error=error)

    container.run_store = _VanishesOnLookup(container.run_store)  # type: ignore[assignment]

    with caplog.at_level(logging.INFO):
        recovered = await container.recover_stranded_chat_admissions()

    assert recovered == 1
    assert "disappeared during recovery" in caplog.text
    settled = await container.run_store.get_run(survivor.run_id)
    assert settled is not None
    assert settled.status is RunStatus.CANCELLED
    assert settled.error == EXECUTION_NEVER_STARTED
    still_there = await container.run_store.get_run(vanished.run_id)
    assert still_there is not None
    assert still_there.status is RunStatus.RUNNING


async def test_sweep_without_an_admitter_is_a_no_op() -> None:
    """Retention rides on the admitter. A Container wired without one (the
    minimal deployment that still closes chat Runs) reaches this guard on
    every closure, and must pass through it without touching a store that is
    not there."""
    container = await _container()
    container.chat_admitter = None  # type: ignore[assignment]

    await container._sweep_chat_runs()


async def test_a_failing_sweep_does_not_replace_the_turns_answer(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Retention is housekeeping that runs after the Run is already terminal:
    a sweep that raises must not fail a turn that was answered, and must be
    logged so the missed trim is visible rather than silent."""
    container = await _container()
    container.conduit = _Conduit()

    async def _explodes() -> int:
        raise RuntimeError("retention exploded")

    # The public `sweep()` hook is exactly what `_sweep_chat_runs` calls after
    # terminalization; admission's internal `_sweep()` is a different method,
    # so the turn itself is unaffected by this stub.
    container.chat_admitter.sweep = _explodes  # type: ignore[method-assign]

    with caplog.at_level(logging.WARNING, logger="maistro.container"):
        result = await container.route_request([{"role": "user", "content": "hi"}])

    assert result["choices"][0]["message"]["content"] == "hi"
    run = await container.run_store.get_run(result["run_id"])
    assert run is not None
    assert run.status is RunStatus.COMPLETED
    assert "chat Run retention sweep failed" in caplog.text
