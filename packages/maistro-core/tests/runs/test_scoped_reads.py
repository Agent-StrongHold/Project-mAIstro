"""ScopedRunReader: Workspace-membership-scoped canonical Run reads (#1152).

Two principals, two Workspaces, a Run in each with a NodeRun and an Attempt.
A member reads the Run tree whoever initiated it; everyone else, and every
missing or mismatched id, gets one `RunNotVisible`.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from typing import Any

import aiosqlite
import pytest
from pydantic import ValidationError

import maistro.runs.scoped_reads as scoped_reads_mod
from maistro.graph import Graph, Node
from maistro.projects.scope_store import InMemoryProjectScopeStore, ProjectScopeStore
from maistro.runs.model import Attempt, NodeRun, Run
from maistro.runs.scoped_reads import RunNotVisible, ScopedRunReader
from maistro.runs.store import ArchivedPayloadUnavailable, InMemoryRunStore, RunStore
from maistro.workspaces import InMemoryWorkspaceStore, WorkspaceRole


@pytest.fixture(params=["memory", "sqlite"])
async def stores(request: pytest.FixtureRequest) -> Any:
    if request.param == "memory":
        projects = InMemoryProjectScopeStore()
        yield (
            InMemoryRunStore(project_store=projects),
            InMemoryWorkspaceStore(project_store=projects),
            projects,
        )
        return

    from maistro.projects.sqlite_scope_store import SqliteProjectScopeStore
    from maistro.runs.sqlite_store import SqliteRunStore
    from maistro.workspaces.sqlite_store import SqliteWorkspaceStore

    conn = await aiosqlite.connect(":memory:")
    try:
        sqlite_projects = SqliteProjectScopeStore(conn)
        await sqlite_projects.ensure_schema()
        workspaces = SqliteWorkspaceStore(conn, project_store=sqlite_projects)
        await workspaces.ensure_schema()
        runs = SqliteRunStore(conn, project_store=sqlite_projects)
        await runs.ensure_schema()
        yield runs, workspaces, sqlite_projects
    finally:
        await conn.close()


@dataclass
class _Tree:
    run: Run
    node_run: NodeRun
    attempt: Attempt


@dataclass
class _World:
    reader: ScopedRunReader
    runs: RunStore
    workspaces: Any
    projects: ProjectScopeStore
    a: _Tree
    b: _Tree


async def _tree(
    runs: RunStore, projects: ProjectScopeStore, workspace_id: str, actor: str
) -> _Tree:
    root = await projects.root_for_workspace(workspace_id)
    project = await projects.create(
        workspace_id=workspace_id, parent_project_id=root.project_id, name="Work"
    )
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project.project_id,
        name="scoped",
        nodes=[Node(node_id="node-1", node_type="agent")],
    )
    run = await runs.create_run(graph, actor_principal_id=actor)
    node_run = await runs.create_node_run(run.run_id, node_id="node-1")
    attempt = await runs.create_attempt(node_run.node_run_id)
    return _Tree(run, node_run, attempt)


@pytest.fixture
def stores_kind(request: pytest.FixtureRequest) -> str:
    """The `stores` fixture param, so pins can match what the store can expose."""
    return request.node.callspec.params["stores"]


@pytest.fixture
async def world(stores: Any) -> _World:
    runs, workspaces, projects = stores
    ws_a = await workspaces.create(creator_user_id="alice", name="A")
    ws_b = await workspaces.create(creator_user_id="bob", name="B")
    await workspaces.set_membership(ws_a.workspace_id, user_id="carol", role=WorkspaceRole.MEMBER)
    return _World(
        reader=ScopedRunReader(runs, workspaces, projects),
        runs=runs,
        workspaces=workspaces,
        projects=projects,
        a=await _tree(runs, projects, ws_a.workspace_id, "alice"),
        b=await _tree(runs, projects, ws_b.workspace_id, "bob"),
    )


@pytest.mark.parametrize("reader", ["alice", "carol"])
async def test_a_member_reads_the_whole_run_tree_whoever_initiated_it(
    world: _World, reader: str
) -> None:
    a = world.a
    got = world.reader

    assert (await got.get_run(a.run.run_id, principal_id=reader)).run_id == a.run.run_id
    assert [n.node_run_id for n in await got.list_node_runs(a.run.run_id, principal_id=reader)] == [
        a.node_run.node_run_id
    ]
    node_run = await got.get_node_run(a.run.run_id, a.node_run.node_run_id, principal_id=reader)
    assert node_run.node_run_id == a.node_run.node_run_id
    attempt = await got.get_attempt(a.run.run_id, a.attempt.attempt_id, principal_id=reader)
    assert attempt.attempt_id == a.attempt.attempt_id
    attempts = await got.list_attempts(a.run.run_id, a.node_run.node_run_id, principal_id=reader)
    assert [item.attempt_id for item in attempts] == [a.attempt.attempt_id]


async def test_recent_discovery_uses_membership_not_actor(world: _World) -> None:
    assert await world.reader.list_recent_runs(world.a.run.workspace_id, principal_id="carol") == [
        world.a.run
    ]
    refusals = []
    for workspace, principal in (
        (world.b.run.workspace_id, "alice"),
        ("missing", "alice"),
        (world.a.run.workspace_id, ""),
    ):
        with pytest.raises(RunNotVisible) as caught:
            await world.reader.list_recent_runs(workspace, principal_id=principal)
        refusals.append(str(caught.value))
    assert len(set(refusals)) == 1


async def test_recent_discovery_refilters_rows_answered_out_of_scope(
    world: _World,
) -> None:
    """A store that stops pre-filtering by Workspace cannot leak a foreign Run.

    `list_recent_runs` re-checks every row's Workspace itself: the reader,
    not the store, is the boundary. No shipped store answers discovery out
    of scope (admission refuses cross-Workspace graphs, and every store
    filters before pagination), so the test wraps one — a store that drops
    the filter must lose nothing but the foreign row it leaks, and the
    member still sees exactly their own history.
    """

    class UnscopedStore:
        """Answers every stored Run for every Workspace, as if scopeless."""

        def __init__(self, inner: RunStore, runs: list[Run]) -> None:
            self._inner = inner
            self._runs = runs

        async def list_recent_runs(
            self, workspace_id: str, *, limit: int = 100, offset: int = 0
        ) -> list[Run]:
            del workspace_id, limit, offset
            return [await self._inner.get_run(run.run_id) for run in self._runs]

    # Carol belongs to BOTH Workspaces, so Project admission would admit the
    # foreign row too: the only filter left to drop it is the row's own
    # Workspace check. The reader — not the store — is the boundary.
    await world.workspaces.set_membership(
        world.b.run.workspace_id, user_id="carol", role=WorkspaceRole.MEMBER
    )
    reader = ScopedRunReader(
        UnscopedStore(world.runs, [world.a.run, world.b.run]),
        world.workspaces,
        world.projects,
    )
    visible = await reader.list_recent_runs(world.a.run.workspace_id, principal_id="carol")
    assert [run.run_id for run in visible] == [world.a.run.run_id]


async def _denials(reader: ScopedRunReader, tree: _Tree, principal: str) -> list[RunNotVisible]:
    run_id = tree.run.run_id
    calls = [
        reader.get_run(run_id, principal_id=principal),
        reader.list_node_runs(run_id, principal_id=principal),
        reader.get_node_run(run_id, tree.node_run.node_run_id, principal_id=principal),
        reader.get_attempt(run_id, tree.attempt.attempt_id, principal_id=principal),
        reader.list_attempts(run_id, tree.node_run.node_run_id, principal_id=principal),
    ]
    denied = []
    for call in calls:
        with pytest.raises(RunNotVisible) as caught:
            await call
        denied.append(caught.value)
    return denied


def _shape(error: RunNotVisible) -> tuple[type, str, bool]:
    return type(error), str(error), error.__context__ is None and error.__cause__ is None


async def test_a_non_member_is_denied_every_read_like_a_missing_id(world: _World) -> None:
    foreign = await _denials(world.reader, world.b, "alice")
    missing_tree = _Tree(
        world.a.run.model_copy(update={"run_id": "missing-run"}),
        world.a.node_run.model_copy(update={"node_run_id": "missing-node-run"}),
        world.a.attempt.model_copy(update={"attempt_id": "missing-attempt"}),
    )
    missing = await _denials(world.reader, missing_tree, "bob")

    assert [_shape(error) for error in foreign] == [_shape(error) for error in missing]
    assert {_shape(error) for error in foreign} == {(RunNotVisible, "Run not found", True)}


@pytest.mark.parametrize("principal", ["", "   "])
async def test_a_blank_principal_is_denied(world: _World, principal: str) -> None:
    await _denials(world.reader, world.a, principal)


async def test_child_ids_from_another_run_are_denied_under_a_visible_run(world: _World) -> None:
    a, b = world.a, world.b
    reader = world.reader

    with pytest.raises(RunNotVisible):
        await reader.get_node_run(a.run.run_id, b.node_run.node_run_id, principal_id="alice")
    with pytest.raises(RunNotVisible):
        await reader.get_attempt(a.run.run_id, b.attempt.attempt_id, principal_id="alice")
    with pytest.raises(RunNotVisible):
        await reader.list_attempts(a.run.run_id, b.node_run.node_run_id, principal_id="alice")
    with pytest.raises(RunNotVisible):
        await reader.get_node_run(a.run.run_id, "missing-node-run", principal_id="alice")
    with pytest.raises(RunNotVisible):
        await reader.get_attempt(a.run.run_id, "missing-attempt", principal_id="alice")


async def test_a_run_whose_project_is_not_in_its_workspace_is_denied(
    world: _World, stores: Any
) -> None:
    _runs, workspaces, _projects = stores
    elsewhere = ScopedRunReader(world.runs, workspaces, InMemoryProjectScopeStore())

    with pytest.raises(RunNotVisible):
        await elsewhere.get_run(world.a.run.run_id, principal_id="alice")


async def test_the_container_reader_scopes_the_containers_own_stores() -> None:
    from maistro.container import create_container
    from maistro.types import AgentConfig

    container = await create_container(AgentConfig(router_api_key="test-key"))
    reader = container.run_reader
    assert reader.run_store is container.run_store
    assert reader.workspace_store is container.workspace_store
    assert reader.project_store is container.project_scope_store

    workspace = await container.workspace_store.create(creator_user_id="alice", name="A")
    tree = await _tree(
        container.run_store, container.project_scope_store, workspace.workspace_id, "alice"
    )
    assert (await reader.get_run(tree.run.run_id, principal_id="alice")).run_id == tree.run.run_id
    with pytest.raises(RunNotVisible):
        await reader.get_run(tree.run.run_id, principal_id="bob")


async def test_get_runs_returns_only_the_visible_runs(world: _World) -> None:
    ids = [world.a.run.run_id, world.b.run.run_id, "missing-run", world.a.run.run_id]

    assert list(await world.reader.get_runs(ids, principal_id="carol")) == [world.a.run.run_id]
    assert list(await world.reader.get_runs(ids, principal_id="bob")) == [world.b.run.run_id]
    assert await world.reader.get_runs(ids, principal_id=" ") == {}


class _ProjectsFiledElsewhere(InMemoryProjectScopeStore):
    """Answers every Project as belonging to another Workspace."""

    def __init__(self, inner: ProjectScopeStore) -> None:
        super().__init__()
        self._inner = inner

    async def get(self, project_id: str) -> Any:
        project = await self._inner.get(project_id)
        return None if project is None else project.model_copy(update={"workspace_id": "other"})


async def test_a_run_whose_project_is_filed_in_another_workspace_is_denied(
    world: _World, stores: Any
) -> None:
    _runs, workspaces, projects = stores
    reader = ScopedRunReader(world.runs, workspaces, _ProjectsFiledElsewhere(projects))

    with pytest.raises(RunNotVisible):
        await reader.get_run(world.a.run.run_id, principal_id="alice")
    assert await reader.get_runs([world.a.run.run_id], principal_id="alice") == {}


async def test_membership_revoked_after_listing_denies_the_read(world: _World) -> None:
    workspaces = world.reader.workspace_store
    workspace_id = world.a.run.workspace_id
    listed = workspaces.list_for_user

    async def list_then_revoke(user_id: str) -> Any:
        found = await listed(user_id)
        await workspaces.remove_membership(workspace_id, user_id=user_id)
        return found

    workspaces.list_for_user = list_then_revoke  # type: ignore[method-assign]

    with pytest.raises(RunNotVisible) as caught:
        await world.reader.get_run(world.a.run.run_id, principal_id="carol")
    assert caught.value.__context__ is None


def _unreadable(world: _World, broken: dict[str, Exception]) -> None:
    """Make `get_run` raise for the given ids, as an unhydratable row would."""
    get_run = world.runs.get_run

    async def failing_get_run(run_id: str) -> Run | None:
        if run_id in broken:
            raise broken[run_id]
        return await get_run(run_id)

    world.runs.get_run = failing_get_run  # type: ignore[method-assign]


def _invalid_payload() -> Exception:
    try:
        Run.model_validate({})
    except ValidationError as exc:
        return exc
    raise AssertionError("an empty payload validated")


async def test_an_unreadable_stored_run_is_denied_like_a_missing_one(world: _World) -> None:
    b = world.b.run.run_id
    _unreadable(world, {b: ArchivedPayloadUnavailable(b, "runs/" + "0" * 64)})

    with pytest.raises(RunNotVisible) as foreign:
        await world.reader.get_run(b, principal_id="alice")
    with pytest.raises(RunNotVisible) as missing:
        await world.reader.get_run("missing-run", principal_id="alice")

    assert _shape(foreign.value) == _shape(missing.value) == (RunNotVisible, "Run not found", True)


async def test_get_runs_skips_an_unreadable_run_and_keeps_the_rest(world: _World) -> None:
    a, b = world.a.run.run_id, world.b.run.run_id
    _unreadable(world, {b: _invalid_payload()})

    assert list(await world.reader.get_runs([b, a], principal_id="bob")) == []
    assert list(await world.reader.get_runs([b, a], principal_id="alice")) == [a]


class _CountingRunStore:
    """Wraps a `RunStore`, recording how far `get_run` reads ever overlap.

    Two windows are tracked. `dispatched` brackets the real store call: a
    second increment can only land while an earlier read is suspended inside
    the wrapped store -- for `SqliteRunStore` that is its first
    `aiosqlite.Connection.execute`, queued to the connection's worker.
    `scheduled` counts reads set in motion before a cooperative yield, the
    deepest window `InMemoryRunStore` offers: its `get_run` is a synchronous
    dict hit with no await point of its own, so the `sleep(0)` there stands
    in for the suspension a durable store provides itself.
    """

    def __init__(self, inner: RunStore) -> None:
        self._inner = inner
        self.lookups = 0
        self.dispatched = 0
        self.max_dispatched = 0
        self.scheduled = 0
        self.max_scheduled = 0

    async def get_run(self, run_id: str, *, principal_id: str | None = None) -> Run | None:
        self.lookups += 1
        self.scheduled += 1
        self.max_scheduled = max(self.max_scheduled, self.scheduled)
        try:
            await asyncio.sleep(0)
            self.dispatched += 1
            self.max_dispatched = max(self.max_dispatched, self.dispatched)
            try:
                return await self._inner.get_run(run_id)
            finally:
                self.dispatched -= 1
        finally:
            self.scheduled -= 1


async def test_get_runs_overlaps_the_page_lookups_instead_of_serializing_them(
    world: _World,
    stores_kind: str,
) -> None:
    """One batched page must not wait on one `get_run` round trip per row (#1333).

    The Recent Runs list hands the reader a whole page (up to 100 rows over a
    durable store); the per-row canonical lookups are independent, so they
    overlap. Pinned against the sequential regression, under which the store
    never observes two reads in flight. Dedup happens before lookup: the
    duplicate id costs one store read, not two.
    """
    counting = _CountingRunStore(world.runs)
    reader = ScopedRunReader(counting, world.reader.workspace_store, world.reader.project_store)
    page = [
        world.a.run.run_id,
        world.b.run.run_id,
        "missing-run",
        world.a.run.run_id,
    ]

    found = await reader.get_runs(page, principal_id="bob")

    assert list(found) == [world.b.run.run_id]
    assert counting.lookups == len(set(page))
    if stores_kind == "sqlite":
        # Real reads, not merely scheduled coroutines: read two was dispatched
        # into the store while read one was already suspended inside it, at
        # its own aiosqlite await. The page's store calls overlap and pipeline
        # through the connection worker instead of waiting on one full round
        # trip per row.
        assert counting.max_dispatched >= 2
    else:
        assert counting.max_scheduled >= 2
    assert counting.dispatched == 0
    assert counting.scheduled == 0


@pytest.mark.asyncio
async def test_scoped_reads_mutation_contracts(world: _World) -> None:
    # L38 _LOOKUPS_IN_FLIGHT == 16 & L61/L75/L78/L82/L87/L93/L107 keyword-only principal_id + limit=100
    assert scoped_reads_mod._LOOKUPS_IN_FLIGHT == 16
    assert inspect.signature(ScopedRunReader.list_recent_runs).parameters["limit"].default == 100
    for method in (
        ScopedRunReader.list_recent_runs,
        ScopedRunReader.get_run,
        ScopedRunReader.list_node_runs,
        ScopedRunReader.get_node_run,
        ScopedRunReader.list_attempts,
        ScopedRunReader.get_attempt,
        ScopedRunReader.get_runs,
    ):
        assert (
            inspect.signature(method).parameters["principal_id"].kind
            is inspect.Parameter.KEYWORD_ONLY
        )

    # L177 (or vs and): non-string principal_id AND blank string principal_id both return empty frozenset
    assert await world.reader._member_workspace_ids(123) == frozenset()  # type: ignore[arg-type]
    assert await world.reader._member_workspace_ids("   ") == frozenset()

    # L71 (== vs >=): list_recent_runs drops a foreign run with lexicographically larger workspace_id
    # even when the caller is a member of both workspaces
    await world.workspaces.set_membership(
        world.b.run.workspace_id, user_id="alice", role=WorkspaceRole.MEMBER
    )
    low_run, high_run = sorted([world.a.run, world.b.run], key=lambda r: r.workspace_id)

    class _LeakyListStore(InMemoryRunStore):
        async def list_recent_runs(
            self, workspace_id: str, *, limit: int = 100, offset: int = 0
        ) -> list[Run]:
            return [high_run]

    leaky_reader = ScopedRunReader(
        _LeakyListStore(project_store=world.projects), world.workspaces, world.projects
    )
    assert await leaky_reader.list_recent_runs(low_run.workspace_id, principal_id="alice") == []

    # L174 (== vs <=): _admits returns False when project.workspace_id < run.workspace_id
    mismatched_run = high_run.model_copy(update={"project_id": low_run.project_id})
    assert await world.reader._admits(mismatched_run, "alice") is False
