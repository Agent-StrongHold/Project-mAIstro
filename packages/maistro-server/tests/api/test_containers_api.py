"""Host container administration on maistro-server (H-50)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from maistro.identity import Principal
from maistro_server.api import containers
from maistro_server.api.auth import verify_api_key

pytestmark = pytest.mark.contract("behavioral")


class FakeRuntime:
    """In-memory Docker stand-in. Records the ids the door actually sent."""

    def __init__(self) -> None:
        self.present = True
        self.seen: list[tuple[str, str]] = []
        self.rows = [
            {
                "Id": "abc123def4567890",
                "Names": ["/web"],
                "Image": "nginx:latest",
                "State": "running",
                "Created": 0,
                "Ports": [{"PrivatePort": 80, "PublicPort": 8080}],
                "Labels": {"role": "web"},
            }
        ]
        self.inspect_row = {
            "Id": "abc123def4567890",
            "Name": "/web",
            "Image": "nginx:latest",
            "Created": "2024-01-01T00:00:00Z",
            "State": {"Status": "running", "StartedAt": "2024-06-01T12:00:00Z"},
            "Config": {"Image": "nginx:latest", "Labels": {"role": "web"}},
            "NetworkSettings": {
                "Ports": {"80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}]}
            },
        }
        self.log_text = "ready\n"
        self.fail: Exception | None = None

    def socket_present(self) -> bool:
        return self.present

    def _touch(self, action: str, container_id: str = "") -> None:
        self.seen.append((action, container_id))
        if self.fail is not None:
            raise self.fail

    def list_containers(self) -> list[dict[str, Any]]:
        self._touch("list")
        return list(self.rows)

    def inspect(self, container_id: str) -> dict[str, Any]:
        self._touch("inspect", container_id)
        return dict(self.inspect_row)

    def stats(self, container_id: str) -> dict[str, Any]:
        self._touch("stats", container_id)
        return {}

    def read_logs(self, container_id: str, tail: int) -> str:
        self._touch("logs", container_id)
        self.last_tail = tail
        return self.log_text

    def start(self, container_id: str) -> None:
        self._touch("start", container_id)

    def stop(self, container_id: str) -> None:
        self._touch("stop", container_id)

    def restart(self, container_id: str) -> None:
        self._touch("restart", container_id)

    def delete(self, container_id: str) -> None:
        self._touch("delete", container_id)


def _client(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def api() -> AsyncIterator[tuple[httpx.AsyncClient, FakeRuntime]]:
    runtime = FakeRuntime()
    app = FastAPI()
    app.include_router(containers.router, prefix="/v1")
    containers.configure_container_door(runtime)

    def login(*roles: str) -> None:
        app.dependency_overrides[verify_api_key] = lambda: Principal(
            user_id="admin", roles=frozenset(roles or ("admin", "user"))
        )

    async with _client(app) as http:
        http.login = login  # type: ignore[attr-defined]
        login("admin", "user")
        yield http, runtime
    containers.configure_container_door(None)


async def test_admin_can_list_inspect_control_and_read_logs(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    listed = await http.get("/v1/containers")
    assert listed.status_code == 200
    assert listed.json()[0]["name"] == "web"
    assert listed.json()[0]["ports"][0]["host"] == 8080
    detail = await http.get("/v1/containers/web")
    assert detail.status_code == 200
    assert detail.json()["status"] == "running"
    assert detail.json()["ports"] == [{"container": 80, "host": 8080}]
    assert (await http.post("/v1/containers/web/start")).json()["status"] == "started"
    assert (await http.post("/v1/containers/web/stop")).json()["status"] == "stopped"
    assert (await http.post("/v1/containers/web/restart")).json()["status"] == "restarted"
    logs = await http.get("/v1/containers/web/logs", params={"tail": 50_000})
    assert logs.json()["logs"] == "ready\n"
    assert runtime.last_tail == 10_000
    deleted = await http.delete("/v1/containers/web")
    assert deleted.status_code == 204
    assert ("delete", "web") in runtime.seen


async def test_non_admin_and_missing_auth_are_refused(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    http.login("user")  # type: ignore[attr-defined]
    denied = await http.get("/v1/containers")
    assert denied.status_code == 403
    assert runtime.seen == []
    app = FastAPI()
    app.include_router(containers.router, prefix="/v1")
    containers.configure_container_door(runtime)
    app.dependency_overrides[verify_api_key] = lambda: None
    async with _client(app) as anonymous:
        missing = await anonymous.post("/v1/containers/web/start")
    assert missing.status_code == 401
    assert runtime.seen == []


async def test_invalid_container_id_never_reaches_the_runtime(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    refused = await http.get("/v1/containers/web%3Fall=true")
    assert refused.status_code == 400
    assert runtime.seen == []


async def test_missing_socket_lists_empty_and_refuses_control(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    runtime.present = False
    listed = await http.get("/v1/containers")
    assert listed.status_code == 200
    assert listed.json() == []
    stopped = await http.post("/v1/containers/web/stop")
    assert stopped.status_code == 503
    assert runtime.seen == []


async def test_build_and_suggest_stay_unimplemented(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    built = await http.post(
        "/v1/containers/build",
        json={"name": "web", "dockerfile": "FROM scratch"},
    )
    suggested = await http.post("/v1/containers/suggest", json={"description": "a web server"})
    assert built.status_code == 501
    assert suggested.status_code == 501
    assert "no build was started" in built.json()["detail"]
    assert runtime.seen == []


async def test_daemon_failure_is_unavailable(
    api: tuple[httpx.AsyncClient, FakeRuntime],
) -> None:
    http, runtime = api
    runtime.fail = containers.DockerSocketError(500)
    listed = await http.get("/v1/containers")
    assert listed.status_code == 503
    runtime.fail = containers.DockerSocketError(404)
    missing = await http.get("/v1/containers/web")
    assert missing.status_code == 404


def test_log_decoder_strips_docker_stream_headers() -> None:
    payload = b"\x01\x00\x00\x00\x00\x00\x00\x05hello"
    assert containers._decode_logs(payload) == "hello"
    assert containers._decode_logs(b"plain") == "plain"


def test_unix_connection_does_not_follow_redirects() -> None:
    connection = containers._UnixHTTPConnection("/tmp/docker.sock")
    assert connection.timeout == containers._DOCKER_TIMEOUT_S
    connection.close()
    stopping = containers._UnixHTTPConnection(
        "/tmp/docker.sock", timeout=containers._DOCKER_STOP_TIMEOUT_S
    )
    assert stopping.timeout == containers._DOCKER_STOP_TIMEOUT_S
    stopping.close()


def test_docker_socket_runtime_lists_and_controls_over_the_unix_socket(tmp_path: Path) -> None:
    import json
    import threading
    from http.server import BaseHTTPRequestHandler
    from socketserver import ThreadingMixIn, UnixStreamServer

    socket_path = str(tmp_path / "docker.sock")
    seen: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def _send(self, code: int, body: bytes = b"") -> None:
            self.send_response(code)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            seen.append(self.path)
            if self.path.startswith("/containers/json"):
                payload = [
                    {
                        "Id": "abc123def456",
                        "Names": ["/web"],
                        "Image": "nginx",
                        "State": "running",
                        "Created": 0,
                    }
                ]
                self._send(200, json.dumps(payload).encode())
                return
            if self.path.endswith("/json"):
                payload = {
                    "Id": "abc123def456",
                    "Name": "/web",
                    "Created": "2024-01-01T00:00:00Z",
                    "State": {"Status": "exited", "StartedAt": "0001-01-01T00:00:00Z"},
                    "Config": {"Image": "nginx", "Labels": {"role": "web"}},
                }
                self._send(200, json.dumps(payload).encode())
                return
            if "/stats" in self.path:
                self._send(200, b"{}")
                return
            if "/logs" in self.path:
                self._send(200, b"\x01\x00\x00\x00\x00\x00\x00\x05hello")
                return
            self._send(404)

        def do_POST(self) -> None:
            seen.append(self.path)
            self._send(204)

        def do_DELETE(self) -> None:
            seen.append(self.path)
            self._send(204)

    class Server(ThreadingMixIn, UnixStreamServer):
        daemon_threads = True

    server = Server(socket_path, Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = containers.DockerSocketRuntime(socket_path)
        assert runtime.socket_present() is True
        assert runtime.list_containers()[0]["Names"] == ["/web"]
        assert runtime.inspect("web")["Name"] == "/web"
        assert runtime.stats("web") == {}
        assert runtime.read_logs("web", 20) == "hello"
        runtime.start("web")
        runtime.stop("web")
        runtime.restart("web")
        runtime.delete("web")
        assert any(path.startswith("/containers/web/start") for path in seen)
    finally:
        server.shutdown()
        server.server_close()


def test_docker_socket_runtime_refuses_bad_engine_payloads(tmp_path: Path) -> None:
    import threading
    from http.server import BaseHTTPRequestHandler
    from socketserver import ThreadingMixIn, UnixStreamServer

    socket_path = str(tmp_path / "docker.sock")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:
            del format, args

        def do_GET(self) -> None:
            if self.path.startswith("/containers/json"):
                body = b'{"not": "a list"}'
                self.send_response(200)
            elif self.path.endswith("/json"):
                body = b"[]"
                self.send_response(200)
            elif "/stats" in self.path:
                body = b"not-json"
                self.send_response(200)
            elif self.path == "/empty":
                body = b""
                self.send_response(200)
            else:
                body = b"nope"
                self.send_response(500)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Server(ThreadingMixIn, UnixStreamServer):
        daemon_threads = True

    server = Server(socket_path, Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        runtime = containers.DockerSocketRuntime(socket_path)
        try:
            runtime.list_containers()
            raise AssertionError("list accepted a non-list payload")
        except containers.DockerSocketError as exc:
            assert exc.status_code == 502
        try:
            runtime.inspect("web")
            raise AssertionError("inspect accepted a non-object payload")
        except containers.DockerSocketError as exc:
            assert exc.status_code == 502
        assert runtime.stats("web") == {}
        assert runtime._json("GET", "/empty") is None
        try:
            runtime._request("GET", "/missing")
            raise AssertionError("a 500 response was accepted")
        except containers.DockerSocketError as exc:
            assert exc.status_code == 500
    finally:
        server.shutdown()
        server.server_close()


def test_missing_docker_socket_is_absent(tmp_path: Path) -> None:
    runtime = containers.DockerSocketRuntime(str(tmp_path / "missing.sock"))
    assert runtime.socket_present() is False


def test_container_mapping_reads_inspect_and_stats_shapes() -> None:
    view = containers._map_container(
        {
            "Id": "abc123def4567890",
            "Name": "/web",
            "Created": "not-a-date",
            "State": {"Status": "restarting", "StartedAt": "2024-06-01T12:00:00Z"},
            "Config": {"Image": "nginx", "Labels": {"role": "web"}},
            "Ports": [{"PrivatePort": 80}, "skip"],
        },
        {
            "cpu_stats": {
                "cpu_usage": {"total_usage": 30},
                "system_cpu_usage": 200,
            },
            "precpu_stats": {
                "cpu_usage": {"total_usage": 10},
                "system_cpu_usage": 100,
            },
            "memory_stats": {"usage": 2 * 1024 * 1024, "limit": 4 * 1024 * 1024},
            "networks": {"eth0": {"rx_bytes": 1024 * 1024, "tx_bytes": 0}},
        },
    )
    assert view.name == "web"
    assert view.status == "restarting"
    assert view.cpu_usage == 20.0
    assert view.memory_usage_mb == 2.0
    assert view.network_rx_mb == 1.0
    assert view.labels == {"role": "web"}
    projected = view.as_response()
    assert projected["ports"] == [{"container": 80}]
    assert projected["memory_limit_mb"] == 4.0
    inspected = containers._map_container(
        {
            "Id": "abc123def4567890",
            "Name": "/web",
            "Created": 0,
            "State": {"Status": "running"},
            "NetworkSettings": {
                "Ports": {
                    "80/tcp": [{"HostIp": "0.0.0.0", "HostPort": "8080"}],
                    "443/tcp": None,
                    "bad": [{"HostPort": "noport"}],
                    "skip": "no",
                }
            },
        }
    )
    assert inspected.as_response()["ports"] == [
        {"container": 80, "host": 8080},
        {"container": 443},
        {"container": "bad", "host": "noport"},
        {"container": "skip"},
    ]


def test_container_mapping_covers_stopped_and_malformed_stats() -> None:
    view = containers._map_container(
        {
            "Id": "abc123def4567890",
            "Names": [],
            "State": "exited",
            "Created": "not-a-date",
            "StartedAt": "also-bad",
        },
        {
            "cpu_stats": "bad",
            "precpu_stats": {},
            "memory_stats": "bad",
            "networks": "bad",
        },
    )
    assert view.status == "stopped"
    assert view.image == ""
    assert view.labels == {}
    assert view.cpu_usage == 0.0
    assert view.started_at is None
    idle = containers._map_container(
        {"Id": "abc123def456", "Name": "/web", "Image": "nginx", "Created": 0},
        {
            "cpu_stats": {"cpu_usage": "bad"},
            "precpu_stats": {"cpu_usage": {}},
            "memory_stats": {"usage": 0, "limit": 0},
            "networks": {"eth0": "skip", "eth1": {"rx_bytes": 0, "tx_bytes": 2 * 1024 * 1024}},
        },
    )
    assert idle.cpu_usage == 0.0
    assert idle.network_tx_mb == 2.0
    stalled = containers._cpu_percent(
        {
            "cpu_stats": {"cpu_usage": {"total_usage": 10}, "system_cpu_usage": 100},
            "precpu_stats": {"cpu_usage": {"total_usage": 10}, "system_cpu_usage": 100},
        }
    )
    assert stalled == 0.0


def test_log_decoder_keeps_a_truncated_docker_frame() -> None:
    assert containers._decode_logs(b"\x01\x00\x00\x00") == "\x01\x00\x00\x00"
