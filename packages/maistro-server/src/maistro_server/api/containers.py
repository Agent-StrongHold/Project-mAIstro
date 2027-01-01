"""Host container administration on maistro-server (H-50).

Only a deployment administrator may list, inspect, start, stop, restart,
delete, or read logs. Container ids are validated before they reach the
Docker socket. A missing socket lists nothing and refuses every other call.
Image build and Dockerfile suggestion stay unimplemented and answer 501.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import os
import re
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Protocol

from fastapi import APIRouter, HTTPException, status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

router = APIRouter(prefix="/containers", tags=["containers"])

__all__ = [
    "build_managed_container",
    "configure_container_door",
    "delete_managed_container",
    "get_managed_container",
    "get_managed_container_logs",
    "list_managed_containers",
    "restart_managed_container",
    "router",
    "start_managed_container",
    "stop_managed_container",
    "suggest_managed_dockerfile",
]

_CONTAINER_ID_RE = re.compile(r"\A[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}\Z")
_DOCKER_TIMEOUT_S = 10.0
_DOCKER_STOP_TIMEOUT_S = 60.0
_MAX_LOG_TAIL = 10_000
_RUNTIME: ContainerRuntime | None = None


class ContainerRuntime(Protocol):
    """Host container operations the door can call."""

    def socket_present(self) -> bool:
        """Return whether the Docker socket exists."""
        ...

    def list_containers(self) -> list[dict[str, Any]]:
        """Return every host container the daemon reports."""
        ...

    def inspect(self, container_id: str) -> dict[str, Any]:
        """Return the daemon inspect document for one container."""
        ...

    def stats(self, container_id: str) -> dict[str, Any]:
        """Return one stats sample, or an empty mapping when stats fail."""
        ...

    def read_logs(self, container_id: str, tail: int) -> str:
        """Return a bounded log tail for one container."""
        ...

    def start(self, container_id: str) -> None:
        """Start one container."""
        ...

    def stop(self, container_id: str) -> None:
        """Stop one container."""
        ...

    def restart(self, container_id: str) -> None:
        """Restart one container."""
        ...

    def delete(self, container_id: str) -> None:
        """Delete one container."""
        ...


class ContainerView(BaseModel):
    """One host container. Secret labels are not a separate field."""

    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)

    id: str
    name: str
    image: str
    status: str
    published_ports: list[dict[str, Any]] = Field(default_factory=list, serialization_alias="ports")
    cpu_usage: float = 0.0
    memory_usage_mb: float = 0.0
    memory_limit_mb: float = 0.0
    network_rx_mb: float = 0.0
    network_tx_mb: float = 0.0
    created_at: datetime
    started_at: datetime | None = None
    labels: dict[str, str] = Field(default_factory=dict)

    def as_response(self) -> dict[str, Any]:
        """Project the mapped counters into the JSON body."""
        return {
            "id": self.id,
            "name": self.name,
            "image": self.image,
            "status": self.status,
            "ports": self.published_ports,
            "cpu_usage": self.cpu_usage,
            "memory_usage_mb": self.memory_usage_mb,
            "memory_limit_mb": self.memory_limit_mb,
            "network_rx_mb": self.network_rx_mb,
            "network_tx_mb": self.network_tx_mb,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "labels": self.labels,
        }


class BuildBody(BaseModel):
    """A build request. The door does not start a build."""

    model_config = ConfigDict(extra="forbid")

    name: str
    dockerfile: str


class SuggestBody(BaseModel):
    """A suggestion request. The door does not generate a Dockerfile."""

    model_config = ConfigDict(extra="forbid")

    description: str


class DockerSocketError(Exception):
    """The Docker socket answered with a failure status."""

    def __init__(self, status_code: int) -> None:
        """Record the daemon status that the door maps to HTTP."""
        super().__init__(status_code)
        self.status_code = status_code


class _UnixHTTPConnection(http.client.HTTPConnection):
    """HTTP over the Docker Unix socket. Redirects are not followed."""

    def __init__(self, path: str, timeout: float = _DOCKER_TIMEOUT_S) -> None:
        """Bind the Unix socket path. The HTTP host name is unused."""
        # The hostname is a placeholder for the Unix-socket transport. It is
        # not a TCP dial.
        super().__init__("localhost", timeout=timeout)  # DevSkim: ignore DS162092 until 2027-12-31
        self._unix_path = path

    def connect(self) -> None:
        """Open the Unix socket instead of a TCP connection."""
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._unix_path)
        self.sock = sock


class DockerSocketRuntime:
    """Talk to the local Docker Engine API over ``DOCKER_SOCKET``."""

    def __init__(self, socket_path: str | None = None) -> None:
        """Use ``socket_path``, else ``DOCKER_SOCKET``, else the default socket."""
        # Trusted administrator container management, not sandbox code.
        # nosemgrep: maistro-mounted-docker-socket -- trusted admin container management, not sandbox code
        self._socket_path = socket_path or os.environ.get("DOCKER_SOCKET", "/var/run/docker.sock")

    def socket_present(self) -> bool:
        """Return whether the configured socket path exists."""
        return os.path.exists(self._socket_path)

    def list_containers(self) -> list[dict[str, Any]]:
        """List containers, including stopped ones."""
        payload = self._json("GET", "/containers/json?all=true")
        if not isinstance(payload, list):
            raise DockerSocketError(502)
        return [row for row in payload if isinstance(row, dict)]

    def inspect(self, container_id: str) -> dict[str, Any]:
        """Inspect one validated container id."""
        payload = self._json("GET", f"/containers/{container_id}/json")
        if not isinstance(payload, dict):
            raise DockerSocketError(502)
        return payload

    def stats(self, container_id: str) -> dict[str, Any]:
        """Read one stats sample. A failed sample returns an empty mapping."""
        try:
            payload = self._json("GET", f"/containers/{container_id}/stats?stream=false")
        except (DockerSocketError, OSError, TimeoutError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def read_logs(self, container_id: str, tail: int) -> str:
        """Read stdout and stderr for the requested tail."""
        raw = self._request(
            "GET",
            f"/containers/{container_id}/logs?stdout=true&stderr=true&tail={tail}",
        )
        return _decode_logs(raw)

    def start(self, container_id: str) -> None:
        """Start the container. Already-started answers count as success."""
        self._request("POST", f"/containers/{container_id}/start", ok={204, 304})

    def stop(self, container_id: str) -> None:
        """Stop the container, waiting out the shutdown grace."""
        self._request(
            "POST",
            f"/containers/{container_id}/stop",
            ok={204, 304},
            timeout=_DOCKER_STOP_TIMEOUT_S,
        )

    def restart(self, container_id: str) -> None:
        """Restart the container, waiting out the shutdown grace."""
        self._request(
            "POST",
            f"/containers/{container_id}/restart",
            ok={204},
            timeout=_DOCKER_STOP_TIMEOUT_S,
        )

    def delete(self, container_id: str) -> None:
        """Force-delete the container."""
        self._request("DELETE", f"/containers/{container_id}?force=true", ok={204})

    def _json(self, method: str, path: str) -> Any:
        """Decode a JSON daemon response."""
        raw = self._request(method, path)
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DockerSocketError(502) from exc

    def _request(
        self,
        method: str,
        path: str,
        ok: set[int] | None = None,
        timeout: float = _DOCKER_TIMEOUT_S,
    ) -> bytes:
        """Call the daemon and refuse any status outside ``ok``."""
        accepted = ok or {200}
        connection = _UnixHTTPConnection(self._socket_path, timeout=timeout)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            body = response.read()
        finally:
            connection.close()
        if response.status not in accepted:
            raise DockerSocketError(response.status)
        return body


def configure_container_door(runtime: ContainerRuntime | None) -> None:
    """Bind a runtime for tests. ``None`` restores the Docker socket."""
    global _RUNTIME
    _RUNTIME = runtime


def _runtime() -> ContainerRuntime:
    """Return the test runtime, or the Docker socket runtime."""
    return _RUNTIME if _RUNTIME is not None else DockerSocketRuntime()


def _require_admin(auth: Principal | None) -> Principal:
    """Refuse a missing principal and any caller who is not an administrator."""
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    if not auth.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required for container administration",
        )
    return auth


def _validate_container_id(container_id: str) -> str:
    """Return a container id that is safe to place in a daemon URL."""
    if not _CONTAINER_ID_RE.match(container_id):
        raise HTTPException(status_code=400, detail="Invalid container id")
    return container_id


def _require_socket(runtime: ContainerRuntime) -> None:
    """Refuse the call when the Docker socket is absent."""
    if not runtime.socket_present():
        raise HTTPException(status_code=503, detail="Docker socket not available")


def _parse_created(raw: dict[str, Any]) -> datetime:
    """Parse the daemon creation time, or use the current time."""
    created = raw.get("Created", "")
    if isinstance(created, (int, float)):
        return datetime.fromtimestamp(created, UTC)
    if isinstance(created, str) and created:
        try:
            return datetime.fromisoformat(created.replace("Z", "+00:00"))
        except ValueError:
            pass
    return datetime.now(UTC)


def _parse_started_at(raw: dict[str, Any]) -> datetime | None:
    """Parse the start time, or return None when the container never started."""
    state = raw.get("State")
    value = state.get("StartedAt") if isinstance(state, dict) else raw.get("StartedAt")
    if not isinstance(value, str) or not value or value == "0001-01-01T00:00:00Z":
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _list_port_rows(listed: list[Any]) -> list[dict[str, Any]]:
    """Map the list endpoint's top-level ``Ports`` array."""
    published: list[dict[str, Any]] = []
    for item in listed:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {"container": item.get("PrivatePort")}
        if item.get("PublicPort") is not None:
            entry["host"] = item["PublicPort"]
        published.append(entry)
    return published


