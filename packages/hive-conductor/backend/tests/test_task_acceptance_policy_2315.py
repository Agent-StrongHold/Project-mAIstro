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
    """No bridge is not a bypass: a stub-port engine still submits under a gate.

    The instance is the thing under test, not merely its type. The earlier
    version of this test compared two *engines* and so passed while the engine
    handed out a fresh policy on every property access — a denial written
    through one access then vanished before the next, which is a gate shaped
    like a gate. Two accesses of the same engine must be the same object, and
    two different engines must still not share one global.
    """
    from services.engine import EngineService

    service = EngineService()
    service._agent_port = SimpleNamespace(container=None)
    policy = service.task_acceptance_policy
    assert isinstance(policy, InMemoryTaskAcceptancePolicy)
    # Stable across accesses on one engine: the deny set survives contact with
    # the queue that reads it.
    assert service.task_acceptance_policy is policy

    other = EngineService()
    other._agent_port = SimpleNamespace(container=None)
    assert policy is not other.task_acceptance_policy


async def test_engine_stub_denial_reaches_the_queue_that_admits() -> None:
    """The gate the engine installs is the gate the demo queue consults.

    Executed against the same wiring `EngineService` performs when it builds a
    ``LocalTaskBackend`` (``acceptance_policy=self.task_acceptance_policy``):
    a (user, agent) pair denied through the property must refuse the next
    submission, so the stub path cannot quietly answer "allow" forever.
    """
    from adapters.task_backend import LocalTaskBackend
    from services.engine import EngineService

    service = EngineService()
    service._agent_port = SimpleNamespace(container=None)
    service.task_acceptance_policy.deny_agent("ops", "artificer")

    backend = LocalTaskBackend(executor=_no_exec, acceptance_policy=service.task_acceptance_policy)
    assert backend._queue._acceptance_policy is service.task_acceptance_policy
    with pytest.raises(TaskPolicyDenied) as raised:
        await backend.submit(TaskCreate(description="ship it"), user_id="ops")
    assert raised.value.agent_name == "artificer"
    assert backend._queue._tasks == {}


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
