"""Shipped HTTP composition reaches canonical PG execution, not just audit (#2724).

Only the external verifier is doubled. This is not provider/UAT certification
or a real process restart: pools, stores and gateway are reconstructed against
the migrated PostgreSQL database, and the ordinary recovery tick continues the
same canonical Run. No member account is supplied to the external HTTP door.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    HitlAuthorization,
    recover_queued_graph_runs,
    run_durable_graph,
)
from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import pause_until
from maistro.interactions import (
    ExternalPrincipalUnverified,
    InteractionInvite,
    VerifiedExternalPrincipal,
)
from maistro.persistence import _register_json_codecs
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn, provision_workspace
from maistro_server.api import interactions
from maistro_server.main import _compose_interaction_gateway

pytestmark = [pytest.mark.contract("behavioral")]

_PRINCIPAL = VerifiedExternalPrincipal(
    provider="test-provider", subject="external-recipient", email_verified=True
)
_PROOF = "test-only-verified-proof"


class _Verifier:
    async def verify_external_principal(self, credential: str | None) -> VerifiedExternalPrincipal:
        if credential != _PROOF:
            raise ExternalPrincipalUnverified("not vouched for")
        return _PRINCIPAL


class _Input(BaseModel):
    pass


class _Output(BaseModel):
    text: str = "done"


class _Step(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.http_pg_continuation.step"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Input
    output_schema: ClassVar[type[BaseModel]] = _Output

    async def _execute(self, inputs: _Input, ctx: NodeContext) -> _Output:
        return _Output()


class _Question(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.http_pg_continuation.question"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _Input
    output_schema: ClassVar[type[BaseModel]] = _Output

    async def _execute(self, inputs: _Input, ctx: NodeContext) -> _Output:
        answers = (ctx.metadata or {}).get("hitl_answers", {})
        if ctx.node_id in answers:
            assert answers[ctx.node_id]["answer"] == "yes"
            return _Output(text="answered")
        pause_until(
            "awaiting_human_answer",
            resume_at=datetime.now(UTC) + timedelta(hours=1),
            metadata={"question": "Ship it?"},
        )


@dataclass
class _Replica:
    pool: Any
    runs: PgRunStore
    durable: CanonicalDurableRunStore


@pytest.fixture
async def replica_factory() -> AsyncIterator[Any]:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            pytest.fail("MAISTRO_REQUIRE_PG_LEGS needs MAISTRO_TEST_PG_DSN for HTTP/PG evidence")
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    import asyncpg

    replicas: list[_Replica] = []

    async def create() -> _Replica:
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)
        runs = PgRunStore(pool, project_store=PgProjectScopeStore(pool))
        replica = _Replica(
            pool, runs, CanonicalDurableRunStore(runs, PgGraphContinuationStore(pool))
        )
        replicas.append(replica)
        return replica

    try:
        yield create
    finally:
        for replica in replicas:
            await replica.pool.close()


@pytest.mark.parametrize("outcome", ["answer", "cancel"])
async def test_http_pg_continuation_after_reconstruction(
    replica_factory: Any, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    a = await replica_factory()
    workspace = f"http-pg-2724-{uuid4().hex}"
    await provision_workspace(a.pool, workspace)
    projects = PgProjectScopeStore(a.pool)
    root = await projects.create_root(workspace)
    project = await projects.create(
        workspace_id=workspace, parent_project_id=root.project_id, name="HTTP continuation"
    )
    nodes = {"start": _Step(), "ask": _Question(), **{f"branch-{i}": _Step() for i in range(3)}}
    graph = Graph(
        workspace_id=workspace,
        project_id=project.project_id,
        name="external human plus independent chain",
        nodes=[Node(node_id=key, node_type=node.kind) for key, node in nodes.items()],
        edges=[
            Edge(edge_id="start-ask", from_node="start", to_node="ask"),
            Edge(
                edge_id="start-branch",
                from_node="start",
                to_node="branch-0",
                metadata={"parallel": True},
            ),
            Edge(edge_id="branch-0-1", from_node="branch-0", to_node="branch-1"),
            Edge(edge_id="branch-1-2", from_node="branch-1", to_node="branch-2"),
        ],
        metadata={"entry_node": "start"},
    )
    admitted = await a.runs.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    await run_durable_graph(
        graph,
        store=a.durable,
        run_store=a.runs,
        run_id=admitted.run_id,
        node_resolver=lambda node_id, _graph: nodes[node_id],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    gateway = _compose_interaction_gateway(a.pool, a.durable)
    invite = await gateway._store.create(
        InteractionInvite(
            workspace_id=workspace,
            interaction_id=f"{admitted.run_id}:ask",
            external_identity=_PRINCIPAL.binding,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    # Discard the writer's connections before the HTTP door reads the token.
    await a.pool.close()
    b = await replica_factory()
    gateway = _compose_interaction_gateway(b.pool, b.durable)
    monkeypatch.setattr(interactions, "_gateway", gateway)
    monkeypatch.setattr(interactions, "_principal_verifier", _Verifier())
    monkeypatch.setattr(interactions, "_assurance_floor", None)
    app = FastAPI()
    app.include_router(interactions.router, prefix="/v1")

    parked = await b.durable.get(admitted.run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED
    assert parked.hitl_answers == {} and parked.graph_state.active_node_ids == ("ask",)
    siblings = tuple(n for n in parked.node_runs if n.node_id.startswith("branch-"))
    assert len(siblings) == 3 and all(n.status is RunStatus.COMPLETED for n in siblings)
    sibling_ids = {n.node_run_id for n in siblings}
    sibling_attempts = tuple(a for a in parked.attempts if a.node_run_id in sibling_ids)
    assert len(sibling_attempts) == 3

    if outcome == "cancel":

        async def operator_membership(principal: str, workspace_id: str) -> bool:
            return principal == "operator" and workspace_id == workspace

        await b.durable.cancel_hitl(
            admitted.run_id,
            node_id="ask",
            authorization=HitlAuthorization(
                effective_principal="operator",
                workspace_ids=frozenset({workspace}),
                membership_check=operator_membership,
            ),
        )

    before_http = await b.durable.get(admitted.run_id)
    headers = {interactions.EXTERNAL_PROOF_HEADER: _PROOF, interactions.EXTERNAL_CSRF_HEADER: "1"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        view = await client.get(
            "/v1/interactions/external/view", params={"token": invite.token}, headers=headers
        )
        assert view.status_code == 200
        assert view.json()["interaction_id"] == invite.interaction_id
        assert invite.token not in view.text and "set-cookie" not in view.headers
        # Even an authenticated scanner GET must be inert in both PG authorities.
        assert await b.durable.get(admitted.run_id) == before_http
        assert (
            await b.pool.fetchval(
                "SELECT uses FROM interaction_invites WHERE invite_id=$1", invite.invite_id
            )
            == 0
        )
        assert (
            await b.pool.fetchval(
                "SELECT count(*) FROM interaction_settlements WHERE invite_id=$1", invite.invite_id
            )
            == 0
        )
        response = await client.post(
            "/v1/interactions/external/settle",
            params={"token": invite.token},
            json={"data": {"answer": "yes"}},
            headers=headers,
        )
        assert response.status_code == (201 if outcome == "answer" else 404), response.text
        assert invite.token not in response.text and "set-cookie" not in response.headers
        replay = await client.post(
            "/v1/interactions/external/settle",
            params={"token": invite.token},
            json={"data": {"answer": "overwrite"}},
            headers=headers,
        )
        assert replay.status_code == 404

    # A third independently pooled reader/recovery worker trusts only committed rows.
    await b.pool.close()
    c = await replica_factory()
    continued = await c.durable.get(admitted.run_id)
    assert continued is not None
    rows = await c.pool.fetch(
        "SELECT payload FROM interaction_settlements WHERE invite_id=$1", invite.invite_id
    )
    if outcome == "answer":
        assert continued.run.status is RunStatus.QUEUED
        assert continued.hitl_answers["ask"]["answer"] == "yes"
        assert len(rows) == 1 and rows[0]["payload"] == {"answer": "yes"}
    else:
        assert continued == before_http
        assert continued.run.status is RunStatus.CANCELLED and continued.hitl_answers == {}
        assert rows == []
    recovered = await recover_queued_graph_runs(
        store=c.durable,
        run_store=c.runs,
        node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
        eligible=lambda run: run.run_id == admitted.run_id,
    )
    assert recovered == (1 if outcome == "answer" else 0)
    final = await c.durable.get(admitted.run_id)
    assert final is not None
    assert final.run.status is (RunStatus.COMPLETED if outcome == "answer" else RunStatus.CANCELLED)
    assert tuple(n for n in final.node_runs if n.node_id.startswith("branch-")) == siblings
    assert tuple(a for a in final.attempts if a.node_run_id in sibling_ids) == sibling_attempts
    assert (
        await recover_queued_graph_runs(
            store=c.durable,
            run_store=c.runs,
            node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
            eligible=lambda run: run.run_id == admitted.run_id,
        )
        == 0
    )
    assert await c.durable.get(admitted.run_id) == final
