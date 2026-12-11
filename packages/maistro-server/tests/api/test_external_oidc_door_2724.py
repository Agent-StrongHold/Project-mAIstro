"""The shipped server composes the real OIDC verifier when configured (#2724).

The certification ledger's remaining wiring gap was that the product's OIDC
producer had no shipped production consumer: startup composed the refusing
verifier unconditionally, so a real OIDC-verified non-member credential could
never reach the external door in production. These nodes pin the closed
composition end to end:

* unconfigured startup keeps the refusing verifier (fail closed, unchanged);
* a deployment that names its issuers composes the shipped verifier
  (``maistro.interactions.oidc``) — no hive-conductor dependency;
* through the shipped HTTP routes, an ID token minted by a provider test
  environment (an in-process OIDC issuer over real loopback HTTP — the
  evidence class the issue scope names) reveals and settles an invite, and a
  token minted for another subject is refused with the same uniform 401;
* on real PostgreSQL (skipped without ``MAISTRO_TEST_PG_DSN``), the same real
  token drives the durable invite store and the canonical settlement
  continuation across pool reconstruction — the verifier here is NOT a
  double.
"""

from __future__ import annotations

import json
import os
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar
from uuid import uuid4

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from jwt.algorithms import RSAAlgorithm
from pydantic import BaseModel

from maistro.config.settings import ExternalOidcProviderSettings, Settings
from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    recover_queued_graph_runs,
    run_durable_graph,
)
from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import pause_until
from maistro.interactions import InteractionInvite, canonical_binding
from maistro.interactions.oidc import OidcExternalPrincipalVerifier, OidcProvider
from maistro.interactions.principal import RefusingExternalPrincipalVerifier
from maistro.persistence import _register_json_codecs
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn, provision_workspace
from maistro_server.api import interactions
from maistro_server.main import _compose_interaction_gateway, _compose_principal_verifier

pytestmark = [pytest.mark.contract("behavioral")]

_PROVIDER = "test-issuer"
_SUBJECT = "external-recipient"
_ATTACKER = "attacker-subject"
_AUDIENCE = "door-client"


class _OidcIssuer:
    """The provider test environment: RSA keys, real-HTTP JWKS, token minting."""

    def __init__(self) -> None:
        self._keys: dict[str, Any] = {}
        self.add_key("issuer-key-1")
        issuer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/jwks.json":
                    body = json.dumps(issuer.jwks()).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.issuer = f"{self.base_url}/realms/test"
        self.jwks_url = f"{self.base_url}/jwks.json"

    def add_key(self, kid: str) -> None:
        self._keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwks(self) -> dict[str, Any]:
        keys = []
        for kid, key in self._keys.items():
            jwk = json.loads(RSAAlgorithm.to_jwk(key.public_key()))
            jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
            keys.append(jwk)
        return {"keys": keys}

    def mint(self, *, subject: str = _SUBJECT, claims: dict[str, Any] | None = None) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": _AUDIENCE,
            "sub": subject,
            "exp": now + 600,
            "iat": now,
        }
        if claims:
            payload.update(claims)
        return pyjwt.encode(
            payload, self._keys["issuer-key-1"], algorithm="RS256", headers={"kid": "issuer-key-1"}
        )

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def issuer() -> Any:
    env = _OidcIssuer()
    yield env
    env.close()


def _real_verifier(issuer: _OidcIssuer, **spec_overrides: Any) -> OidcExternalPrincipalVerifier:
    spec: dict[str, Any] = {
        "provider": _PROVIDER,
        "issuer": issuer.issuer,
        "audience": _AUDIENCE,
        "jwks_url": issuer.jwks_url,
    }
    spec.update(spec_overrides)
    return OidcExternalPrincipalVerifier([OidcProvider(**spec)])


