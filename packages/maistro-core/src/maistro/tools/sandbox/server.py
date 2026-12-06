"""Sandbox MCP server — exposes canonical isolated execution as MCP tools.

This FastMCP server provides tools for:
- exec: Run commands in the sandbox
- read: Read files from the workspace
- write: Write files to the workspace
- glob: Find files by name pattern
- grep: Search file contents by pattern
"""

from __future__ import annotations

import asyncio
import shlex
import time
from typing import Annotated, Any

import structlog
from fastmcp import FastMCP
from pydantic import Field

from maistro.observability.metrics import sandbox_containers_active
from maistro.security.dangerous_tools import is_blocked_path, is_dangerous_command
from maistro.security.trust_boundary import (
    Action,
    PermissionGrant,
    check_permission,
    create_grant_for_task,
)
from maistro.tools.result import fail, ok
from maistro.tools.sandbox.canonical import CanonicalSandboxContainer, create_sandbox

logger = structlog.get_logger()

mcp = FastMCP("sandbox", instructions="Canonical sandbox for isolated code execution")

# Active sandbox containers, keyed by workspace path
_containers: dict[str, CanonicalSandboxContainer] = {}
_container_lock = asyncio.Lock()

# Per-workspace permission grants (#2315). Every sandbox tool op is checked
# against its workspace's grant before the container is touched: reads and
# writes are scoped to the workspace tree, and execution requires a grant
# that both says so and allowlists the command. The grant is minted when the
# container is created and lives exactly as long as it — an expired grant is
# a denial (fail-closed) until the sandbox lifecycle mints the next one.
_grants: dict[str, PermissionGrant] = {}


def _mint_grant(workspace: str, ttl_seconds: int) -> PermissionGrant:
    """Mint the workspace grant through the one grant factory.

    The sandbox does not author its own ``PermissionGrant``: it asks
    ``create_grant_for_task`` — the factory every task grant comes from — for
    the container's ``/workspace`` tree, for the container's remaining TTL.
    That is what makes the grant a control rather than a restatement of the
    container mount: execute authority is bounded by the factory's command
    allowlist, so a command the dangerous-pattern scan does not name is still
    refused unless the grant lists it. An earlier shape of this function set
    ``can_execute=True`` with an empty ``allowed_commands``, which
    ``check_permission`` reads as "any command" — a grant that could only
    ever deny by expiry. A deployment that needs a different command surface
    changes the factory's list in one place; it does not mint a second,
    weaker grant here.
    """
    return create_grant_for_task(
        grantee=f"sandbox:{workspace}",
        workspace="/workspace",
        ttl_seconds=ttl_seconds,
        can_execute=True,
        # MCP server sandbox restricts commands to the developer-tool set.
        # The microvm harness path uses an open allowlist because the VMM
        # is the real isolation boundary for foreign harness binaries.
        allowed_commands=[r"^(python|pytest|ruff|mypy|git|npm|pip|uv)\b"],
    )


def _workspace_grant(workspace: str, container: CanonicalSandboxContainer) -> PermissionGrant:
    """Return the workspace's grant, lazily minting one if the dict has none.

    The lazy branch exists for containers that entered ``_containers`` without
    going through this module's mint (test doubles, embedded reuse): it mints
    for the container's remaining lifetime so the grant can never outlive the
    sandbox it names.
    """
    grant = _grants.get(workspace)
    if grant is not None:
        return grant
    remaining = int(container.ttl - (time.monotonic() - container.created_at))
    # Fallback bounds the grant by the container's own TTL period, not a
    # module default: the grant can never name a lifetime the container did
    # not have. (Importing PERMISSION_TTL from maistro.constants here would
    # drag that module onto the promotion surface — see
    # scripts/check-promotion-surface.py — so the TTL is derived from the
    # container itself.)
    grant = _mint_grant(workspace, remaining if remaining > 0 else container.ttl)
    _grants[workspace] = grant
    return grant


def _permission_denied_result(action: Action) -> dict[str, Any]:
    return fail(
        stdout=f"Blocked: the workspace permission grant refused this {action.value} operation",
        error_code="permission_denied",
        suggested_action=(
            "The sandbox grant expired or does not authorize this action; "
            "retry once the sandbox is recreated for this workspace."
        ),
    )


