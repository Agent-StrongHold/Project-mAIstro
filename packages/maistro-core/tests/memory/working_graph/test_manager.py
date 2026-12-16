"""Manager lifecycle: one graph per Workspace, evictable, disposable (#776)."""

from __future__ import annotations

import inspect

import pytest

from maistro.memory.working_graph import (
    EmbeddedGraphBackend,
    WorkspaceWorkingMemoryManager,
)
from maistro.memory.working_graph.types import (
    GraphContext,
    WorkingMemoryError,
    WorkingMemoryHealth,
    WorkingMemoryStatus,
)

from .conftest import WORKSPACE_A, WORKSPACE_B


async def test_status_is_none_for_unknown_workspace() -> None:
    manager = WorkspaceWorkingMemoryManager(sources=[])
    assert await manager.status("no-such-workspace") is None


async def test_blank_workspace_id_is_refused() -> None:
    manager = WorkspaceWorkingMemoryManager(sources=[])
    try:
        await manager.graph("   ")
    except WorkingMemoryError:
        pass
    else:
        raise AssertionError("blank workspace_id must be refused")


async def test_lru_eviction_discards_oldest_graph() -> None:
    built: dict[str, EmbeddedGraphBackend] = {}

    def build(workspace_id: str) -> EmbeddedGraphBackend:
        backend = EmbeddedGraphBackend(workspace_id)
        built[workspace_id] = backend
        return backend

    manager = WorkspaceWorkingMemoryManager(sources=[], backend_factory=build, max_active_graphs=2)
    await manager.graph(WORKSPACE_A)
    await manager.graph(WORKSPACE_B)

    # Touch A so B becomes the least recently used, then force one eviction.
    await manager.graph(WORKSPACE_A)
    await manager.graph("ws-cccc")

    # The LRU-evicted projection is gone from the manager's map; the touched
    # one is still served. Eviction is disposal: the evicted graph's backend
    # holds nothing.
    assert await manager.status(WORKSPACE_B) is None
    assert await manager.status(WORKSPACE_A) is not None
    assert await built[WORKSPACE_B].counts() == (0, 0)


async def test_discard_clears_each_projection() -> None:
    manager = WorkspaceWorkingMemoryManager(
        sources=[],
        backend_factory=lambda workspace_id: EmbeddedGraphBackend(workspace_id),
        max_active_graphs=8,
    )
    await manager.graph(WORKSPACE_A)
    await manager.graph(WORKSPACE_B)

    await manager.discard(WORKSPACE_A)
    await manager.discard(WORKSPACE_B)
    assert await manager.status(WORKSPACE_A) is None
    assert await manager.status(WORKSPACE_B) is None


async def test_discard_of_unknown_workspace_reports_cold_not_error() -> None:
    manager = WorkspaceWorkingMemoryManager(sources=[])
    status = await manager.discard("never-existed")
    assert status.health is WorkingMemoryHealth.COLD
    assert status.backend == "none"


async def test_manager_mutation_contracts(caplog: pytest.LogCaptureFixture) -> None:
    # L55, L88 Mul_Div: keyword-only args; L58 default max_active_graphs==64; L89 limit==8; L90 hops==1
    with pytest.raises(TypeError):
        WorkspaceWorkingMemoryManager([])  # type: ignore[misc]
    default_mgr = WorkspaceWorkingMemoryManager(sources=[])
    assert default_mgr._max_active_graphs == 64
    sig_ctx = inspect.signature(WorkspaceWorkingMemoryManager.context)
    assert sig_ctx.parameters["limit"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig_ctx.parameters["limit"].default == 8
    assert sig_ctx.parameters["hops"].default == 1

    # L60 max_active_graphs < 1 (0 & -1 rejected, 1 accepted)
    for bad in (0, -1):
        with pytest.raises(ValueError, match="at least 1"):
            WorkspaceWorkingMemoryManager(sources=[], max_active_graphs=bad)
    one_mgr = WorkspaceWorkingMemoryManager(sources=[], max_active_graphs=1)
    assert one_mgr._max_active_graphs == 1

    # L101 & L106: healthy logs NO warning; DEGRADED ("degraded" < "healthy") with empty reason logs "no reason recorded";
    # UNAVAILABLE ("unavailable" > "healthy") with explicit reason logs explicit reason!
    class _StubGraph:
        def __init__(self, health: WorkingMemoryHealth, reason: str) -> None:
            self._health = health
            self._reason = reason

        async def context(self, query: str, *, limit: int, hops: int) -> GraphContext:
            return GraphContext(
                workspace_id="ws",
                query=query,
                health=self._health,
                degraded_reason=self._reason,
            )

        async def discard(self) -> WorkingMemoryStatus:
            return WorkingMemoryStatus(
                workspace_id="ws", health=WorkingMemoryHealth.COLD, backend="stub"
            )

        async def close(self) -> None:
            return None

    mgr = WorkspaceWorkingMemoryManager(sources=[], max_active_graphs=2)
    caplog.set_level("WARNING", logger="maistro.memory.working_graph.manager")

    mgr._graphs["ws-ok"] = _StubGraph(WorkingMemoryHealth.HEALTHY, "")  # type: ignore[assignment]
    caplog.clear()
    await mgr.context("ws-ok", "q")
    assert caplog.records == []

    mgr._graphs["ws-deg"] = _StubGraph(WorkingMemoryHealth.DEGRADED, "")  # type: ignore[assignment]
    caplog.clear()
    await mgr.context("ws-deg", "q")
    assert any("no reason recorded" in r.message for r in caplog.records)

    mgr._graphs["ws-unav"] = _StubGraph(WorkingMemoryHealth.UNAVAILABLE, "backend down")  # type: ignore[assignment]
    caplog.clear()
    await mgr.context("ws-unav", "q")
    assert any("backend down" in r.message for r in caplog.records)

    # L137 GtE_Eq & GtE_Is: when len(_graphs) > max_active_graphs (3 > 2), _evict_overflow still evicts down to < 2!
    assert len(mgr._graphs) == 3
    await mgr._evict_overflow()
    assert len(mgr._graphs) == 1
