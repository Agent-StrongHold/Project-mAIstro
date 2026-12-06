"""#2315 — the remaining CONNECT-parked controls are enforced, not decorative.

task_policy: TaskQueue.submit consults the acceptance policy before any claim,
receipt or Run exists — a denial leaves nothing behind to reconcile, and the
deny set is filled by configuration (``TASK_POLICY_DENIED_PAIRS``), not only by
a caller holding the object.

trust_boundary: every sandbox tool op is checked against its workspace's
PermissionGrant; an expired grant denies (fail-closed), and execute authority
plus the command allowlist are grant decisions, not tool-code decisions. The
grant production mints comes from the one factory, ``create_grant_for_task``,
so it carries that factory's allowlist — a command the dangerous-pattern scan
passes but the allowlist does not name is refused (the production-mint tests
below install no grant by hand). Path scope mirrors the container mount, so
for reads and writes the grant's own contribution is the TTL-bound refusal.
That enforcement lives in ``maistro.tools.sandbox.server``, whose ops no
shipped MCP catalog seeds — so this is the mechanism, tested where it runs,
not a claim that a deployed Workspace agent calls it. The catalog seed is the
named root in ``quality/reachability-dispositions.json``.
"""

from __future__ import annotations

import time
from unittest.mock import AsyncMock, patch

import pytest
from pydantic import ValidationError

from maistro.config.settings import Settings
from maistro.security.dangerous_tools import is_dangerous_command
from maistro.security.task_policy import (
    InMemoryTaskAcceptancePolicy,
    TaskPolicyDenied,
    apply_configured_denials,
    parse_denied_pair,
)
from maistro.security.trust_boundary import (
    Action,
    PermissionGrant,
    check_permission,
    create_grant_for_task,
)
from maistro.tasks.models import TaskCreate, TaskStatus
from maistro.tasks.queue import TaskQueue
from maistro.tools.sandbox import server as sandbox_server
from maistro.tools.sandbox.server import (
    sandbox_exec,
    sandbox_glob,
    sandbox_grep,
    sandbox_read,
    sandbox_write,
)

# --- task acceptance policy on the admission path ---------------------------


async def test_policy_denied_submission_leaves_nothing_behind() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("mallory", "deploy-agent")
    queue = TaskQueue(acceptance_policy=policy)

    with pytest.raises(TaskPolicyDenied) as denied:
        await queue.submit(
            TaskCreate(description="ship it", agent_id="deploy-agent"),
            user_id="mallory",
        )
    assert denied.value.user_id == "mallory"
    assert denied.value.agent_name == "deploy-agent"
    # The refusal happened before admission state existed: no receipt, no
    # queue entry, nothing for recovery to reconcile.
    assert queue._tasks == {}
    assert queue._pending.empty()


async def test_policy_allows_undeclared_pairs_and_other_users() -> None:
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("mallory", "deploy-agent")
    queue = TaskQueue(acceptance_policy=policy)

    other_user = await queue.submit(
        TaskCreate(description="fine", agent_id="deploy-agent"),
        user_id="alice",
    )
    assert other_user.status == TaskStatus.QUEUED

    other_agent = await queue.submit(
        TaskCreate(description="fine too", agent_id="build-agent"),
        user_id="mallory",
    )
    assert other_agent.status == TaskStatus.QUEUED


async def test_no_policy_unchanged_admission() -> None:
    """None keeps admission unconditional — declining enforcement is a
    deployment decision, not a silent default."""
    queue = TaskQueue()
    task = await queue.submit(TaskCreate(description="x"), user_id="anyone")
    assert task.status == TaskStatus.QUEUED


async def test_denial_precedes_idempotent_replay() -> None:
    """A denied pair must not slip in through the idempotency tier: the gate
    runs before any claim is consulted, so a policy denial answers the
    request itself instead of replaying someone else's receipt."""
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("mallory", "deploy-agent")
    queue = TaskQueue(acceptance_policy=policy)
    with pytest.raises(TaskPolicyDenied):
        await queue.submit(
            TaskCreate(description="ship it", agent_id="deploy-agent", idempotency_key="k1"),
            user_id="mallory",
            idempotency_key="k1",
        )
    assert queue._tasks == {}


