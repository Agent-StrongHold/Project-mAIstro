"""Coverage for tools/sandbox/server.py."""

from __future__ import annotations

import inspect
import time
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from maistro.security.dangerous_tools import is_dangerous_command
from maistro.security.trust_boundary import PermissionGrant, create_grant_for_task
from maistro.tools.sandbox import server
from maistro.tools.sandbox.server import (
    _check_path,
    _get_or_create,
    _parse_grep_matches,
    cleanup_all_containers,
    sandbox_destroy,
    sandbox_exec,
    sandbox_glob,
    sandbox_grep,
    sandbox_read,
    sandbox_write,
)


@pytest.fixture(autouse=True)
def _reset_containers() -> Any:
    server._containers.clear()
    server._grants.clear()
    yield
    server._containers.clear()
    server._grants.clear()


class _FakeContainer:
    def __init__(self, expired: bool = False) -> None:
        self.expired = expired
        self.destroyed = False
        # Sandbox grant minting (#2315) sizes the workspace grant from the
        # container's own TTL, so the double carries the two fields it reads.
        self.ttl = 3600
        self.created_at = time.monotonic()
        self.exec_calls: list[tuple[str, int]] = []
        self.exec_result: tuple[int, str] = (0, "")
        self.read_calls: list[str] = []
        self.read_result: str | Exception = "content"
        self.write_exc: Exception | None = None

    async def destroy(self) -> None:
        self.destroyed = True

    async def exec(self, command: str, timeout: int = 60) -> tuple[int, str]:
        self.exec_calls.append((command, timeout))
        return self.exec_result

    async def read_file(self, path: str) -> str:
        self.read_calls.append(path)
        if isinstance(self.read_result, Exception):
            raise self.read_result
        return self.read_result

    async def write_file(self, path: str, content: str) -> None:
        if self.write_exc:
            raise self.write_exc


def test_check_path_blocks_blocked_path() -> None:
    result = _check_path("/etc/passwd")
    assert result is not None
    assert result["success"] is False
    assert result["error_code"] == "blocked_path"
    assert "Blocked" in result["stdout"]


def test_check_path_allows_safe_path() -> None:
    assert _check_path("src/main.py") is None


def test_parse_grep_matches_parses_valid_lines() -> None:
    output = "src/a.py:10:def foo():\nsrc/b.py:20:x = 1"
    matches = _parse_grep_matches(output)
    assert matches == [
        {"path": "src/a.py", "line": 10, "text": "def foo():"},
        {"path": "src/b.py", "line": 20, "text": "x = 1"},
    ]


def test_parse_grep_matches_skips_line_without_colon() -> None:
    assert _parse_grep_matches("no colon here") == []


def test_parse_grep_matches_skips_non_digit_line_number() -> None:
    assert _parse_grep_matches("src/a.py:notanumber:text") == []


def test_parse_grep_matches_empty_output() -> None:
    assert _parse_grep_matches("") == []


async def test_get_or_create_returns_cached_container() -> None:
    fake = _FakeContainer(expired=False)
    server._containers["/ws"] = fake  # type: ignore[assignment]
    with patch("maistro.tools.sandbox.server.create_sandbox", new=AsyncMock()) as mock_create:
        result = await _get_or_create("/ws")
    assert result is fake
    mock_create.assert_not_called()


async def test_get_or_create_destroys_expired_and_creates_new() -> None:
    expired = _FakeContainer(expired=True)
    fresh = _FakeContainer(expired=False)
    server._containers["/ws"] = expired  # type: ignore[assignment]
    with patch("maistro.tools.sandbox.server.create_sandbox", new=AsyncMock(return_value=fresh)):
        result = await _get_or_create("/ws")
    assert expired.destroyed is True
    assert result is fresh
    assert server._containers["/ws"] is fresh


async def test_get_or_create_creates_when_absent() -> None:
    fresh = _FakeContainer()
    with patch("maistro.tools.sandbox.server.create_sandbox", new=AsyncMock(return_value=fresh)):
        result = await _get_or_create("/new-ws")
    assert result is fresh
    assert server._containers["/new-ws"] is fresh


async def test_cleanup_all_containers_destroys_all() -> None:
    a = _FakeContainer()
    b = _FakeContainer()
    server._containers["/a"] = a  # type: ignore[assignment]
    server._containers["/b"] = b  # type: ignore[assignment]
    await cleanup_all_containers()
    assert a.destroyed is True
    assert b.destroyed is True
    assert server._containers == {}


async def test_cleanup_all_containers_swallows_destroy_exceptions() -> None:
    class _Broken(_FakeContainer):
        async def destroy(self) -> None:
            raise RuntimeError("boom")

    broken = _Broken()
    server._containers["/broken"] = broken  # type: ignore[assignment]
    await cleanup_all_containers()
    assert server._containers == {}