def _inspect_port_rows(bindings: dict[str, Any]) -> list[dict[str, Any]]:
    """Map inspect ``NetworkSettings.Ports`` bindings."""
    published: list[dict[str, Any]] = []
    for key, hosts in bindings.items():
        private = str(key).split("/", 1)[0]
        try:
            container_port: int | str = int(private)
        except ValueError:
            container_port = private
        if not isinstance(hosts, list) or not hosts:
            published.append({"container": container_port})
            continue
        for host in hosts:
            entry: dict[str, Any] = {"container": container_port}
            if isinstance(host, dict) and host.get("HostPort") not in (None, ""):
                try:
                    entry["host"] = int(str(host["HostPort"]))
                except ValueError:
                    entry["host"] = host["HostPort"]
            published.append(entry)
    return published


def _published_port_rows(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Return published ports from either the list shape or the inspect shape."""
    listed = raw.get("Ports")
    if isinstance(listed, list):
        return _list_port_rows(listed)
    settings = raw.get("NetworkSettings")
    bindings = settings.get("Ports") if isinstance(settings, dict) else None
    if isinstance(bindings, dict):
        return _inspect_port_rows(bindings)
    return []


def _parse_state(raw: dict[str, Any]) -> str:
    """Collapse the daemon state into running, restarting, or stopped."""
    state = raw.get("State", "unknown")
    if isinstance(state, dict):
        state = state.get("Status", "unknown")
    if state == "running":
        return "running"
    if state == "restarting":
        return "restarting"
    return "stopped"


def _cpu_percent(stats: dict[str, Any]) -> float:
    """Return CPU usage percent from one stats sample."""
    cpu = stats.get("cpu_stats", {})
    previous = stats.get("precpu_stats", {})
    if not isinstance(cpu, dict) or not isinstance(previous, dict):
        return 0.0
    cpu_usage = cpu.get("cpu_usage", {})
    previous_usage = previous.get("cpu_usage", {})
    if not isinstance(cpu_usage, dict) or not isinstance(previous_usage, dict):
        return 0.0
    cpu_delta = cpu_usage.get("total_usage", 0) - previous_usage.get("total_usage", 0)
    system_delta = cpu.get("system_cpu_usage", 0) - previous.get("system_cpu_usage", 0)
    if system_delta <= 0 or cpu_delta <= 0:
        return 0.0
    return float(round((cpu_delta / system_delta) * 100.0, 2))


def _network_mb(stats: dict[str, Any]) -> tuple[float, float]:
    """Return received and transmitted megabytes from one stats sample."""
    networks = stats.get("networks", {})
    rx = tx = 0.0
    if not isinstance(networks, dict):
        return 0.0, 0.0
    for item in networks.values():
        if isinstance(item, dict):
            rx += float(item.get("rx_bytes", 0) or 0)
            tx += float(item.get("tx_bytes", 0) or 0)
    return round(rx / (1024 * 1024), 2), round(tx / (1024 * 1024), 2)


def _extract_stats(stats: dict[str, Any] | None) -> tuple[float, float, float, float, float]:
    """Return CPU, memory, limit, receive, and transmit counters."""
    if not stats:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    memory = stats.get("memory_stats", {})
    if not isinstance(memory, dict):
        memory = {}
    rx, tx = _network_mb(stats)
    return (
        _cpu_percent(stats),
        round(float(memory.get("usage", 0) or 0) / (1024 * 1024), 2),
        round(float(memory.get("limit", 0) or 0) / (1024 * 1024), 2),
        rx,
        tx,
    )


def _container_name(raw: dict[str, Any], container_id: str) -> str:
    """Return the container name without a leading slash."""
    names = raw.get("Names", [])
    if isinstance(names, list) and names:
        return str(names[0]).lstrip("/") or container_id
    return str(raw.get("Name", container_id)).lstrip("/") or container_id


def _container_labels(raw: dict[str, Any]) -> dict[str, str]:
    """Return labels from the list row or the inspect config."""
    labels = raw.get("Labels")
    if not isinstance(labels, dict):
        config = raw.get("Config")
        labels = config.get("Labels") if isinstance(config, dict) else None
    if not isinstance(labels, dict):
        return {}
    return {str(key): str(value) for key, value in labels.items()}


def _container_image(raw: dict[str, Any]) -> str:
    """Return the image name from the list row or the inspect config."""
    if raw.get("Image"):
        return str(raw["Image"])
    config = raw.get("Config")
    if isinstance(config, dict) and config.get("Image"):
        return str(config["Image"])
    return ""


def _map_container(raw: dict[str, Any], stats: dict[str, Any] | None = None) -> ContainerView:
    """Project a daemon row and optional stats into the API view."""
    container_id = str(raw.get("Id", ""))[:12]
    cpu, memory, limit, rx, tx = _extract_stats(stats)
    return ContainerView(
        id=container_id,
        name=_container_name(raw, container_id),
        image=_container_image(raw),
        status=_parse_state(raw),
        published_ports=_published_port_rows(raw),
        cpu_usage=cpu,
        memory_usage_mb=memory,
        memory_limit_mb=limit,
        network_rx_mb=rx,
        network_tx_mb=tx,
        created_at=_parse_created(raw),
        started_at=_parse_started_at(raw),
        labels=_container_labels(raw),
    )


def _decode_logs(payload: bytes) -> str:
    """Decode Docker multiplexed log frames, or plain text when unframed."""
    if len(payload) < 8 or payload[0] not in (0, 1, 2):
        return payload.decode("utf-8", "replace")
    chunks: list[bytes] = []
    offset = 0
    while offset + 8 <= len(payload):
        size = int.from_bytes(payload[offset + 4 : offset + 8], "big")
        offset += 8
        chunks.append(payload[offset : offset + size])
        offset += size
    if not chunks:
        return payload.decode("utf-8", "replace")
    return b"".join(chunks).decode("utf-8", "replace")


def _docker_failure(exc: Exception) -> HTTPException:
    """Map a missing container to 404 and every other daemon failure to 503."""
    if isinstance(exc, DockerSocketError) and exc.status_code == 404:
        return HTTPException(status_code=404, detail="container not found")
    return HTTPException(status_code=503, detail="Docker API error")


async def _call(select: Callable[[ContainerRuntime], Callable[..., Any]], *args: Any) -> Any:
    """Run one runtime call off the event loop after the socket check."""
    runtime = _runtime()
    _require_socket(runtime)
    try:
        return await asyncio.to_thread(select(runtime), *args)
    except HTTPException:
        raise
    except Exception as exc:
        raise _docker_failure(exc) from exc


@router.get("", response_model=list[ContainerView])
async def list_managed_containers(auth: RequireAuth) -> JSONResponse:
    """List host containers. A missing socket returns an empty list."""
    _require_admin(auth)
    runtime = _runtime()
    if not runtime.socket_present():
        return JSONResponse([])
    try:
        rows = await asyncio.to_thread(runtime.list_containers)
    except Exception as exc:
        raise _docker_failure(exc) from exc
    mapped = [_map_container(row) for row in rows]
    return JSONResponse(jsonable_encoder([view.as_response() for view in mapped]))


@router.post("/build")
async def build_managed_container(body: BuildBody, auth: RequireAuth) -> None:
    """Refuse a build. No image build is started."""
    del body
    _require_admin(auth)
    raise HTTPException(
        status_code=501,
        detail="container image builds are not implemented in this deployment; no build was started",
    )


@router.post("/suggest")
async def suggest_managed_dockerfile(body: SuggestBody, auth: RequireAuth) -> None:
    """Refuse a Dockerfile suggestion. Nothing is generated."""
    del body
    _require_admin(auth)
    raise HTTPException(
        status_code=501,
        detail="Dockerfile suggestion is not implemented in this deployment",
    )


@router.get("/{container_id}", response_model=ContainerView)
async def get_managed_container(container_id: str, auth: RequireAuth) -> JSONResponse:
    """Inspect one host container."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    raw = await _call(lambda runtime: runtime.inspect, container_id)
    stats = await _call(lambda runtime: runtime.stats, container_id)
    view = _map_container(raw, stats if isinstance(stats, dict) else None)
    return JSONResponse(jsonable_encoder(view.as_response()))


@router.post("/{container_id}/start")
async def start_managed_container(container_id: str, auth: RequireAuth) -> dict[str, str]:
    """Start one host container."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    await _call(lambda runtime: runtime.start, container_id)
    return {"status": "started", "id": container_id}


@router.post("/{container_id}/stop")
async def stop_managed_container(container_id: str, auth: RequireAuth) -> dict[str, str]:
    """Stop one host container."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    await _call(lambda runtime: runtime.stop, container_id)
    return {"status": "stopped", "id": container_id}


@router.post("/{container_id}/restart")
async def restart_managed_container(container_id: str, auth: RequireAuth) -> dict[str, str]:
    """Restart one host container."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    await _call(lambda runtime: runtime.restart, container_id)
    return {"status": "restarted", "id": container_id}


@router.delete("/{container_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_managed_container(container_id: str, auth: RequireAuth) -> None:
    """Delete one host container."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    await _call(lambda runtime: runtime.delete, container_id)


@router.get("/{container_id}/logs")
async def get_managed_container_logs(
    container_id: str,
    auth: RequireAuth,
    tail: int = 100,
) -> dict[str, str]:
    """Read a bounded tail of one container's logs."""
    _require_admin(auth)
    container_id = _validate_container_id(container_id)
    bounded = max(1, min(tail, _MAX_LOG_TAIL))
    output = await _call(lambda runtime: runtime.read_logs, container_id, bounded)
    return {"id": container_id, "logs": str(output)}
