"""Real process restart, not pool reconstruction (#2724 AC1).

The certification ledger's recorded limit for the shipped-path restart vector
was that pool reconstruction "is not a full process restart": the durable
evidence reconstructed asyncpg pools inside the test process while the OS
process that served the door never died. This node drives the shipped
composition through an actual process lifecycle:

* server A — a real uvicorn subprocess over ``maistro_server.main.app`` with a
  real PostgreSQL spine and the shipped OIDC verifier composed from
  ``EXTERNAL_OIDC_PROVIDERS`` — reveals an outstanding invite over real HTTP;
* SIGKILL: no graceful shutdown, no pool disposal, in-process state gone;
* server B — a fresh subprocess against the same database — settles the same
  invite with a freshly minted ID token and refuses the replay with the
  uniform 404;
* the ordinary operator recovery tick (``recover_queued_graph_runs``) resumes
  the canonical Run to ``COMPLETED``, read from an independently pooled store.

The verifier inside both server processes is the shipped one — it fetches the
loopback issuer's JWKS over real HTTP; nothing here is a double. This remains
a provider test environment, not deployed Entra/Google UAT (AC4), and the
recovery tick is deliberately driven by the test the way ADR-019 requires an
operator to drive it: the server never starts scheduled work on its own.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar
from uuid import uuid4

import httpx
import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import BaseModel

from maistro.graph import Edge, Graph, Node
from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    recover_queued_graph_runs,
    run_durable_graph,
)
from maistro.graph.durable_runs.pg_continuation import PgGraphContinuationStore
from maistro.graph.nodes import BaseNode, NodeContext
from maistro.graph.nodes.base import pause_until
from maistro.interactions import InteractionInvite, canonical_binding
from maistro.persistence import _register_json_codecs
from maistro.projects.pg_scope_store import PgProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.pg_store import PgRunStore
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
from maistro.testing.postgres import postgres_dsn, provision_workspace
from maistro_server.api import interactions
from maistro_server.main import _compose_interaction_gateway

pytestmark = [pytest.mark.contract("behavioral")]

_PROVIDER = "test-issuer"
_SUBJECT = "external-recipient"
_AUDIENCE = "door-client"
_RESTART_WAIT_READY_S = 90.0

_REPO_ROOT = Path(__file__).resolve().parents[4]

_SERVER_MAIN = """
import asyncio, uvicorn
from maistro_server.main import app

config = uvicorn.Config(app, host="127.0.0.1", port={port}, log_level="warning")
asyncio.run(uvicorn.Server(config).serve())
"""


class _OidcIssuer:
    """The provider test environment: RSA keys, real-HTTP JWKS, token minting."""

    def __init__(self) -> None:
        self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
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

            def log_message(self, *args: Any) -> None:  # silence the test run
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.issuer = f"{self.base_url}/realms/test"
        self.jwks_url = f"{self.base_url}/jwks.json"

    def jwks(self) -> dict[str, Any]:
        jwk = json.loads(RSAAlgorithm.to_jwk(self._key.public_key()))
        jwk.update({"kid": "restart-key-1", "alg": "RS256", "use": "sig"})
        return {"keys": [jwk]}

    def mint(self, *, subject: str = _SUBJECT, claims: dict[str, Any] | None = None) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": _AUDIENCE,
            "sub": subject,
            "exp": now + 600,
            "iat": now,
            "email": f"{subject}@issuer.test",
            "email_verified": True,
        }
        if claims:
            payload.update(claims)
        return pyjwt.encode(payload, self._key, algorithm="RS256", headers={"kid": "restart-key-1"})

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def issuer() -> Any:
    env = _OidcIssuer()
    yield env
    env.close()


class _Input(BaseModel):
    pass


class _Output(BaseModel):
    text: str = "done"


class _Step(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.process_restart.step"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _Input
    output_schema: ClassVar[type[BaseModel]] = _Output

    async def _execute(self, inputs: _Input, ctx: NodeContext) -> _Output:
        return _Output()


class _Question(BaseNode[_Input, _Output]):
    kind: ClassVar[str] = "test.process_restart.question"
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


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _port_open(port: int, timeout_s: float = 0.5) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout_s)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def _server_env(dsn: str, issuer: _OidcIssuer) -> dict[str, str]:
    """Env for a server subprocess: real PostgreSQL spine, shipped OIDC verifier."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("DB_") and key not in ("DATABASE_URL", "API_KEYS", "ROUTER_API_KEY")
    }
    env["PYTHONPATH"] = os.pathsep.join(
        (
            str(_REPO_ROOT / "packages" / "maistro-core" / "src"),
            str(_REPO_ROOT / "packages" / "maistro-server" / "src"),
            env.get("PYTHONPATH", ""),
        )
    )
    env.update(
        {
            "DATABASE_URL": dsn,
            "EXTERNAL_OIDC_PROVIDERS": json.dumps(
                [
                    {
                        "provider": _PROVIDER,
                        "issuer": issuer.issuer,
                        "audience": _AUDIENCE,
                        "jwks_url": issuer.jwks_url,
                        "require_email_verified": True,
                    }
                ]
            ),
            "ROUTER_API_KEY": "restart-test-router-key",
            # Startup validates API_KEY identities even when auth is disabled.
            "API_KEYS": '["restart-test:restart-test-api-key"]',
            "REQUIRE_AUTH": "false",
            "DEBUG": "false",
        }
    )
    return env


def _spawn(port: int, env: dict[str, str]) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(_SERVER_MAIN).format(port=port)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
    )