async def test_sandbox_exec_blocks_dangerous_command() -> None:
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock()) as mock_get:
        result = await sandbox_exec("/ws", "rm -rf /")
    assert result["success"] is False
    assert result["error_code"] == "dangerous_command"
    mock_get.assert_not_called()


async def test_sandbox_exec_success() -> None:
    fake = _FakeContainer()
    fake.exec_result = (0, "hello")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_exec("/ws", "pytest -q")
    assert result == {"success": True, "exit_code": 0, "stdout": "hello"}


async def test_sandbox_exec_failure() -> None:
    fake = _FakeContainer()
    fake.exec_result = (1, "boom")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_exec("/ws", "git status")
    assert result["success"] is False
    assert result["exit_code"] == 1
    assert result["error_code"] == "command_failed"
    assert result["recoverable"] is True


async def test_sandbox_read_blocks_path() -> None:
    result = await sandbox_read("/ws", "/etc/passwd")
    assert result["success"] is False
    assert result["error_code"] == "blocked_path"


async def test_sandbox_read_success() -> None:
    fake = _FakeContainer()
    fake.read_result = "file contents"
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_read("/ws", "a.txt")
    assert result == {"success": True, "exit_code": 0, "stdout": "file contents", "path": "a.txt"}


async def test_expired_workspace_grant_denies_the_operation() -> None:
    """The shipped grant's denial path is time, not a foreign grant.

    The minted grant allows its own workspace tree while it lives; the same
    grant past its TTL must deny — fail-closed — and the denied operation
    must not touch the container.
    """
    fake = _FakeContainer()
    server._containers["/ws"] = fake
    server._grants["/ws"] = PermissionGrant(
        grantee="sandbox:/ws",
        read_paths=["/workspace", "/workspace/**"],
        write_paths=["/workspace", "/workspace/**"],
        can_execute=True,
        allowed_commands=[],
        expires_at=time.time() - 1,
    )
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_read("/ws", "a.txt")
    assert result["success"] is False
    assert result["error_code"] == "permission_denied"
    # The denied operation never touched the container.
    assert fake.read_calls == []


async def test_production_minted_grant_denies_a_command_the_dangerous_scan_passes() -> None:
    """The shipped grant refuses on its own account, not only by expiry.

    ``_get_or_create`` is the real path here (only ``create_sandbox`` is
    doubled), so the grant under test is the one production mints — no grant
    is installed by hand. ``make build`` is not named by any dangerous-command
    pattern and is not on the task allowlist, so the refusal below can only
    come from the grant. An earlier mint set ``allowed_commands=[]`` with
    ``can_execute=True``, which ``check_permission`` reads as "any command"
    and this command would have run.
    """
    fake = _FakeContainer()
    command = "make build"
    assert is_dangerous_command(command) == []  # attribution: not the pattern gate
    with patch("maistro.tools.sandbox.server.create_sandbox", new=AsyncMock(return_value=fake)):
        await _get_or_create("/ws")
    grant = server._grants["/ws"]
    assert grant.allowed_commands, "an empty allowlist is an unbounded grant"
    assert grant.allowed_commands == create_grant_for_task("probe", "/workspace").allowed_commands

    denied = await sandbox_exec("/ws", command)
    assert denied["success"] is False
    assert denied["error_code"] == "permission_denied"
    assert fake.exec_calls == []

    # The allowlisted twin runs: the grant names what it permits.
    fake.exec_result = (0, "ok")
    assert (await sandbox_exec("/ws", "pytest -q"))["success"] is True
    assert [c for c, _t in fake.exec_calls] == ["pytest -q"]


async def test_sandbox_read_not_found() -> None:
    fake = _FakeContainer()
    fake.read_result = FileNotFoundError("Cannot read a.txt: not found")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_read("/ws", "a.txt")
    assert result["success"] is False
    assert result["error_code"] == "file_not_found"
    assert result["path"] == "a.txt"


async def test_sandbox_write_blocks_path() -> None:
    result = await sandbox_write("/ws", "/etc/passwd", "x")
    assert result["success"] is False
    assert result["error_code"] == "blocked_path"


async def test_sandbox_write_success() -> None:
    fake = _FakeContainer()
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_write("/ws", "a.txt", "hello")
    assert result == {"success": True, "exit_code": 0, "stdout": "Written: a.txt", "path": "a.txt"}


async def test_sandbox_write_failure() -> None:
    fake = _FakeContainer()
    fake.write_exc = OSError("disk full")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_write("/ws", "a.txt", "hello")
    assert result["success"] is False
    assert result["error_code"] == "write_failed"
    assert result["recoverable"] is True
    assert result["path"] == "a.txt"