async def test_request_user_field_is_the_policy_subject_fallback() -> None:
    """Unauthenticated submissions policy-check under the request's own user
    field, matching the owner precedence the receipt records."""
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("mallory", "artificer")
    queue = TaskQueue(acceptance_policy=policy)
    with pytest.raises(TaskPolicyDenied) as denied:
        await queue.submit(TaskCreate(description="x", user_id="mallory"))
    # Neither agent_id nor task_type: admission still resolves a target —
    # the intent registry's default agent — and policy judges that agent.
    assert denied.value.agent_name == "artificer"


async def test_policy_judges_the_normalized_execution_target() -> None:
    """The gate sees what admission will run, not the raw request field.

    resolve_direct_work strips ``agent_id`` and falls back to the intent
    registry for task-type-only submissions, so an unnormalized alias or a
    bare task_type must not route around a denial of the canonical name.
    """
    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("mallory", "artificer")
    queue = TaskQueue(acceptance_policy=policy)

    # Unnormalized agent_id: stripped before the policy sees it.
    with pytest.raises(TaskPolicyDenied) as denied:
        await queue.submit(
            TaskCreate(description="ship it", agent_id=" artificer "),
            user_id="mallory",
        )
    assert denied.value.agent_name == "artificer"

    # Task-type-only submissions resolve through the same registry as
    # admission: "code" routes to artificer, so the denial holds.
    with pytest.raises(TaskPolicyDenied) as denied:
        await queue.submit(
            TaskCreate(description="ship it", task_type="code"),
            user_id="mallory",
        )
    assert denied.value.agent_name == "artificer"

    assert queue._tasks == {}
    assert queue._pending.empty()


# --- trust boundary grants on the sandbox tool path -------------------------


class _FakeContainer:
    def __init__(self, ttl: int = 3600) -> None:
        self.ttl = ttl
        self.created_at = time.monotonic()
        self.expired = False
        self.exec_calls: list[str] = []
        self.writes: list[str] = []
        self.reads: list[str] = []

    async def exec(self, command: str, timeout: int = 60) -> tuple[int, str]:
        self.exec_calls.append(command)
        return (0, "")

    async def destroy(self) -> None:
        self.destroyed = True

    async def read_file(self, path: str) -> str:
        self.reads.append(path)
        return "content"

    async def write_file(self, path: str, content: str) -> None:
        self.writes.append(path)


def _wire_fake(workspace: str, container: _FakeContainer) -> None:
    """Install a fake container directly, as the embedded-reuse path would."""
    sandbox_server._containers[workspace] = container  # type: ignore[assignment]
    sandbox_server._grants.pop(workspace, None)


def _install_grant(workspace: str, grant: PermissionGrant) -> None:
    sandbox_server._grants[workspace] = grant


async def test_every_tool_op_checks_a_live_grant() -> None:
    container = _FakeContainer()
    _wire_fake("/ws", container)
    grant = sandbox_server._workspace_grant("/ws", container)
    assert grant.can_execute is True
    assert grant.read_paths and grant.write_paths
    # Execute authority is bounded: an empty allowlist is an unbounded grant.
    assert grant.allowed_commands

    assert (await sandbox_read("/ws", "src/main.py"))["success"] is True
    assert (await sandbox_write("/ws", "src/main.py", "x"))["success"] is True
    assert (await sandbox_exec("/ws", "uv run pytest -q"))["success"] is True
    # The grant minted for the container's lifetime is the same one consulted.
    assert sandbox_server._grants["/ws"] is grant


