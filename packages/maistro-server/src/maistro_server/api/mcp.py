"""MCP server door on maistro-server (H-37).

Register, scan, discover, approve, test, and remove remote MCP servers.
Registration is not approval. Tools are listed only after an admin binds a
finite allowlist of discovered names. User-supplied URLs stay subject to the
shared outbound guard.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field

from maistro.capabilities.provider_connection import validate_provider_url
from maistro.http import shared_client
from maistro.security.outbound import OutboundBlockedError, outbound_origin
from maistro.security.ssrf import OPERATIONAL_BLOCKS
from maistro.security.warden.detector import Warden
from maistro_server.api.auth import RequireAuth
from maistro_server.api.principal import Principal

logger = logging.getLogger("maistro_server.mcp")

router = APIRouter(prefix="/mcp", tags=["mcp"])

__all__ = [
    "approve_mcp_server",
    "configure_mcp_door",
    "delete_mcp_server",
    "discover_mcp_tools",
    "get_mcp_server",
    "list_mcp_servers",
    "list_mcp_tools",
    "register_mcp_server",
    "router",
    "scan_mcp_server",
    "test_mcp_connection",
]

HEALTH_FANOUT_LIMIT = 8
HEALTH_TIMEOUT_SECONDS = 3.0
DISCOVER_TIMEOUT_SECONDS = 15.0

_STATE_PATH: Path | None = None
_SERVERS: dict[str, dict[str, Any]] = {}
_TOOLS: dict[str, dict[str, Any]] = {}
_UPDATE_LOCK = asyncio.Lock()
_WARDEN = Warden()


class CreateServerBody(BaseModel):
    """Fields accepted when an MCP server is registered."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    description: str = Field(default="", max_length=512)
    url: str = Field(min_length=1, max_length=2048)


class ApproveServerBody(BaseModel):
    """Finite tool allowlist required to approve a server."""

    model_config = ConfigDict(extra="forbid")

    allowed_tools: list[str] = Field(default_factory=list)


class TestServerBody(BaseModel):
    """Optional server id. Omitted means every approved server."""

    model_config = ConfigDict(extra="forbid")

    server_id: str | None = None


def _load_rows(payload: dict[str, Any], key: str, target: dict[str, dict[str, Any]]) -> None:
    rows = payload.get(key, [])
    if not isinstance(rows, list):
        return
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            target[row["id"]] = dict(row)


def _load_mcp_store(path: Path) -> None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("mcp store could not be read: %s", exc)
        return
    if not isinstance(payload, dict):
        logger.warning("mcp store is not an object")
        return
    _load_rows(payload, "servers", _SERVERS)
    _load_rows(payload, "tools", _TOOLS)


def configure_mcp_door(path: Path | None) -> None:
    """Bind the durable MCP file and load any records already stored there."""
    global _STATE_PATH
    _STATE_PATH = path
    _SERVERS.clear()
    _TOOLS.clear()
    if path is None or not path.is_file():
        return
    _load_mcp_store(path)


def _require_principal(auth: Principal | None) -> Principal:
    if auth is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="auth required")
    return auth


def _require_admin(auth: Principal) -> None:
    if not auth.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="admin role required to change MCP servers",
        )


def _require_store() -> Path:
    if _STATE_PATH is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="MCP store is not configured",
        )
    return _STATE_PATH


def _server_or_404(server_id: str) -> dict[str, Any]:
    server = _SERVERS.get(server_id)
    if server is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="server not found")
    return server


def _public_server(server: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": server["id"],
        "name": server["name"],
        "description": server.get("description", ""),
        "url": server["url"],
        "status": server.get("status", "connecting"),
        "last_error": server.get("last_error"),
        "tools_count": server.get("tools_count", 0),
        "approved": bool(server.get("approved")),
        "approved_by": server.get("approved_by", ""),
        "allowed_tools": list(server.get("allowed_tools", [])),
        "content_hash": server.get("content_hash", ""),
    }