def _grant_denies(
    workspace: str,
    action: Action,
    *,
    container: CanonicalSandboxContainer,
    path: str | None = None,
    command: str | None = None,
) -> bool:
    """True when the workspace grant refuses the action (fail-closed)."""
    grant = _workspace_grant(workspace, container)
    if not check_permission(grant, action, path=path, command=command):
        logger.warning(
            "sandbox_permission_denied",
            workspace=workspace,
            action=str(action.value),
            grant_id=grant.grant_id,
        )
        return True
    return False


async def _get_or_create(workspace: str) -> CanonicalSandboxContainer:
    """Get an existing container for this workspace or create one.

    The workspace's permission grant (#2315) follows the container's
    lifecycle: minted on creation for the container's full TTL, re-minted on
    the same recreation that replaces an expired container. A live container
    keeps its grant untouched, so an expired grant denies (fail-closed)
    rather than silently renewing itself.
    """
    async with _container_lock:
        existing = _containers.get(workspace)
        if existing is not None:
            if existing.expired:
                logger.info("sandbox_ttl_expired", workspace=workspace)
                await existing.destroy()
                del _containers[workspace]
                _grants.pop(workspace, None)
            else:
                return existing

        container = await create_sandbox(workspace)
        _containers[workspace] = container
        _grants[workspace] = _mint_grant(workspace, int(container.ttl))
        sandbox_containers_active.set(len(_containers))
        return container


async def cleanup_all_containers() -> None:
    """Destroy all active sandbox containers. Called during shutdown."""
    async with _container_lock:
        count = len(_containers)
        for workspace, container in list(_containers.items()):
            try:
                await container.destroy()
            except Exception:
                logger.exception("sandbox_cleanup_error", workspace=workspace)
        _containers.clear()
        _grants.clear()
        sandbox_containers_active.set(0)
    logger.info("all_sandboxes_cleaned_up", count=count)


def _blocked_path_result(path: str) -> dict[str, Any]:
    return fail(
        stdout=f"Blocked: access to '{path}' is not allowed",
        error_code="blocked_path",
        suggested_action="Choose a relative workspace path outside blocked locations, traversal, or secrets.",
    )


def _check_path(path: str) -> dict[str, Any] | None:
    """Return a fail result if path is blocked, else None."""
    if is_blocked_path(path):
        return _blocked_path_result(path)
    try:
        CanonicalSandboxContainer._safe_path("/workspace", path)
    except ValueError:
        return _blocked_path_result(path)
    return None


def _parse_grep_matches(output: str) -> list[dict[str, Any]]:
    """Parse `grep -n` output ('path:line:text') into structured records."""
    matches: list[dict[str, Any]] = []
    for line in output.splitlines():
        path, sep, rest = line.partition(":")
        if not sep:
            continue
        line_no, sep2, text = rest.partition(":")
        if not sep2 or not line_no.isdigit():
            continue
        matches.append({"path": path, "line": int(line_no), "text": text})
    return matches


@mcp.tool()
async def sandbox_exec(
    workspace: str,
    command: str,
    timeout: Annotated[int, Field(ge=1, le=300)] = 60,
) -> dict[str, Any]:
    """Execute a shell command in the sandbox container.

    Use this for running builds, tests, or scripts. To just inspect a file's
    contents use sandbox_read instead — it's cheaper and doesn't risk
    matching a dangerous-command pattern.
    """
    violations = is_dangerous_command(command)
    if violations:
        logger.warning("dangerous_command_blocked", command=command, violations=violations)
        return fail(
            stdout=f"Blocked: command matched dangerous patterns: {', '.join(violations)}",
            error_code="dangerous_command",
            suggested_action="Rewrite the command without the matched dangerous pattern and retry.",
        )

    container = await _get_or_create(workspace)
    if _grant_denies(workspace, Action.EXECUTE, container=container, command=command):
        return _permission_denied_result(Action.EXECUTE)
    exit_code, output = await container.exec(command, timeout=timeout)
    if exit_code == 0:
        return ok(stdout=output, exit_code=exit_code)
    return fail(
        stdout=output,
        exit_code=exit_code,
        error_code="command_failed",
        recoverable=True,
        suggested_action="Inspect stdout for the failure reason, then correct and retry the command.",
    )