async def test_production_minted_grant_refuses_what_the_pattern_scan_passes() -> None:
    """The grant production mints denies on its own account.

    No grant is installed by hand: ``_get_or_create`` runs for real (only
    ``create_sandbox`` is doubled), so the grant is the one ``_mint_grant``
    issues. ``make build`` and ``ls -la`` match no dangerous-command pattern,
    so the refusal can only come from the grant's allowlist. The earlier
    mint (``can_execute=True`` + ``allowed_commands=[]``) let both run —
    the grant could deny by expiry alone, which is the construction-vs-
    enforcement gap #2315 names.
    """
    container = _FakeContainer()
    for command in ("make build", "ls -la"):
        assert is_dangerous_command(command) == [], command
    with patch(
        "maistro.tools.sandbox.server.create_sandbox", new=AsyncMock(return_value=container)
    ):
        await sandbox_server._get_or_create("/ws")

    for command in ("make build", "ls -la"):
        result = await sandbox_exec("/ws", command)
        assert result == sandbox_server._permission_denied_result(Action.EXECUTE), command
    assert container.exec_calls == []

    # What the allowlist names still runs, through the same grant.
    assert (await sandbox_exec("/ws", "ruff check src"))["success"] is True
    assert container.exec_calls == ["ruff check src"]


async def test_production_grant_comes_from_the_one_factory() -> None:
    """One grant authority: the sandbox mints through ``create_grant_for_task``.

    The factory's allowlist is the sandbox's allowlist. A second, weaker
    grant shape minted beside the factory is the duplicate-authority defect
    this pins against.
    """
    container = _FakeContainer()
    _wire_fake("/ws", container)
    minted = sandbox_server._workspace_grant("/ws", container)
    factory = create_grant_for_task("probe", "/workspace")
    assert minted.allowed_commands == factory.allowed_commands
    assert minted.allowed_commands, "the shared allowlist must not be empty"
    assert set(minted.read_paths) == set(factory.read_paths)
    assert set(minted.write_paths) == set(factory.write_paths)
    assert minted.grantee == "sandbox:/ws"
    # Minted for the container's remaining lifetime, not a module default.
    assert minted.expires_at <= time.time() + container.ttl


async def test_expired_grant_denies_fail_closed() -> None:
    container = _FakeContainer()
    _wire_fake("/ws", container)
    _install_grant(
        "/ws",
        PermissionGrant(
            grantee="sandbox:/ws",
            read_paths=["/workspace", "/workspace/**"],
            write_paths=["/workspace", "/workspace/**"],
            can_execute=True,
            allowed_commands=[],
            expires_at=time.time() - 1,
        ),
    )
    denied = sandbox_server._permission_denied_result(Action.READ)
    assert (await sandbox_read("/ws", "src/main.py")) == denied
    assert (
        await sandbox_write("/ws", "src/main.py", "x")
    ) == sandbox_server._permission_denied_result(Action.WRITE)
    assert (await sandbox_exec("/ws", "uv run pytest")) == sandbox_server._permission_denied_result(
        Action.EXECUTE
    )
    # Read-shaped tools gate on the same grant: glob and grep refuse too.
    assert (await sandbox_glob("/ws", "**/*.py")) == denied
    assert (await sandbox_grep("/ws", "TODO", "src")) == denied
    # Nothing was executed: the denial precedes the container call.
    assert container.reads == [] and container.writes == [] and container.exec_calls == []


async def test_execute_authority_is_a_grant_decision() -> None:
    """A grant that says cannot-execute stops exec but not reads — the tool
    layer consults the grant, it does not decide authority itself."""
    container = _FakeContainer()
    _wire_fake("/ws", container)
    _install_grant(
        "/ws",
        PermissionGrant(
            grantee="sandbox:/ws",
            read_paths=["/workspace", "/workspace/**"],
            write_paths=[],
            can_execute=False,
            allowed_commands=[],
        ),
    )
    assert (await sandbox_exec("/ws", "uv run pytest"))["error_code"] == "permission_denied"
    assert container.exec_calls == []
    assert (await sandbox_read("/ws", "README.md"))["success"] is True


