"""#2315 — the task-acceptance gate is wired in every backend shape.

maistro-server's queue has consulted ``acceptance_policy`` on every submit
since the enforcement point moved to task admission. Demo mode's in-process
``LocalTaskBackend`` built its ``TaskQueue`` without one, so the same
(user, agent) denial the REST route enforced was silently absent behind the
hive engine. The engine now supplies the Container's policy instance (or a
local one of the same shape when there is no container), and the missions
route translates a refusal into 403 instead of a 500.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from maistro.security.task_policy import InMemoryTaskAcceptancePolicy, TaskPolicyDenied
from maistro.tasks.models import TaskCreate


class _DenyingPolicy:
    """Refuse every (user, agent) pair — the operator who filled the deny set."""

    def check_task_creation(self, user_id: str, agent_name: str) -> bool:
        return False

    def check_budget(
        self,
        user_id: str,
        priority_tier: str,
        token_budget: float | None = None,
        cost_budget: float | None = None,
        wall_clock_seconds: float | None = None,
    ) -> bool:
        return False


async def _no_exec(*_: Any, **__: Any) -> None:
    return None


async def test_local_backend_with_policy_refuses_denied_pair() -> None:
    """A denied (user, agent) pair raises before any receipt exists."""
    from adapters.task_backend import LocalTaskBackend

    policy = InMemoryTaskAcceptancePolicy()
    policy.deny_agent("ops", "artificer")
    backend = LocalTaskBackend(executor=_no_exec, acceptance_policy=policy)

    with pytest.raises(TaskPolicyDenied) as raised:
        await backend.submit(TaskCreate(description="ship it"), user_id="ops")
    assert raised.value.user_id == "ops"
    # The denial ran before admission state existed: nothing was minted.
    assert backend._queue._tasks == {}


async def test_local_backend_without_policy_admits_unconditionally() -> None:
    """Unwired policy means the deployment declined enforcement, not failure."""
    from adapters.task_backend import LocalTaskBackend

    backend = LocalTaskBackend(executor=_no_exec)
    rec = await backend.submit(TaskCreate(description="ship it"), user_id="ops")
    assert rec.id


async def test_local_backend_passes_the_policy_to_its_queue() -> None:
    """The queue must consult the caller's policy instance, not a copy."""
    from adapters.task_backend import LocalTaskBackend

    policy = _DenyingPolicy()
    backend = LocalTaskBackend(executor=_no_exec, acceptance_policy=policy)
    assert backend._queue._acceptance_policy is policy


def test_engine_policy_reads_through_the_agent_port_container() -> None:
    """With the bridge, demo mode shares the Container's policy instance."""
    from services.engine import EngineService

    policy = InMemoryTaskAcceptancePolicy()
    service = EngineService()
    service._agent_port = SimpleNamespace(container=SimpleNamespace(task_acceptance_policy=policy))
    assert service.task_acceptance_policy is policy


def test_engine_policy_without_a_container_supplies_a_local_gate() -> None:
    """No bridge is not a bypass: a stub-port engine still submits under a gate."""
    from services.engine import EngineService

    service = EngineService()
    service._agent_port = SimpleNamespace(container=None)
    policy = service.task_acceptance_policy
    assert isinstance(policy, InMemoryTaskAcceptancePolicy)
    # Fresh per construction — the deny set is empty until filled, and each
    # engine holds its own instance, not a shared global.
    other = EngineService()
    other._agent_port = SimpleNamespace(container=None)
    assert policy is not other.task_acceptance_policy


def test_a_policy_refused_mission_answers_403(admin_client, monkeypatch) -> None:
    """The missions route translates the refusal, it does not 500."""
    import routes.missions as missions_routes

    class _Engine:
        _backend = object()
        is_configured = True

        async def submit_task(self, *_a: Any, **_kw: Any) -> None:
            raise TaskPolicyDenied("testadmin", "artificer")

    monkeypatch.setattr(missions_routes, "get_engine", lambda: _Engine())

    r = admin_client.post("/v1/tasks", json={"name": "m", "description": "d"})
    assert r.status_code == 403