def _wait_ready(proc: subprocess.Popen[str], port: int, timeout_s: float) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            output = proc.stdout.read() if proc.stdout else ""  # type: ignore[union-attr]
            raise AssertionError(f"server process died during startup:\n{output[-4000:]}")
        if _port_open(port):
            return
        time.sleep(0.2)
    proc.kill()
    proc.wait()
    raise AssertionError(f"server on port {port} never became ready")


@pytest.fixture
async def pg_pool_factory() -> AsyncIterator[Any]:
    dsn = postgres_dsn()
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            pytest.fail("MAISTRO_REQUIRE_PG_LEGS needs MAISTRO_TEST_PG_DSN for restart evidence")
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")

    import asyncpg

    pools: list[Any] = []

    async def create() -> Any:
        pool = await asyncpg.create_pool(dsn, min_size=1, max_size=4, init=_register_json_codecs)
        pools.append(pool)
        return pool

    yield create, dsn

    for pool in pools:
        await pool.close()


async def test_real_process_restart_settles_outstanding_invite(
    pg_pool_factory: Any, issuer: _OidcIssuer
) -> None:
    """SIGKILL the door process; a fresh process settles and the Run completes."""
    create_pool, dsn = pg_pool_factory
    pool = await create_pool()
    runs = PgRunStore(pool, project_store=PgProjectScopeStore(pool))
    durable = CanonicalDurableRunStore(runs, PgGraphContinuationStore(pool))
    workspace = f"restart-2724-{uuid4().hex}"
    await provision_workspace(pool, workspace)
    projects = PgProjectScopeStore(pool)
    root = await projects.create_root(workspace)
    project = await projects.create(
        workspace_id=workspace, parent_project_id=root.project_id, name="Restart vector"
    )
    nodes = {"start": _Step(), "ask": _Question()}
    graph = Graph(
        workspace_id=workspace,
        project_id=project.project_id,
        name="external human across a real process death",
        nodes=[Node(node_id=key, node_type=node.kind) for key, node in nodes.items()],
        edges=[Edge(edge_id="start-ask", from_node="start", to_node="ask")],
        metadata={"entry_node": "start"},
    )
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
    gateway = _compose_interaction_gateway(pool, durable)
    invite = await gateway._store.create(
        InteractionInvite(
            workspace_id=workspace,
            interaction_id=f"{admitted.run_id}:ask",
            external_identity=canonical_binding(_PROVIDER, _SUBJECT),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
    )
    parked = await durable.get(admitted.run_id)
    assert parked is not None and parked.run.status is RunStatus.PAUSED
    assert parked.graph_state.active_node_ids == ("ask",)

    # Server A: the shipped composition serves the door; the recipient reveals
    # the outstanding invite through a real HTTP socket, verified by the
    # shipped OIDC verifier fetching the issuer's JWKS over real HTTP.
    env = _server_env(dsn, issuer)
    port_a = _free_port()
    server_a = _spawn(port_a, env)
    try:
        _wait_ready(server_a, port_a, _RESTART_WAIT_READY_S)
        headers = {interactions.EXTERNAL_PROOF_HEADER: issuer.mint()}
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port_a}") as client:
            view = await client.get(
                "/v1/interactions/external/view", params={"token": invite.token}, headers=headers
            )
            assert view.status_code == 200, view.text
            assert view.json()["interaction_id"] == invite.interaction_id
            assert invite.token not in view.text
    finally:
        # Real process death: SIGKILL, not SIGTERM — no graceful shutdown, no
        # pool disposal. Whatever the door knew only in memory is gone now.
        server_a.kill()
        server_a.wait(timeout=30)

    # The invite survives as committed rows: server B — a brand new OS process
    # — composes the same durable store and resolves the same token.
    port_b = _free_port()
    server_b = _spawn(port_b, env)
    try:
        _wait_ready(server_b, port_b, _RESTART_WAIT_READY_S)
        settle_headers = {
            interactions.EXTERNAL_PROOF_HEADER: issuer.mint(),  # fresh token, same binding
            interactions.EXTERNAL_CSRF_HEADER: "1",
        }
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port_b}") as client:
            settle = await client.post(
                "/v1/interactions/external/settle",
                params={"token": invite.token},
                json={"data": {"answer": "yes"}},
                headers=settle_headers,
            )
            assert settle.status_code == 201, settle.text
            assert invite.token not in settle.text
            replay = await client.post(
                "/v1/interactions/external/settle",
                params={"token": invite.token},
                json={"data": {"answer": "overwrite"}},
                headers=settle_headers,
            )
            assert replay.status_code == 404, replay.text
    finally:
        server_b.kill()
        server_b.wait(timeout=30)

    # The one-use budget and the settlement audit row are committed facts.
    assert (
        await pool.fetchval(
            "SELECT uses FROM interaction_invites WHERE invite_id=$1", invite.invite_id
        )
        == 1
    )
    rows = await pool.fetch(
        "SELECT payload FROM interaction_settlements WHERE invite_id=$1", invite.invite_id
    )
    assert len(rows) == 1 and rows[0]["payload"] == {"answer": "yes"}

    # The ordinary operator recovery tick (ADR-019: never self-started) reads
    # the queued Run and carries it to COMPLETED; a second tick is a no-op.
    recovered = await recover_queued_graph_runs(
        store=durable,
        run_store=runs,
        node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
        eligible=lambda run: run.run_id == admitted.run_id,
    )
    assert recovered == 1
    final = await durable.get(admitted.run_id)
    assert final is not None
    assert final.run.status is RunStatus.COMPLETED
    assert final.hitl_answers["ask"]["answer"] == "yes"
    assert (
        await recover_queued_graph_runs(
            store=durable,
            run_store=runs,
            node_resolver_factory=lambda _run: lambda node_id, _graph: nodes[node_id],
            eligible=lambda run: run.run_id == admitted.run_id,
        )
        == 0
    )