def _persist() -> None:
    path = _require_store()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "servers": list(_SERVERS.values()),
        "tools": list(_TOOLS.values()),
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def _validated_url(url: str) -> str:
    try:
        return validate_provider_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


async def _scan_text(content: str) -> dict[str, Any]:
    verdict = await _WARDEN.scan(content, "mcp_registration")
    return {
        "clean": verdict.clean,
        "blocked": verdict.blocked,
        "flags": list(verdict.flags),
    }


def _server_text(server: dict[str, Any]) -> str:
    return "\n".join(
        [
            str(server.get("name", "")),
            str(server.get("description", "")),
            str(server.get("url", "")),
        ]
    )


async def _health_check(server: dict[str, Any]) -> dict[str, Any]:
    now = datetime.now(UTC).isoformat()
    try:
        async with shared_client(timeout=HEALTH_TIMEOUT_SECONDS) as client:
            response = await client.get(str(server["url"]))
        if 200 <= response.status_code < 300:
            server.update({"status": "connected", "last_error": None, "last_ping": now})
            return server
        if response.status_code < 500:
            server.update(
                {
                    "status": "error",
                    "last_ping": now,
                    "last_error": f"MCP server answered HTTP {response.status_code}",
                }
            )
            return server
    except OutboundBlockedError as exc:
        if exc.reason not in OPERATIONAL_BLOCKS:
            server.update(
                {
                    "status": "error",
                    "last_ping": now,
                    "last_error": (
                        f"refused by outbound policy ({exc.reason or 'unspecified'}): "
                        f"the origin {outbound_origin(str(server['url']))} is not allowed"
                    ),
                }
            )
            return server
        logger.info(
            "mcp health check could not reach server=%s reason=%s", server["id"], exc.reason
        )
    except httpx.HTTPError as exc:
        logger.info("mcp health check failed: server=%s error=%s", server["id"], type(exc).__name__)
    except Exception:
        logger.exception("mcp health check raised unexpectedly: server=%s", server["id"])
        server.update(
            {
                "status": "error",
                "last_ping": now,
                "last_error": "this server could not be checked",
            }
        )
        return server
    server.update({"status": "disconnected", "last_ping": now, "last_error": None})
    return server


_MCP_ACCEPT = "application/json, text/event-stream"
DISCOVER_PAGE_LIMIT = 20


def _rpc_payload(response: httpx.Response) -> object:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" in content_type:
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise ValueError("MCP server returned an empty event stream")
    return response.json()


class _McpSession:
    """One discovery session: initialized notification and any assigned session id."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.session_id: str | None = None

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": _MCP_ACCEPT}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        return headers

    async def _post(self, payload: dict[str, Any]) -> httpx.Response:
        try:
            async with shared_client(timeout=DISCOVER_TIMEOUT_SECONDS) as client:
                response = await client.post(self.url, json=payload, headers=self._headers())
        except OutboundBlockedError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"refused by outbound policy ({exc.reason or 'unspecified'})",
            ) from exc
        except httpx.HTTPError as exc:
            raise HTTPException(
                status_code=502,
                detail=f"MCP server could not be reached ({type(exc).__name__})",
            ) from exc
        assigned = response.headers.get("mcp-session-id")
        if assigned:
            self.session_id = assigned
        return response

    async def rpc(self, method: str, params: dict[str, Any], rpc_id: int) -> dict[str, Any]:
        response = await self._post(
            {"jsonrpc": "2.0", "id": rpc_id, "method": method, "params": params}
        )
        if response.status_code >= 400:
            raise HTTPException(status_code=502, detail="MCP server rejected the request")
        try:
            payload = _rpc_payload(response)
        except ValueError as exc:
            raise HTTPException(
                status_code=502, detail="MCP server returned a non-JSON body"
            ) from exc
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise HTTPException(status_code=502, detail="MCP server returned no result")
        return result

    async def notify_initialized(self) -> None:
        response = await self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        if response.status_code >= 400:
            raise HTTPException(status_code=502, detail="MCP server rejected initialization")


def _tool_rows(server_id: str, tools: object) -> list[dict[str, Any]]:
    if not isinstance(tools, list) or not tools:
        raise HTTPException(status_code=502, detail="MCP server returned no tools")
    rows: list[dict[str, Any]] = []
    for item in tools:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]:
            raise HTTPException(status_code=502, detail="MCP server returned a malformed tool")
        name = item["name"]
        rows.append(
            {
                "id": f"{server_id}:{name}",
                "server_id": server_id,
                "name": name,
                "description": str(item.get("description", "")),
                "input_schema": item.get("inputSchema")
                if isinstance(item.get("inputSchema"), dict)
                else {},
            }
        )
    return rows


@router.get("/servers")
async def list_mcp_servers(auth: RequireAuth) -> dict[str, Any]:
    """List stored MCP servers after a bounded health check."""
    _require_principal(auth)
    _require_store()
    limit = asyncio.Semaphore(HEALTH_FANOUT_LIMIT)

    async def bounded(server: dict[str, Any]) -> dict[str, Any]:
        async with limit:
            return await _health_check(server)

    checked = await asyncio.gather(*[bounded(server) for server in list(_SERVERS.values())])
    return {"servers": [_public_server(server) for server in checked]}


@router.get("/servers/{server_id}")
async def get_mcp_server(server_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Return one stored MCP server."""
    _require_principal(auth)
    _require_store()
    return _public_server(_server_or_404(server_id))


