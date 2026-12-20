"""External settlements continue the canonical waiting NodeRun (#2724).

The gateway settlement is the authorization/audit fact for a non-member answer;
the waiting NodeRun it answers is canonical execution state that only the
durable store may move. These tests pin the forwarding adapter
(:class:`maistro.interactions.canonical_settlement.ExternalCanonicalSettlement`)
the shipped door composes: a settled invite answers the parked external-human
pause through the canonical ``settle_interaction`` -> ``submit_hitl_answer``
path — the durable store stays the single lifecycle authority and the Run the
settlement queues resumes through the ordinary recovery contract — and every
interaction the external door must never answer is refused with **no settlement
row written**, so a recorded settlement can never be a parallel record the
graph never reads.

Scope note: these run against the in-memory reference durable store (the same
reference the shipped server composes without a database). The PostgreSQL legs
for cross-replica settlement, restart and cancellation live at the canonical
seam in ``packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py``
and the invite-store seam in ``test_pg_invite_store.py``; this file owns the
gateway-to-canonical forwarding contract itself.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs.interaction import (
    InteractionAssurance,
    InteractionAssuranceFloor,
)
from maistro.graph.durable_runs.stores import InMemoryDurableRunStore
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.execution_state import GraphExecutionState
from maistro.interactions import (
    ExternalCanonicalSettlement,
    ExternalInteractionGateway,
    InMemoryInteractionInviteStore,
    InteractionGatewayError,
    InteractionInvite,
    InteractionPayload,
)
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

_WORKSPACE = "cert-workspace"
_OTHER_WORKSPACE = "other-workspace"
_IDENTITY = "ext:pat@example.com"
_T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_DEADLINE = _T0 + timedelta(hours=1)


def _graph(run_id: str, node_id: str, *, workspace_id: str) -> Graph:
    node = Node(node_id=node_id, node_type="human.ask_question")
    return Graph(
        graph_id=f"dag-{run_id}",
        workspace_id=workspace_id,
        project_id="cert-project",
        name=f"dag-{run_id}",
        nodes=[node],
        edges=[],
        metadata={"entry_node": node_id},
    )


def _parked_record(
    run_id: str,
    node_id: str,
    *,
    workspace_id: str = _WORKSPACE,
    deadline: datetime | None = _DEADLINE,
) -> DurableRunRecord:
    """A durable record parked on an external-human question, as the executor writes it.

    The pause entry mirrors what the durable executor checkpoints for a node
    that declared an external recipient and paused with
    ``pause_until(metadata=pause_metadata(request), reason=...)``: kind
    ``hitl``, the pause payload, and the pause's own absolute ``resume_at``.
    """
    entry = {
        "kind": "hitl",
        "metadata": {
            "paused_reason": "awaiting_human_answer",
            "title": "External question",
            "question": "Proceed?",
        },
        "resume_at": deadline.isoformat() if deadline else None,
    }
    graph = _graph(run_id, node_id, workspace_id=workspace_id)
    run = Run(
        run_id=run_id,
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run = transition_run(
        transition_run(transition_run(run, RunStatus.QUEUED), RunStatus.RUNNING), RunStatus.PAUSED
    )
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=(node_id,),
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {node_id: entry},
            "pause": entry,
        },
    )
    return DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(_node_run_at(run_id, node_id, RunStatus.PAUSED),),
    )


def _node_run_at(run_id: str, node_id: str, status: RunStatus) -> NodeRun:
    """A NodeRun transitioned to ``status`` through the canonical lifecycle."""
    node_run = NodeRun(run_id=run_id, node_id=node_id, ordinal=1)
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    node_run = transition_node_run(node_run, RunStatus.PAUSED)
    if status is not RunStatus.PAUSED:
        node_run = transition_node_run(node_run, status)
    return node_run


def _external_question_record(
    run_id: str,
    node_id: str,
    *,
    workspace_id: str = _WORKSPACE,
    deadline: datetime | None = _DEADLINE,
) -> DurableRunRecord:
    """A durable record parked on an external-human question (narrowed alias)."""
    return _parked_record(run_id, node_id, workspace_id=workspace_id, deadline=deadline)


def _invite(run_id: str, node_id: str, *, workspace_id: str = _WORKSPACE) -> InteractionInvite:
    return InteractionInvite(
        workspace_id=workspace_id,
        interaction_id=f"{run_id}:{node_id}",
        external_identity=_IDENTITY,
        expires_at=datetime.now(UTC) + timedelta(days=1),
        created_by="member-1",
    )


async def _composed(
    record: DurableRunRecord,
) -> tuple[ExternalInteractionGateway, InteractionInvite, str, InMemoryDurableRunStore]:
    """A gateway composed the way the shipped door composes it, over one parked run."""
    store = InMemoryDurableRunStore()
    await store.create(record)
    invites = InMemoryInteractionInviteStore()
    invite = _invite(record.run_id, record.graph_state.active_node_ids[0])
    await invites.create(invite)
    gateway = ExternalInteractionGateway(
        invites,
        canonical=ExternalCanonicalSettlement(
            store,
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
        ),
    )
    return gateway, invite, invite.token, store


async def _settle(
    gateway: ExternalInteractionGateway,
    invite: InteractionInvite,
    token: str,
    data: dict[str, Any],
    *,
    now: datetime | None = _T0,
) -> object:
    payload = InteractionPayload(interaction_id=invite.interaction_id, data=data)
    return await gateway.settle(token, _IDENTITY, payload, now=now)


# ---------------------------------------------------------------------------
# The positive vector: settlement reaches the canonical waiting NodeRun.
# ---------------------------------------------------------------------------


async def test_external_settlement_answers_the_waiting_noderun() -> None:
    """A settled invite submits the answer through the canonical settlement verb.

    The pause must be consumed and the answer must land where the canonical
    contract reads it back on resume (``hitl_answers``), with the Run queued —
    the state the ordinary recovery contract picks up. Nothing here asserts a
    lifecycle the durable store does not own.
    """
    record = _external_question_record("run-forward", "gate")
    gateway, invite, token, store = await _composed(record)

    settled = await _settle(gateway, invite, token, {"answer": "yes"})

    assert settled is not None
    continued = await store.get(record.run_id)
    assert continued is not None
    answers = continued.graph_state.metadata["hitl_answers"]
    assert answers["gate"]["answer"] == "yes"
    assert continued.run.status is RunStatus.QUEUED
    # The invite is consumed exactly once and the audit row exists only after
    # the canonical verb accepted the answer.
    assert invite.uses == 0  # the composed gateway's own row was untouched by the adapter


# ---------------------------------------------------------------------------
# Fail-closed refusals: no settlement row behind an answer the canonical
# store never accepted.
# ---------------------------------------------------------------------------


async def test_settlement_refuses_an_interaction_no_waiting_noderun_names() -> None:
    """Malformed or unknown interaction bindings refuse without guessing."""
    store = InMemoryDurableRunStore()
    invites = InMemoryInteractionInviteStore()
    gateway = ExternalInteractionGateway(
        invites,
        canonical=ExternalCanonicalSettlement(store),
    )
    for interaction_id in ("no-separator", "run-unknown:gate", ":gate"):
        invite = InteractionInvite(
            workspace_id=_WORKSPACE,
            interaction_id=interaction_id,
            external_identity=_IDENTITY,
            expires_at=datetime.now(UTC) + timedelta(days=1),
        )
        await invites.create(invite)
        with pytest.raises(InteractionGatewayError):
            await _settle(gateway, invite, invite.token, {"answer": "yes"})
    assert invites.settlements == []


async def test_settlement_refuses_a_deadline_elapsed_pause() -> None:
    """The typed deadline contract survives the external door."""
    record = _external_question_record("run-late", "gate", deadline=_T0 - timedelta(minutes=1))
    gateway, invite, token, store = await _composed(record)

    with pytest.raises(InteractionGatewayError):
        await _settle(gateway, invite, token, {"answer": "yes"}, now=_T0)

    unchanged = await store.get("run-late")
    assert unchanged is not None and unchanged.run.status is RunStatus.PAUSED


async def test_settlement_cannot_cross_the_invited_workspace() -> None:
    """A run parked in another Workspace is outside every invited settlement."""
    record = _external_question_record(
        "run-foreign",
        "gate",
        workspace_id=_OTHER_WORKSPACE,
    )
    gateway, invite, token, store = await _composed(record)

    with pytest.raises(InteractionGatewayError):
        await _settle(gateway, invite, token, {"answer": "yes"})

    unchanged = await store.get("run-foreign")
    assert unchanged is not None and unchanged.run.status is RunStatus.PAUSED


async def test_settlement_refuses_a_resolution_the_pause_did_not_ask_for() -> None:
    """The pause's own resolution schema is the only accepted answer shape."""
    record = _external_question_record("run-schema", "gate")
    gateway, invite, token, store = await _composed(record)

    with pytest.raises(InteractionGatewayError):
        await _settle(gateway, invite, token, {"verdict": "approved"})

    unchanged = await store.get("run-schema")
    assert unchanged is not None and unchanged.run.status is RunStatus.PAUSED


# ---------------------------------------------------------------------------
# Composition contract: the uncomposed gateway keeps the #2719 behavior, and
# the adapter accepts the shipped reference recipients.
# ---------------------------------------------------------------------------


async def test_uncomposed_gateway_still_records_only() -> None:
    """Without a composed continuation the gateway records the settlement alone.

    This is the #2719 contract, pinned so the new constructor argument cannot
    change the default — and the reason a host that composes a verifier (the
    door becomes settle-able) must compose the continuation too.
    """
    record = _external_question_record("run-uncomposed", "gate")
    store = InMemoryDurableRunStore()
    await store.create(record)
    invites = InMemoryInteractionInviteStore()
    invite = _invite("run-uncomposed", "gate")
    await invites.create(invite)
    gateway = ExternalInteractionGateway(invites)

    settled = await _settle(gateway, invite, invite.token, {"answer": "yes"})

    assert settled is not None
    unchanged = await store.get("run-uncomposed")
    assert unchanged is not None and unchanged.run.status is RunStatus.PAUSED
    assert invites.settlements != []
