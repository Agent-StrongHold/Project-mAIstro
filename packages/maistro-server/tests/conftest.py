"""Maistro Server — shared test fixtures."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Iterator

import pytest

os.environ.setdefault("MAISTRO_DRY_RUN", "1")
# Provider keys persist under this directory. Tests must not write the
# developer's real home, and each process gets its own store.
os.environ.setdefault("MAISTRO_DATA_DIR", tempfile.mkdtemp(prefix="maistro-test-data-"))
# Above the declared security floor (SPEC-082226-2a10); the suite states the
# unsafe/dev override rather than being exempted from the check.
os.environ.setdefault("ALLOW_UNSAFE_RESOURCE_OVERRIDES", "true")
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "6000")
os.environ.setdefault("RATE_LIMIT_BURST", "1000")


@pytest.fixture(autouse=True)
def _reset_singletons() -> Iterator[None]:
    from maistro.config.settings import get_settings, set_yaml_config

    # The worker lifespan now loads the operator YAML itself (#1880), so any
    # test that enters the real lifespan sets the process-wide YAML singleton.
    # Leave each test the fresh-worker state it would have in its own process;
    # a leaked singleton would shadow the env fallbacks `_validate_startup`
    # (and the loader itself) are specified against.
    set_yaml_config(None)

    get_settings.cache_clear()

    yield

    set_yaml_config(None)

    import maistro.tasks.queue as queue_module

    queue_module._queue = None

    import maistro.tools.sandbox.server as sandbox_server

    sandbox_server._containers.clear()

    import maistro.observability.tracing as tracing_module

    tracing_module._langfuse = None
    tracing_module._langfuse_checked = False

    import maistro_server.main as main_module

    main_module._runner = None


@pytest.fixture(autouse=True)
def _disable_auth_requirement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REQUIRE_AUTH", "false")


@pytest.fixture()
def task_queue():
    from maistro.tasks.queue import TaskQueue

    return TaskQueue()


@pytest.fixture()
def mock_executor():
    from maistro.agents.types import ConductorOutput, PlanOutput, SubTask

    async def executor(task):
        return ConductorOutput(
            plan=PlanOutput(
                summary=f"[TEST] Plan for: {task.description}",
                subtasks=[SubTask(title="Test task", description=task.description)],
            ),
            final_answer=f"[TEST] Done: {task.description}",
            success=True,
        )

    return executor
