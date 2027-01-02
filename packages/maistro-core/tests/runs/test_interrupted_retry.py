"""Bounded retry of Runs parked by crash recovery (#3336).

Recovery parks a reclaimed Attempt. These tests pin the decision that follows:
safe work is retried a limited number of times, an unclear outside effect asks
instead of repeating, an abandoned chat is marked interrupted, an explicit
retry opens a new Attempt on the same Run, and an unanswered question expires
without approving a repeat.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from maistro.container import create_container
from maistro.graph import Graph, Node
from maistro.graph.nodes.base import ReplaySemantics
from maistro.runs.interrupted_retry import (
    MAX_AUTO_RETRIES,
    QUESTION_TTL,
    RecoveryAction,
    classify_interrupted_recovery,
    recovery_question_id,
)
from maistro.runs.model import AttemptStatus, CancellationCause, RunStatus
from maistro.runs.sources import ADMISSION_SOURCE, CHAT_SOURCE, SCHEDULE_SOURCE
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID, grant_workspace_membership
from maistro.types.config import AgentConfig
from maistro.workspaces.model import WorkspaceRole

_NOW = datetime(2026, 12, 29, 18, 0, tzinfo=UTC)


def _classify(**overrides: object) -> RecoveryAction:
    values: dict[str, object] = {
        "admission_source": SCHEDULE_SOURCE,
        "replay": ReplaySemantics.PURE,
        "recovered_attempts": 1,
        "invocation_statuses": (),
        "question_deadline": None,
        "answered_retry": False,
        "now": _NOW,
    }
    values.update(overrides)
    return classify_interrupted_recovery(**values)  # type: ignore[arg-type]


def test_safe_interrupted_work_is_retried() -> None:
    assert _classify() is RecoveryAction.RETRY


def test_an_unclear_outside_effect_asks_instead_of_repeating() -> None:
    assert _classify(invocation_statuses=("unknown",)) is RecoveryAction.ASK
    assert _classify(replay=ReplaySemantics.NON_RETRYABLE) is RecoveryAction.ASK


def test_automatic_retry_stops_at_the_bound() -> None:
    assert _classify(recovered_attempts=MAX_AUTO_RETRIES) is RecoveryAction.RETRY
    assert _classify(recovered_attempts=MAX_AUTO_RETRIES + 1) is RecoveryAction.ASK


def test_an_abandoned_chat_is_marked_interrupted() -> None:
    assert _classify(admission_source=CHAT_SOURCE) is RecoveryAction.INTERRUPT_CHAT


def test_an_open_question_waits_and_an_unanswered_one_expires() -> None:
    deadline = _NOW + QUESTION_TTL
    assert _classify(question_deadline=deadline) is RecoveryAction.WAIT
    assert _classify(question_deadline=_NOW - timedelta(seconds=1)) is RecoveryAction.EXPIRE


def test_silence_does_not_become_a_retry_after_the_user_answers() -> None:
    assert (
        _classify(
            question_deadline=_NOW + QUESTION_TTL,
            answered_retry=True,
            replay=ReplaySemantics.NON_RETRYABLE,
        )
        is RecoveryAction.RETRY
    )


async def _parked_schedule_run(
    container: object, *, node_type: str, source: str
) -> tuple[str, str]:
    store = container.run_store  # type: ignore[attr-defined]
    workspace_id = "ws-interrupted-retry"
    if await container.workspace_store.get(workspace_id) is None:  # type: ignore[attr-defined]
        await container.workspace_store.create(  # type: ignore[attr-defined]
            creator_user_id="test", name=workspace_id, workspace_id=workspace_id
        )
    await grant_workspace_membership(container.workspace_store, workspace_id)
    await container.workspace_store.set_membership(  # type: ignore[attr-defined]
        workspace_id,
        user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        role=WorkspaceRole.MEMBER,
    )
    root = await container.project_scope_store.create_root(workspace_id)  # type: ignore[attr-defined]
    graph = Graph(
        workspace_id=workspace_id,
        project_id=root.project_id,
        name="one step",
        nodes=[Node(node_id="step", node_type=node_type)],
    )
    run = await store.create_run(
        graph,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
        provenance={ADMISSION_SOURCE: source},
    )
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        run = await store.transition_run(run.run_id, status)
    node_run = await store.create_node_run(run.run_id, node_id="step")
    for status in (RunStatus.QUEUED, RunStatus.RUNNING):
        node_run = await store.transition_node_run(node_run.node_run_id, status)
    attempt = await store.create_attempt(
        node_run.node_run_id, lease_holder="worker-retry", lease_ttl=timedelta(seconds=30)
    )
    lease = attempt.execution_lease
    assert lease is not None and lease.expires_at is not None
    after = lease.expires_at + timedelta(seconds=1)
    assert await container.recover_abandoned_attempts(now=after) == 1  # type: ignore[attr-defined]
    parked = await store.get_run(run.run_id)
    assert parked is not None and parked.status is RunStatus.WAITING
    settled = await store.get_attempt(attempt.attempt_id)
    assert settled is not None
    assert settled.status is AttemptStatus.CANCELLED
    assert settled.cancellation_cause is CancellationCause.RECOVERED
    return run.run_id, node_run.node_run_id


@pytest.mark.asyncio
async def test_a_safe_parked_schedule_run_is_retried_as_a_new_attempt() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )

    decided = await container.retry_interrupted_runs(now=_NOW)

    assert decided == 1
    attempts = await container.run_store.list_attempts(node_run_id)
    assert [attempt.ordinal for attempt in attempts] == [1, 2]
    assert attempts[0].cancellation_cause is CancellationCause.RECOVERED
    assert attempts[1].status is AttemptStatus.COMPLETED
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_an_abandoned_chat_stays_parked_and_records_the_question() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=CHAT_SOURCE
    )

    assert await container.retry_interrupted_runs(now=_NOW) == 1

    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING
    attempts = await container.run_store.list_attempts(node_run_id)
    assert len(attempts) == 1
    question = await container.canonical_event_publisher.store.get(
        recovery_question_id(run_id, attempts[0].attempt_id)
    )
    assert question is not None
    assert question.payload["reason"] == "interrupted_chat"


@pytest.mark.asyncio
async def test_an_unanswered_recovery_question_expires_without_a_new_attempt() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="agent", source=SCHEDULE_SOURCE
    )
    assert await container.retry_interrupted_runs(now=_NOW) == 1
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING

    later = _NOW + QUESTION_TTL + timedelta(seconds=1)
    assert await container.retry_interrupted_runs(now=later) == 1

    expired = await container.run_store.get_run(run_id)
    assert expired is not None and expired.status is RunStatus.TIMED_OUT
    attempts = await container.run_store.list_attempts(node_run_id)
    assert len(attempts) == 1


@pytest.mark.asyncio
async def test_an_explicit_retry_opens_a_new_attempt_on_the_same_run() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=CHAT_SOURCE
    )
    assert await container.retry_interrupted_runs(now=_NOW) == 1

    with pytest.raises(RuntimeError, match="turn input was not retained"):
        await container.retry_interrupted_run(run_id, now=_NOW)

    attempts = await container.run_store.list_attempts(node_run_id)
    assert len(attempts) == 1
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_retry_asks_when_the_acting_principal_left_the_workspace() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )
    await container.workspace_store.remove_membership(
        "ws-interrupted-retry", user_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )

    assert await container.retry_interrupted_runs(now=_NOW) == 1

    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING
    assert len(await container.run_store.list_attempts(node_run_id)) == 1


@pytest.mark.asyncio
async def test_an_open_question_is_left_alone_on_the_next_tick() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, _node_run_id = await _parked_schedule_run(
        container, node_type="agent", source=SCHEDULE_SOURCE
    )
    assert await container.retry_interrupted_runs(now=_NOW) == 1
    assert await container.retry_interrupted_runs(now=_NOW) == 0
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING


@pytest.mark.asyncio
async def test_retrying_a_missing_run_is_refused() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    with pytest.raises(KeyError):
        await container.retry_interrupted_run("missing-run", now=_NOW)


@pytest.mark.asyncio
async def test_an_explicit_retry_of_unparked_work_changes_nothing() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )
    await container.retry_interrupted_runs(now=_NOW)
    settled = await container.retry_interrupted_run(run_id, now=_NOW)
    assert settled.status is RunStatus.COMPLETED
    assert len(await container.run_store.list_attempts(node_run_id)) == 2


@pytest.mark.asyncio
async def test_a_tick_limit_stops_after_one_decision() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    await _parked_schedule_run(container, node_type="agent", source=SCHEDULE_SOURCE)
    await _parked_schedule_run(container, node_type="agent", source=SCHEDULE_SOURCE)
    assert await container.retry_interrupted_runs(limit=1, now=_NOW) == 1


@pytest.mark.asyncio
async def test_recovery_helpers_cover_the_refusal_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from maistro.container import _question_deadline
    from maistro.graph.nodes.base import ReplaySemantics
    from maistro.runs.consumption import ScheduleAttemptExecutor
    from maistro.runs.model import RunStatus as Status
    from maistro.runs.store import RunIntegrityError

    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )
    run = await container.run_store.get_run(run_id)
    assert run is not None

    assert _question_deadline(None) is None
    assert _question_deadline(SimpleNamespace(payload={"deadline": 1})) is None

    running = run.model_copy(update={"status": Status.RUNNING})
    assert await container._interrupted_park(running) is None

    container.workspace_store = None
    assert await container._retry_authority_holds(run) is True
    container.workspace_store = SimpleNamespace()
    assert await container._retry_authority_holds(run) is True

    container.capability_effects = None
    assert await container._invocation_statuses(run_id, "attempt", _NOW) == ()
    await container._reconcile_attempt_invocations([], run_id, "attempt", _NOW)

    class _Row:
        def __init__(self) -> None:
            self.run_id = "other"
            self.attempt_id = "attempt"
            self.binding = SimpleNamespace(provider_name="")
            self.invocation_id = "inv"

    assert container._adapter_for_invocation(_Row(), run_id, "attempt") is None
    row = _Row()
    row.run_id = run_id
    assert container._adapter_for_invocation(row, run_id, "attempt") is None

    seen: list[str] = []

    class _Service:
        async def reconcile_with_provider(
            self, invocation_id: str, adapter: object, *, stale_before: object
        ) -> None:
            seen.append(invocation_id)

    container.capability_effects = SimpleNamespace(invocations=_Service(), invocation_store=None)
    container.provider_reconciliation_adapters = {"openai": object()}
    matched = _Row()
    matched.run_id = run_id
    matched.attempt_id = "attempt"
    matched.binding = SimpleNamespace(provider_name="openai")
    skipped = _Row()
    await container._reconcile_attempt_invocations([skipped, matched], run_id, "attempt", _NOW)
    assert seen == ["inv"]

    container.canonical_event_publisher = None
    assert await container._recovery_event("missing") is None
    await container._record_recovery_question(
        run,
        node_run_id=node_run_id,
        attempt_id="attempt",
        reason="recovery_question",
        deadline=_NOW,
    )
    await container._record_recovery_answer(run, now=_NOW)

    multi = run.model_copy(
        update={
            "graph": run.graph,
        }
    )
    # A graph with two nodes is not retryable by the single-node consumer.
    graph = run.graph.materialize()
    graph.nodes.append(graph.nodes[0].model_copy(update={"node_id": "other"}))
    multi = run.model_copy(update={"graph": type(run.graph).from_graph(graph)})
    assert container._replay_semantics(multi) is ReplaySemantics.NON_RETRYABLE

    class _Bad:
        replay_semantics = "not-a-contract"

    monkeypatch.setattr(container, "node_resolver", lambda: lambda *_args, **_kwargs: _Bad())
    assert container._replay_semantics(run) is ReplaySemantics.NON_RETRYABLE

    class _Keyless:
        replay_semantics = ReplaySemantics.EFFECT_KEY

    monkeypatch.setattr(container, "node_resolver", lambda: lambda *_args, **_kwargs: _Keyless())
    assert container._replay_semantics(run) is ReplaySemantics.NON_RETRYABLE

    executor = ScheduleAttemptExecutor(container.run_store, node_resolver=container.node_resolver())
    node_run = await container.run_store.get_node_run(node_run_id)
    assert node_run is not None

    async def _two_node_runs(_run_id: str) -> list[object]:
        return [node_run, node_run]

    monkeypatch.setattr(container.run_store, "list_node_runs", _two_node_runs)
    with pytest.raises(RunIntegrityError):
        await executor.retry_interrupted(run)


@pytest.mark.asyncio
async def test_chat_and_task_retries_use_their_own_dispatch() -> None:
    from maistro.graph.types import ConductorOutput
    from maistro.runs.sources import CHAT_SOURCE, TASK_QUEUE_SOURCE
    from maistro.tasks.admission import TASK_PAYLOAD_KEY
    from maistro.tasks.execution import DEFAULT_TASK_LEASE_TTL

    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, _node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=CHAT_SOURCE
    )
    run = await container.run_store.get_run(run_id)
    assert run is not None
    with pytest.raises(RuntimeError, match="turn input was not retained"):
        await container._dispatch_interrupted_retry(run)

    task_id, task_node_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=TASK_QUEUE_SOURCE
    )
    task = await container.run_store.get_run(task_id)
    assert task is not None
    task = task.model_copy(
        update={
            "provenance": {
                "admission_source": TASK_QUEUE_SOURCE,
                TASK_PAYLOAD_KEY: {"description": "retry"},
            }
        }
    )
    with pytest.raises(RuntimeError, match="no task executor"):
        await container._dispatch_interrupted_retry(task)

    async def _execute(work_item: object) -> ConductorOutput:
        return ConductorOutput(final_answer="retried", success=True)

    container.interrupted_task_executor = _execute
    from maistro.tasks.execution import TaskAttemptExecutor
    from maistro.tasks.models import TaskCreate

    # The parked fixture has no task payload on the stored Run. The dispatcher
    # reads the payload from the Run it is given, and the executor reloads the
    # same Run id to open the replacement Attempt.
    await container._retry_interrupted_task(task, TASK_PAYLOAD_KEY, TaskAttemptExecutor, TaskCreate)
    attempts = await container.run_store.list_attempts(task_node_id)
    assert len(attempts) == 2
    lease = attempts[1].execution_lease
    assert lease is not None and lease.expires_at is not None
    assert lease.expires_at - lease.issued_at == DEFAULT_TASK_LEASE_TTL
    finished = await container.run_store.get_run(task_id)
    assert finished is not None and finished.status is RunStatus.COMPLETED


@pytest.mark.asyncio
async def test_a_prior_retry_answer_does_not_authorize_the_next_crash() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="agent", source=SCHEDULE_SOURCE
    )
    assert await container.retry_interrupted_runs(now=_NOW) == 1

    async def _hang(run: object) -> None:
        store = container.run_store
        node_run = await store.get_node_run(node_run_id)
        assert node_run is not None
        await store.transition_run(run_id, RunStatus.RUNNING)
        await store.transition_node_run(node_run_id, RunStatus.RUNNING)
        await store.create_attempt(
            node_run_id, lease_holder="hang-retry", lease_ttl=timedelta(seconds=30)
        )

    container._dispatch_interrupted_retry = _hang  # type: ignore[method-assign]
    await container.retry_interrupted_run(run_id, now=_NOW)
    hanging = (await container.run_store.list_attempts(node_run_id))[-1]
    lease = hanging.execution_lease
    assert lease is not None and lease.expires_at is not None
    assert (
        await container.recover_abandoned_attempts(now=lease.expires_at + timedelta(seconds=1)) == 1
    )

    assert await container.retry_interrupted_runs(now=_NOW) == 1
    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING
    assert len(await container.run_store.list_attempts(node_run_id)) == 2
    question = await container.canonical_event_publisher.store.get(
        recovery_question_id(run_id, hanging.attempt_id)
    )
    assert question is not None


@pytest.mark.asyncio
async def test_a_durable_graph_run_is_not_retried_as_a_schedule() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source="durable_graph"
    )

    assert await container.retry_interrupted_runs(now=_NOW) == 1

    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.WAITING
    assert len(await container.run_store.list_attempts(node_run_id)) == 1
    with pytest.raises(RuntimeError, match="original executor"):
        await container.retry_interrupted_run(run_id, now=_NOW)


@pytest.mark.asyncio
async def test_one_undecidable_run_does_not_stop_the_retry_tick(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    bad_id, _bad_node = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )
    good_id, good_node = await _parked_schedule_run(
        container, node_type="transform.alias_keys", source=SCHEDULE_SOURCE
    )
    original = container._decide_interrupted_run

    async def _decide(run: object, *, now: object, explicit: bool) -> bool:
        if getattr(run, "run_id", None) == bad_id:
            raise RuntimeError("owner refused")
        return await original(run, now=now, explicit=explicit)  # type: ignore[arg-type]

    monkeypatch.setattr(container, "_decide_interrupted_run", _decide)
    assert await container.retry_interrupted_runs(now=_NOW) == 1
    good = await container.run_store.get_run(good_id)
    assert good is not None and good.status is RunStatus.COMPLETED
    assert len(await container.run_store.list_attempts(good_node)) == 2


@pytest.mark.asyncio
async def test_expiry_finishes_a_run_whose_node_already_timed_out() -> None:
    container = await create_container(AgentConfig(router_api_key="test-key"))
    run_id, node_run_id = await _parked_schedule_run(
        container, node_type="agent", source=SCHEDULE_SOURCE
    )
    await container.run_store.transition_node_run(
        node_run_id, RunStatus.TIMED_OUT, error="recovery_question_expired"
    )

    assert await container.retry_interrupted_runs(now=_NOW) == 1

    run = await container.run_store.get_run(run_id)
    assert run is not None and run.status is RunStatus.TIMED_OUT