@mcp.tool()
async def sandbox_read(workspace: str, path: str) -> dict[str, Any]:
    """Read a file from the sandbox workspace.

    Use sandbox_glob first if you're not sure the path exists.
    """
    if err := _check_path(path):
        return err
    container = await _get_or_create(workspace)
    safe_path = CanonicalSandboxContainer._safe_path("/workspace", path)
    if _grant_denies(workspace, Action.READ, container=container, path=safe_path):
        return _permission_denied_result(Action.READ)
    try:
        content = await container.read_file(path)
        return ok(stdout=content, path=path)
    except FileNotFoundError as e:
        return fail(
            stdout=str(e),
            path=path,
            error_code="file_not_found",
            suggested_action="Check the path with sandbox_glob before reading.",
        )


@mcp.tool()
async def sandbox_write(workspace: str, path: str, content: str) -> dict[str, Any]:
    """Write a file to the sandbox workspace, overwriting it if it exists."""
    if err := _check_path(path):
        return err
    container = await _get_or_create(workspace)
    safe_path = CanonicalSandboxContainer._safe_path("/workspace", path)
    if _grant_denies(workspace, Action.WRITE, container=container, path=safe_path):
        return _permission_denied_result(Action.WRITE)
    try:
        await container.write_file(path, content)
        return ok(stdout=f"Written: {path}", path=path)
    except OSError as e:
        return fail(
            stdout=str(e),
            path=path,
            error_code="write_failed",
            recoverable=True,
            suggested_action="Verify the parent directory exists in the workspace and retry.",
        )


@mcp.tool()
async def sandbox_glob(workspace: str, pattern: str) -> dict[str, Any]:
    """Find files by NAME pattern (e.g. '**/*.py') in the workspace.

    Use sandbox_grep instead if you're searching file CONTENTS rather than
    names. Returns at most 100 paths.
    """
    if err := _check_path(pattern):
        return err
    container = await _get_or_create(workspace)
    safe_pattern_path = CanonicalSandboxContainer._safe_path("/workspace", pattern)
    if _grant_denies(workspace, Action.READ, container=container, path=safe_pattern_path):
        return _permission_denied_result(Action.READ)
    quoted_pattern = shlex.quote(CanonicalSandboxContainer._safe_path("/workspace", pattern))
    _exit_code, output = await container.exec(
        f"find /workspace -path {quoted_pattern} -type f 2>/dev/null | head -100"
    )
    files = [f for f in output.strip().splitlines() if f] if output else []
    return ok(stdout=output or "No files found", files=files, file_count=len(files))


@mcp.tool()
async def sandbox_grep(workspace: str, pattern: str, path: str = ".") -> dict[str, Any]:
    """Search file CONTENTS for a regex pattern in the workspace.

    Use sandbox_glob instead if you're searching file NAMES rather than
    contents. Returns at most 50 matches as structured {path, line, text}
    records.
    """
    if err := _check_path(path):
        return err
    container = await _get_or_create(workspace)
    safe_path = CanonicalSandboxContainer._safe_path("/workspace", path)
    if _grant_denies(workspace, Action.READ, container=container, path=safe_path):
        return _permission_denied_result(Action.READ)
    quoted = shlex.quote(pattern)
    quoted_path = shlex.quote(CanonicalSandboxContainer._safe_path("/workspace", path))
    _exit_code, output = await container.exec(
        f"grep -rn -- {quoted} {quoted_path} 2>/dev/null | head -50"
    )
    matches = _parse_grep_matches(output)
    return ok(stdout=output or "No matches found", matches=matches, match_count=len(matches))


@mcp.tool()
async def sandbox_destroy(workspace: str) -> dict[str, Any]:
    """Destroy the sandbox container for a workspace, freeing its resources."""
    async with _container_lock:
        container = _containers.pop(workspace, None)
        _grants.pop(workspace, None)
    if container:
        await container.destroy()
        sandbox_containers_active.set(len(_containers))
        return ok(stdout=f"Sandbox destroyed for {workspace}")
    return fail(
        stdout="No sandbox found for this workspace",
        error_code="sandbox_not_found",
        suggested_action="No action needed — there is no running sandbox for this workspace.",
    )