@router.post("/servers", status_code=201)
async def register_mcp_server(body: CreateServerBody, auth: RequireAuth) -> dict[str, Any]:
    """Register an MCP server. Registration is not approval."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    url = _validated_url(body.url)
    scan = await _scan_text("\n".join([body.name, body.description, url]))
    if scan["blocked"] or not scan["clean"]:
        raise HTTPException(status_code=400, detail="MCP server text failed the security scan")
    server_id = str(uuid4())
    server: dict[str, Any] = {
        "id": server_id,
        "name": body.name,
        "description": body.description,
        "url": url,
        "status": "connecting",
        "last_error": None,
        "tools_count": 0,
        "approved": False,
        "approved_by": "",
        "allowed_tools": [],
        "content_hash": hashlib.sha256(
            f"{body.name}\x00{body.description}\x00{url}".encode()
        ).hexdigest(),
    }
    async with _UPDATE_LOCK:
        _SERVERS[server_id] = server
        try:
            _persist()
        except Exception:
            _SERVERS.pop(server_id, None)
            raise
    return _public_server(server)


@router.post("/servers/{server_id}/scan")
async def scan_mcp_server(server_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Scan one stored server with Warden. A missing scanner is not a clean result."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    server = _server_or_404(server_id)
    scan = await _scan_text(_server_text(server))
    return {"server_id": server_id, **scan}


async def _list_remote_tools(url: str) -> list[object]:
    session = _McpSession(url)
    await session.rpc(
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "maistro-server", "version": "0.9.0"},
        },
        1,
    )
    await session.notify_initialized()
    tools: list[object] = []
    cursor: str | None = None
    for page in range(DISCOVER_PAGE_LIMIT):
        params: dict[str, Any] = {"cursor": cursor} if cursor else {}
        result = await session.rpc("tools/list", params, page + 2)
        page_tools = result.get("tools")
        if not isinstance(page_tools, list):
            raise HTTPException(status_code=502, detail="MCP server returned no tools")
        tools.extend(page_tools)
        next_cursor = result.get("nextCursor")
        if not isinstance(next_cursor, str) or not next_cursor:
            return tools
        cursor = next_cursor
    raise HTTPException(status_code=502, detail="MCP server tool list did not finish")


async def _store_discovered_tools(server: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    server_id = str(server["id"])
    async with _UPDATE_LOCK:
        previous_tools = {
            key: dict(tool) for key, tool in _TOOLS.items() if tool.get("server_id") == server_id
        }
        previous_server = {
            "tools_count": server.get("tools_count", 0),
            "approved": server.get("approved"),
            "approved_by": server.get("approved_by"),
            "allowed_tools": list(server.get("allowed_tools", [])),
        }
        for tool_id in previous_tools:
            _TOOLS.pop(tool_id, None)
        for row in rows:
            _TOOLS[row["id"]] = row
        server["tools_count"] = len(rows)
        server["approved"] = False
        server["approved_by"] = ""
        server["allowed_tools"] = []
        try:
            _persist()
        except Exception:
            for tool_id in [
                key for key, tool in _TOOLS.items() if tool.get("server_id") == server_id
            ]:
                _TOOLS.pop(tool_id, None)
            _TOOLS.update(previous_tools)
            server.update(previous_server)
            raise


@router.post("/servers/{server_id}/discover")
async def discover_mcp_tools(server_id: str, auth: RequireAuth) -> dict[str, Any]:
    """Discover tools from the remote MCP server and store them unapproved."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    server = _server_or_404(server_id)
    rows = _tool_rows(server_id, await _list_remote_tools(str(server["url"])))
    await _store_discovered_tools(server, rows)
    return {"server_id": server_id, "tools": rows}


