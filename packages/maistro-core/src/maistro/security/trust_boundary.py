"""Trust boundary and per-agent permission system.

Implements permission grants that control what agents can read, write,
and execute. Ported from the gateway product TypeScript trust-boundary module.
"""

from __future__ import annotations

import fnmatch
import time
from enum import StrEnum

from pydantic import BaseModel, Field

from maistro.security.secure_random import secure_id

# Grant defaults. These mirror maistro.constants.PERMISSION_TTL (3600) and
# PERMISSION_MAX_INPUT (50_000) but are declared here rather than imported:
# trust_boundary is wired onto the sandbox production path (#2315), and an
# import of maistro.constants would put that module inside the promotion
# closure where it is neither protected nor baselined —
# scripts/check-promotion-surface.py fails the build for exactly that. The
# sandbox servers mint with an explicit ``ttl_seconds``, so these defaults
# only cover direct constructions of PermissionGrant / create_grant_for_task.
DEFAULT_GRANT_TTL_SECONDS = 3600
MAX_TASK_DESCRIPTION_CHARS = 50_000


class Action(StrEnum):
    READ = "read"
    WRITE = "write"
    EXECUTE = "execute"


class PermissionGrant(BaseModel):
    """A time-limited permission grant for an agent."""

    grant_id: str = Field(default_factory=lambda: f"grant-{int(time.time())}-{secure_id(6)}")
    grantee: str  # Agent role or ID
    read_paths: list[str] = Field(default_factory=list)  # Glob patterns
    write_paths: list[str] = Field(default_factory=list)  # Glob patterns
    can_execute: bool = False
    allowed_commands: list[str] = Field(default_factory=list)  # Regex patterns
    expires_at: float = Field(default_factory=lambda: time.time() + DEFAULT_GRANT_TTL_SECONDS)


class TaskSpec(BaseModel):
    """Validated task specification crossing the trust boundary."""

    task_id: str
    description: str
    write_scopes: list[str] = Field(default_factory=list)
    allowed_commands: list[str] = Field(default_factory=list)

    def validate_spec(self) -> list[str]:
        """Validate the task spec for security issues. Returns list of violations."""
        violations: list[str] = []

        if not self.task_id:
            violations.append("Task ID is required")

        if len(self.description) > MAX_TASK_DESCRIPTION_CHARS:
            violations.append("Description exceeds 50,000 char limit (prompt stuffing prevention)")

        # Check for path traversal in write scopes
        for scope in self.write_scopes:
            if ".." in scope:
                violations.append(f"Path traversal detected in write scope: {scope}")
            # The literal "/tmp" here is the RIGHT-HAND side of a not-equal
            # check, i.e. the security gate REJECTS arbitrary /tmp/whatever
            # paths; this is the negative case. Not a tmpfile usage.
            if scope.startswith("/") and scope not in ("/workspace", "/tmp"):  # nosec B108
                violations.append(f"Absolute path outside workspace: {scope}")

        return violations


def _matches_glob(path: str, patterns: list[str]) -> bool:
    """Check if a path matches any of the glob patterns."""
    return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def check_permission(
    grant: PermissionGrant,
    action: Action,
    path: str | None = None,
    command: str | None = None,
) -> bool:
    """Check if a permission grant allows the requested action.

    Args:
        grant: The permission grant to check
        action: The action being attempted
        path: File path (for read/write actions)
        command: Command string (for execute actions)
    """
    # Check expiry
    if time.time() > grant.expires_at:
        return False

    if action == Action.READ and path:
        return _matches_glob(path, grant.read_paths)

    if action == Action.WRITE and path:
        return _matches_glob(path, grant.write_paths)

    if action == Action.EXECUTE:
        if not grant.can_execute:
            return False
        if command and grant.allowed_commands:
            import re

            return any(re.search(pattern, command) for pattern in grant.allowed_commands)
        return grant.can_execute

    return False


_DEFAULT_COMMAND_ALLOWLIST: list[str] = [r"^(python|pytest|ruff|mypy|git|npm|pip|uv)\b"]


def create_grant_for_task(
    grantee: str,
    workspace: str,
    ttl_seconds: int = DEFAULT_GRANT_TTL_SECONDS,
    can_execute: bool = True,
    allowed_commands: list[str] | None = None,
) -> PermissionGrant:
    """Create a standard permission grant for a task execution.

    ``allowed_commands`` controls which commands the grant permits beyond the
    dangerous-pattern scan.  The default (``None``) applies a hardcoded
    allowlist of developer-tool commands; passing an explicit empty list
    produces a grant that authorises any command the dangerous-pattern scan
    does not block — useful for harness execution where the sandbox VMM is
    the isolation boundary rather than a command allowlist.
    """
    return PermissionGrant(
        grantee=grantee,
        read_paths=[f"{workspace}/**", "/workspace/**"],
        write_paths=[f"{workspace}/**", "/workspace/**"],
        can_execute=can_execute,
        allowed_commands=(
            list(allowed_commands)
            if allowed_commands is not None
            else list(_DEFAULT_COMMAND_ALLOWLIST)
        ),
        expires_at=time.time() + ttl_seconds,
    )