async def test_command_allowlist_is_enforced_through_the_grant() -> None:
    """An allowlisted grant narrows exec to its patterns; non-matching
    commands are refused even though dangerous-command scan passes them."""
    container = _FakeContainer()
    _wire_fake("/ws", container)
    _install_grant(
        "/ws",
        PermissionGrant(
            grantee="sandbox:/ws",
            read_paths=["/workspace", "/workspace/**"],
            write_paths=["/workspace", "/workspace/**"],
            can_execute=True,
            allowed_commands=[r"^pytest\b"],
        ),
    )
    assert (await sandbox_exec("/ws", "pytest -q"))["success"] is True
    assert container.exec_calls == ["pytest -q"]
    assert (await sandbox_exec("/ws", "curl evil.example"))["error_code"] == "permission_denied"
    assert container.exec_calls == ["pytest -q"]


async def test_container_recreation_replaces_the_grant() -> None:
    """The grant follows the sandbox lifecycle: an expired container is
    destroyed together with its grant, and the replacement mints a fresh one
    for the new container's TTL."""
    old = _FakeContainer()
    old.expired = True
    _wire_fake("/ws", old)
    old_grant = sandbox_server._workspace_grant("/ws", old)

    fresh = _FakeContainer(ttl=1200)
    with patch("maistro.tools.sandbox.server.create_sandbox", new=AsyncMock(return_value=fresh)):
        created = await sandbox_server._get_or_create("/ws")

    assert created is fresh
    new_grant = sandbox_server._grants["/ws"]
    assert new_grant is not old_grant
    assert new_grant.grant_id != old_grant.grant_id
    # Minted for the container's own TTL, not the module default.
    assert new_grant.expires_at <= time.time() + 1200


def test_check_permission_expiry_and_scoping_contract() -> None:
    """The module-level check honours expiry and path scoping — the same
    primitive the sandbox gates on, pinned here so a grant cannot silently
    become immortal or unscoped."""
    grant = PermissionGrant(
        grantee="g",
        read_paths=["/workspace", "/workspace/**"],
        write_paths=[],
        can_execute=True,
        allowed_commands=[],
        expires_at=time.time() + 60,
    )
    assert check_permission(grant, Action.READ, path="/workspace/src/x.py") is True
    assert check_permission(grant, Action.WRITE, path="/workspace/src/x.py") is False
    grant.expires_at = time.time() - 1
    assert check_permission(grant, Action.READ, path="/workspace/src/x.py") is False


# --- the denial is configuration, not a caller holding the object -----------


async def test_configured_denials_reach_the_admission_gate() -> None:
    """``TASK_POLICY_DENIED_PAIRS`` is what lets a deployed gate say no.

    Without a configuration surface the policy's deny set is only ever filled
    by test code: every shipped submission answers "allow", which is a gate in
    shape only. This walks the production chain — Settings entry -> policy ->
    ``TaskQueue.submit`` — and pins the refusal.
    """
    settings = Settings(task_policy_denied_pairs=["ops:artificer"])
    policy = InMemoryTaskAcceptancePolicy()
    assert apply_configured_denials(policy, settings.task_policy_denied_pairs) == 1
    queue = TaskQueue(acceptance_policy=policy)

    with pytest.raises(TaskPolicyDenied) as denied:
        await queue.submit(TaskCreate(description="ship it", agent_id="artificer"), user_id="ops")
    assert (denied.value.user_id, denied.value.agent_name) == ("ops", "artificer")
    assert queue._tasks == {}

    # Only the named pair is denied.
    assert (
        await queue.submit(TaskCreate(description="ship it"), user_id="alice")
    ).status == TaskStatus.QUEUED


def test_denial_entry_syntax_is_stated_once_and_fails_closed() -> None:
    """A malformed entry is configuration invalidity, never a dropped denial."""
    assert parse_denied_pair("ops:artificer") == ("ops", "artificer")
    # Splitting at the first colon keeps an agent id that spells like one.
    assert parse_denied_pair(" ops : svc:artificer ") == ("ops", "svc:artificer")
    for bad in ("", "ops", ":artificer", "ops:", "   ", "ops:   "):
        assert parse_denied_pair(bad) is None, bad

    with pytest.raises(ValidationError):
        Settings(task_policy_denied_pairs=["oops"])
    with pytest.raises(ValueError):
        apply_configured_denials(InMemoryTaskAcceptancePolicy(), ["ops:artificer", "oops"])
