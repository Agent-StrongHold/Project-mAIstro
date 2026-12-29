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
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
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
    question = await container.canonical_event_publisher.store.get(recovery_question_id(run_id))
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

    await container.retry_interrupted_run(run_id, now=_NOW)

    attempts = await container.run_store.list_attempts(node_run_id)
    assert len(attempts) == 2
    assert attempts[1].ordinal == 2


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