async def test_sandbox_glob_blocks_path() -> None:
    result = await sandbox_glob("/ws", "/etc/*")
    assert result["success"] is False
    assert result["error_code"] == "blocked_path"


async def test_sandbox_glob_returns_files() -> None:
    fake = _FakeContainer()
    fake.exec_result = (0, "/workspace/a.py\n/workspace/b.py\n")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_glob("/ws", "**/*.py")
    assert result["success"] is True
    assert result["files"] == ["/workspace/a.py", "/workspace/b.py"]
    assert result["file_count"] == 2
    command = fake.exec_calls[0][0]
    assert "find /workspace -path" in command
    assert "**/*.py" in command


async def test_sandbox_glob_no_files_found() -> None:
    fake = _FakeContainer()
    fake.exec_result = (0, "")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_glob("/ws", "*.missing")
    assert result["stdout"] == "No files found"
    assert result["files"] == []
    assert result["file_count"] == 0


async def test_sandbox_grep_blocks_path() -> None:
    result = await sandbox_grep("/ws", "pattern", "/etc")
    assert result["success"] is False
    assert result["error_code"] == "blocked_path"


async def test_sandbox_grep_returns_matches() -> None:
    fake = _FakeContainer()
    fake.exec_result = (0, "src/a.py:10:def foo():\n")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_grep("/ws", "def foo")
    assert result["success"] is True
    assert result["matches"] == [{"path": "src/a.py", "line": 10, "text": "def foo():"}]
    assert result["match_count"] == 1
    command = fake.exec_calls[0][0]
    assert "grep -rn --" in command


async def test_sandbox_grep_no_matches_found() -> None:
    fake = _FakeContainer()
    fake.exec_result = (0, "")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        result = await sandbox_grep("/ws", "nomatch")
    assert result["stdout"] == "No matches found"
    assert result["matches"] == []
    assert result["match_count"] == 0


async def test_sandbox_destroy_existing_container() -> None:
    fake = _FakeContainer()
    server._containers["/ws"] = fake  # type: ignore[assignment]
    result = await sandbox_destroy("/ws")
    assert result == {"success": True, "exit_code": 0, "stdout": "Sandbox destroyed for /ws"}
    assert fake.destroyed is True
    assert "/ws" not in server._containers


async def test_sandbox_destroy_missing_container() -> None:
    result = await sandbox_destroy("/missing")
    assert result["success"] is False
    assert result["error_code"] == "sandbox_not_found"


async def test_sandbox_server_mcp_tools_timeout_cleanup_grep_and_exit_code_boundaries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # All 6 @mcp.tool() tools are registered on mcp
    registered = {t.name for t in await server.mcp.list_tools()}
    assert {
        "sandbox_exec",
        "sandbox_read",
        "sandbox_write",
        "sandbox_glob",
        "sandbox_grep",
        "sandbox_destroy",
    }.issubset(registered)

    # Default timeout == 60
    assert inspect.signature(sandbox_exec).parameters["timeout"].default == 60

    # cleanup_all sets sandbox_containers_active gauge to exact 0
    gauge_sets: list[float] = []
    monkeypatch.setattr(server.sandbox_containers_active, "set", lambda val: gauge_sets.append(val))
    await cleanup_all_containers()
    assert gauge_sets == [0]

    # _check_path catches ValueError from CanonicalSandboxContainer._safe_path
    monkeypatch.setattr(server, "is_blocked_path", lambda _p: False)
    monkeypatch.setattr(
        server.CanonicalSandboxContainer,
        "_safe_path",
        staticmethod(lambda _base, _p: (_ for _ in ()).throw(ValueError("bad path"))),
    )
    blocked = server._check_path("weird")
    assert blocked is not None
    assert blocked["error_code"] == "blocked_path"

    # _parse_grep_matches skips malformed lines via continue (not break)
    grep_out = "no-colon-line\nno-second-colon:abc\nnot-digit:abc:text\nsrc/ok.py:42:hit\n"
    assert server._parse_grep_matches(grep_out) == [
        {"path": "src/ok.py", "line": 42, "text": "hit"}
    ]

    # Negative exit_code (-1) is treated as failure (kills exit_code == 0 -> <= 0)
    fake = _FakeContainer()
    fake.exec_result = (-1, "killed by signal")
    with patch("maistro.tools.sandbox.server._get_or_create", new=AsyncMock(return_value=fake)):
        neg = await sandbox_exec("/ws", "pytest -q")
    assert neg["success"] is False
    assert neg["exit_code"] == -1