class TestStartupComposition:
    """The composition point: refusing by default, real OIDC when configured."""

    def test_unconfigured_startup_keeps_the_refusing_verifier(self) -> None:
        verifier = _compose_principal_verifier(Settings())
        assert isinstance(verifier, RefusingExternalPrincipalVerifier)

    def test_configured_startup_composes_the_shipped_oidc_verifier(self) -> None:
        settings = Settings(
            external_oidc_providers=[
                ExternalOidcProviderSettings(
                    provider="google", preset="google", client_id="apps-client"
                )
            ]
        )
        verifier = _compose_principal_verifier(settings)
        assert isinstance(verifier, OidcExternalPrincipalVerifier)

    def test_preset_resolution_carries_the_documented_issuer(self) -> None:
        settings = Settings(
            external_oidc_providers=[
                ExternalOidcProviderSettings(
                    provider="google", preset="google", client_id="apps-client"
                )
            ]
        )
        verifier = _compose_principal_verifier(settings)
        assert isinstance(verifier, OidcExternalPrincipalVerifier)
        assert verifier._specs[0].issuer == "https://accounts.google.com"


def _door_app() -> FastAPI:
    app = FastAPI()
    app.include_router(interactions.router, prefix="/v1")
    return app


class TestShippedDoorWithRealOidcVerification:
    """The shipped routes authorize with a real OIDC ID token, nothing else."""

    async def test_real_id_token_reveals_and_settles_through_shipped_routes(
        self, issuer: _OidcIssuer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gateway = _compose_interaction_gateway(None, None)
        monkeypatch.setattr(interactions, "_gateway", gateway)
        monkeypatch.setattr(interactions, "_principal_verifier", _real_verifier(issuer))
        monkeypatch.setattr(interactions, "_assurance_floor", None)
        invite = await gateway._store.create(
            InteractionInvite(
                workspace_id="ws",
                interaction_id=f"run-{uuid4().hex}:ask",
                external_identity=canonical_binding(_PROVIDER, _SUBJECT),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        token = issuer.mint()
        app = _door_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            view = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: token},
            )
            assert view.status_code == 200, view.text
            assert view.json()["interaction_id"] == invite.interaction_id
            assert invite.token not in view.text

            attacker = issuer.mint(subject=_ATTACKER)
            stolen = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: attacker},
            )
            # A verified credential bound to another subject is the wrong_identity
            # vector: the door answers the same 404 an unknown token gets (no
            # existence oracle) — verification succeeded, resolution refused.
            assert stolen.status_code == 404
            assert stolen.json()["detail"] == "Interaction invite not found or not accessible"

            forged = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: f"{token}-tampered"},
            )
            # A credential the verifier cannot verify (tampered, foreign key,
            # wrong issuer/audience, expired) answers the uniform 401.
            assert forged.status_code == 401
            assert forged.json()["detail"] == "Interaction invite not found or not accessible"

            settlement = await client.post(
                "/v1/interactions/external/settle",
                params={"token": invite.token},
                json={"data": {"answer": "yes"}},
                headers={
                    interactions.EXTERNAL_PROOF_HEADER: token,
                    interactions.EXTERNAL_CSRF_HEADER: "1",
                },
            )
            assert settlement.status_code == 201, settlement.text
            replay = await client.post(
                "/v1/interactions/external/settle",
                params={"token": invite.token},
                json={"data": {"answer": "overwrite"}},
                headers={
                    interactions.EXTERNAL_PROOF_HEADER: token,
                    interactions.EXTERNAL_CSRF_HEADER: "1",
                },
            )
            assert replay.status_code == 404

    @pytest.mark.parametrize("subject", [f" {_SUBJECT}", f"{_SUBJECT} "])
    async def test_distinct_signed_subject_cannot_use_a_forwarded_link(
        self, issuer: _OidcIssuer, monkeypatch: pytest.MonkeyPatch, subject: str
    ) -> None:
        gateway = _compose_interaction_gateway(None, None)
        monkeypatch.setattr(interactions, "_gateway", gateway)
        monkeypatch.setattr(interactions, "_principal_verifier", _real_verifier(issuer))
        monkeypatch.setattr(interactions, "_assurance_floor", None)
        invite = await gateway._store.create(
            InteractionInvite(
                workspace_id="ws",
                interaction_id=f"run-{uuid4().hex}:ask",
                external_identity=canonical_binding(_PROVIDER, _SUBJECT),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        # Both tokens are genuinely signed by the trusted issuer; only the
        # subject differs. Never normalize one account into the recipient's.
        app = _door_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {
                interactions.EXTERNAL_PROOF_HEADER: issuer.mint(subject=subject),
                interactions.EXTERNAL_CSRF_HEADER: "1",
            }
            view = await client.get(
                "/v1/interactions/external/view", params={"token": invite.token}, headers=headers
            )
            settlement = await client.post(
                "/v1/interactions/external/settle",
                params={"token": invite.token},
                json={"data": {"answer": "forged"}},
                headers=headers,
            )
            assert view.status_code == settlement.status_code == 404
            assert (
                view.json()
                == settlement.json()
                == {"detail": "Interaction invite not found or not accessible"}
            )
            stored = await gateway._store.get_by_token(invite.token)
            assert stored is not None and stored.uses == 0
            legitimate = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: issuer.mint()},
            )
            assert legitimate.status_code == 200

    async def test_deployment_floor_refuses_real_weak_factor_evidence(
        self, issuer: _OidcIssuer, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A token that verified but lacks step-up evidence answers the 401."""
        gateway = _compose_interaction_gateway(None, None)
        monkeypatch.setattr(interactions, "_gateway", gateway)
        monkeypatch.setattr(interactions, "_principal_verifier", _real_verifier(issuer))
        monkeypatch.setattr(interactions, "_assurance_floor", InteractionAssuranceFloor.STEP_UP)
        invite = await gateway._store.create(
            InteractionInvite(
                workspace_id="ws",
                interaction_id=f"run-{uuid4().hex}:ask",
                external_identity=canonical_binding(_PROVIDER, _SUBJECT),
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
        single_factor = issuer.mint(claims={"amr": ["pwd"]})
        step_up = issuer.mint(claims={"amr": ["pwd", "mfa"]})
        app = _door_app()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            weak = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: single_factor},
            )
            assert weak.status_code == 401
            assert weak.json()["detail"] == "Interaction invite not found or not accessible"
            assert (await gateway._store.get_by_token(invite.token)).uses == 0

            strong = await client.get(
                "/v1/interactions/external/view",
                params={"token": invite.token},
                headers={interactions.EXTERNAL_PROOF_HEADER: step_up},
            )
            assert strong.status_code == 200


class _Input(BaseModel):
    pass


class _Output(BaseModel):
    text: str = "done"


class _Step(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.oidc_door.step"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Input
    output_schema: ClassVar[type[BaseModel]] = _Output

    async def _execute(self, inputs: _Input, ctx: NodeContext) -> _Output:
        return _Output()


class _Question(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.oidc_door.question"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _Input
    output_schema: ClassVar[type[BaseModel]] = _Output

    async def _execute(self, inputs: _Input, ctx: NodeContext) -> _Output:
        answers = (ctx.metadata or {}).get("hitl_answers", {})
        if ctx.node_id in answers:
            return _Output(text="answered")
        pause_until(
            "awaiting_human_answer",
            resume_at=datetime.now(UTC) + timedelta(hours=1),
            metadata={"question": "Ship it?"},
        )


@pytest.fixture
async def pg_pool_factory() -> AsyncIterator[Any]:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            pytest.fail(
                "MAISTRO_REQUIRE_PG_LEGS needs MAISTRO_TEST_PG_DSN for OIDC door PG evidence"
            )
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    import asyncpg

    pools: list[Any] = []

    async def create() -> Any:
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)
        pools.append(pool)
        return pool

    try:
        yield create
    finally:
        for pool in pools:
            await pool.close()


async def test_real_oidc_token_settles_the_canonical_run_on_postgres(
    pg_pool_factory: Any, issuer: _OidcIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Provider token -> shipped HTTP door -> durable store -> graph continuation.

    The verifier is the shipped OIDC implementation against the provider test
    environment — the one dependency the prior certification evidence doubled.
    Pools are reconstructed between phases so every read is committed state.
    """
    a = await pg_pool_factory()
    workspace = f"oidc-door-2724-{uuid4().hex}"
    await provision_workspace(a, workspace)
    root = await PgProjectScopeStore(a).create_root(workspace)
    project = await PgProjectScopeStore(a).create(
        workspace_id=workspace, parent_project_id=root.project_id, name="OIDC door"
    )
    nodes = {"start": _Step(), "ask": _Question()}
    graph = Graph(
        workspace_id=workspace,
        project_id=project.project_id,
        name="external oidc door continuation",
        nodes=[Node(node_id=key, node_type=node.kind) for key, node in nodes.items()],
        edges=[Edge(edge_id="start-ask", from_node="start", to_node="ask")],
        metadata={"entry_node": "start"},
    )
    runs = PgRunStore(a, project_store=PgProjectScopeStore(a))
    durable = CanonicalDurableRunStore(runs, PgGraphContinuationStore(a))
    admitted = await runs.create_run(
        graph, initial_status=RunStatus.QUEUED, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID
    )
    await run_durable_graph(
        graph,
        store=durable,
        run_store=runs,
        run_id=admitted.run_id,
        node_resolver=lambda node_id, _graph: nodes[node_id],
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    parked = await durable.get(admitted.run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED

    gateway = _compose_interaction_gateway(a, durable)
    invite = await gateway._store.create(
        InteractionInvite(
            workspace_id=workspace,
            interaction_id=f"{admitted.run_id}:ask",
            external_identity=canonical_binding(_PROVIDER, _SUBJECT),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )

    # Reconstruct: the second pool must resolve the invite from committed rows
    # and the real verifier must vouch the minted token for it.
    await a.close()
    b = await pg_pool_factory()
    runs_b = PgRunStore(b, project_store=PgProjectScopeStore(b))
    durable_b = CanonicalDurableRunStore(runs_b, PgGraphContinuationStore(b))
    gateway_b = _compose_interaction_gateway(b, durable_b)
    monkeypatch.setattr(interactions, "_gateway", gateway_b)
    monkeypatch.setattr(interactions, "_principal_verifier", _real_verifier(issuer))
    monkeypatch.setattr(interactions, "_assurance_floor", None)

    token = issuer.mint(claims={"email": "recipient@example.test", "email_verified": True})
    app = _door_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        settlement = await client.post(
            "/v1/interactions/external/settle",
            params={"token": invite.token},
            json={"data": {"answer": "yes"}},
            headers={
                interactions.EXTERNAL_PROOF_HEADER: token,
                interactions.EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert settlement.status_code == 201, settlement.text

    queued = await durable_b.get(admitted.run_id)
    assert queued is not None and queued.run.status is RunStatus.QUEUED
    assert queued.hitl_answers["ask"]["answer"] == "yes"

    # A third independently pooled reader continues the same canonical Run.
    await b.close()
    c = await pg_pool_factory()
    runs_c = PgRunStore(c, project_store=PgProjectScopeStore(c))
    durable_c = CanonicalDurableRunStore(runs_c, PgGraphContinuationStore(c))
    recovered = await recover_queued_graph_runs(
        store=durable_c,
        run_store=runs_c,
        node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
        eligible=lambda run: run.run_id == admitted.run_id,
    )
    assert recovered == 1
    final = await durable_c.get(admitted.run_id)
    assert final is not None and final.run.status is RunStatus.COMPLETED
    answer_nodes = tuple(n for n in final.node_runs if n.node_id == "ask")
    assert len(answer_nodes) == 1 and answer_nodes[0].status is RunStatus.COMPLETED