@router.post("/servers/{server_id}/approve")
async def approve_mcp_server(
    server_id: str,
    body: ApproveServerBody,
    auth: RequireAuth,
) -> dict[str, Any]:
    """Approve a server and bind its finite tool exposure."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    server = _server_or_404(server_id)
    known = {tool["name"] for tool in _TOOLS.values() if tool.get("server_id") == server_id}
    requested = list(dict.fromkeys(body.allowed_tools))
    if not requested or any(name not in known for name in requested):
        raise HTTPException(
            status_code=400,
            detail="approval requires a non-empty allowlist of discovered tool names",
        )
    async with _UPDATE_LOCK:
        previous = {
            "approved": server.get("approved"),
            "approved_by": server.get("approved_by"),
            "allowed_tools": list(server.get("allowed_tools", [])),
        }
        server["approved"] = True
        server["approved_by"] = principal.user_id
        server["allowed_tools"] = requested
        try:
            _persist()
        except Exception:
            server.update(previous)
            raise
    return _public_server(server)


@router.post("/test")
async def test_mcp_connection(body: TestServerBody, auth: RequireAuth) -> dict[str, Any]:
    """Check that an approved MCP server answers."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    if body.server_id:
        server = _server_or_404(body.server_id)
        if not server.get("approved"):
            raise HTTPException(status_code=403, detail="MCP server is not approved")
        checked = await _health_check(server)
        return {"ok": checked.get("status") == "connected", "server": _public_server(checked)}
    results = []
    for server in list(_SERVERS.values()):
        if not server.get("approved"):
            continue
        checked = await _health_check(server)
        results.append(
            {"ok": checked.get("status") == "connected", "server": _public_server(checked)}
        )
    return {"results": results}


@router.get("/tools")
async def list_mcp_tools(auth: RequireAuth) -> dict[str, Any]:
    """List tools that sit inside an approved server's allowlist."""
    _require_principal(auth)
    _require_store()
    visible = []
    for tool in _TOOLS.values():
        server = _SERVERS.get(str(tool.get("server_id")))
        if server is None or not server.get("approved"):
            continue
        if tool.get("name") not in server.get("allowed_tools", []):
            continue
        visible.append(tool)
    return {"tools": visible}


@router.delete("/servers/{server_id}", status_code=204)
async def delete_mcp_server(server_id: str, auth: RequireAuth) -> None:
    """Remove a server and the tools discovered from it."""
    principal = _require_principal(auth)
    _require_admin(principal)
    _require_store()
    _server_or_404(server_id)
    async with _UPDATE_LOCK:
        _SERVERS.pop(server_id, None)
        for tool_id in [key for key, tool in _TOOLS.items() if tool.get("server_id") == server_id]:
            _TOOLS.pop(tool_id, None)
        _persist()
