"""Applicability and ``avoid_in`` enforcement at the store boundary (#2937).

A learning is an instruction interpolated into the agent's **system** prompt,
so the applicability a row declares must be enforced where the row is served:
``find_relevant`` and ``get_promoted`` on every backend, through the one
shared predicate (``persistence.learning_scope.learning_in_context``), the
same way ``matches_learning_scope`` keeps the backends from drifting on scope.
A row whose ``avoid_in`` matches the current task/tool context is not served
at all; a row with declared ``applicability`` matching nothing is not served;
a row with empty applicability (pre-M4B) is served exactly as before.

Same three-backend rule as ``test_backend_conformance``: a backend that skips
is a backend not proven, so PostgreSQL skips only when no server is
configured (see the persistence ``conftest``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest

from maistro.memory.exposure import MemoryExposureMode
from maistro.persistence.learning_scope import learning_in_context
from maistro.types.memory import Learning, LearningContext

pytest.importorskip("aiosqlite")
import aiosqlite

_ORG = "org-ctx"

_BACKENDS = ["memory", "sqlite", "postgres"]


def _learning(**overrides: Any) -> Learning:
    fields: dict[str, Any] = {
        "learning": "snapshot the volume before resizing it",
        "trigger_keys": ["volume"],
        "tool_name": "bash",
        "category": "storage",
        "org_id": _ORG,
    }
    fields.update(overrides)
    return Learning(**fields)


@pytest.fixture(params=_BACKENDS)
async def store(request: pytest.FixtureRequest, pg_pool: Any) -> AsyncIterator[Any]:
    """Yield one learning store per backend, declared AGENT_MANAGED.

    The write the promotion below performs is an agent-actor write, so the
    mode is declared rather than left fail-closed (ADR-057).
    """
    backend = request.param
    if backend == "memory":
        from maistro.memory.learnings.store import InMemoryLearningStore

        yield InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        return
    if backend == "sqlite":
        from maistro.persistence.sqlite_learnings import SqliteLearningStore

        conn = await aiosqlite.connect(":memory:")
        store = SqliteLearningStore(conn, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        await store.ensure_schema()
        try:
            yield store
        finally:
            await conn.close()
        return
    if pg_pool is None:
        pytest.skip("MAISTRO_TEST_PG_DSN is not set")
    from maistro.persistence.pg_learnings import PgLearningStore

    store = PgLearningStore(pg_pool, exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    await store.ensure_schema()
    yield store


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
@pytest.mark.ac("#2937/AC-1")
async def test_learning_whose_avoid_in_matches_the_context_is_not_served(store) -> None:
    """AC-1: a row the context excludes is not injected, on any backend.

    One parametrized test, both read paths: the active row through
    ``find_relevant`` (the matched block) and the promoted row through
    ``get_promoted`` (the promoted block). Fails without the enforcement:
    the keyword scorer ranks the row on its trigger key and serves it.
    """
    task_excluded = _learning(avoid_in=["migrations"])
    lid_task = await store.store(task_excluded)
    tool_excluded = _learning(
        tool_name="terraform",
        trigger_keys=["plan"],
        category="iac",
        avoid_in=["bash"],
    )
    lid_tool = await store.store(tool_excluded)
    assert lid_task is not None and lid_tool is not None

    # Active rows first: `find_relevant` serves `active` rows only, so the
    # controls below must run before the promotion flips the status.
    migrations_ctx = LearningContext(task_type="migrations")
    assert await store.find_relevant("volume resize", org_id=_ORG, context=migrations_ctx) == []
    bash_ctx = LearningContext(tools=("bash",))
    assert await store.find_relevant("terraform plan", org_id=_ORG, context=bash_ctx) == []

    # Control: the same rows are served when the context does not match their
    # avoid_in, so the filter excluded them for the declared reason and not
    # by accident.
    other_ctx = LearningContext(task_type="deploy", tools=("terraform",))
    assert [
        lr.id for lr in await store.find_relevant("volume resize", org_id=_ORG, context=other_ctx)
    ] == [lid_task]
    assert [
        lr.id for lr in await store.find_relevant("terraform plan", org_id=_ORG, context=other_ctx)
    ] == [lid_tool]

    # Promoted rows: the same exclusion on the promoted read path.
    assert (
        await store.promote_learning(lid_task, org_id=_ORG, validated_by="gauntlet-9") is not None
    )
    assert (
        await store.promote_learning(lid_tool, org_id=_ORG, validated_by="gauntlet-9") is not None
    )
    served = {lr.id for lr in await store.get_promoted(org_id=_ORG, context=migrations_ctx)}
    assert lid_task not in served, "the row says it must not be applied in migrations"
    served_tools = {lr.id for lr in await store.get_promoted(org_id=_ORG, context=bash_ctx)}
    assert lid_tool not in served_tools, "the row says it must not be applied with bash"
    served_other = {lr.id for lr in await store.get_promoted(org_id=_ORG, context=other_ctx)}
    assert served_other == {lid_task, lid_tool}


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
@pytest.mark.ac("#2937/AC-2")
async def test_declared_applicability_gates_injection_and_empty_preserves_it(store) -> None:
    """AC-2: no axis match -> no injection; empty applicability -> today.

    A row that declares where it applies is injectable only when the current
    context matches at least one declared (axis, value) pair. A pre-M4B row
    (empty ``applicability``) is served on every read exactly as before, and
    an unknown context (no values at all, or ``None``) keeps that behaviour
    for every row — that is what context-free callers rely on.
    """
    scoped = _learning(applicability={"task_types": ["deploy"]})
    lid_scoped = await store.store(scoped)
    unscoped = _learning(
        tool_name="terraform",
        trigger_keys=["plan"],
        category="iac",
    )
    lid_unscoped = await store.store(unscoped)
    tool_scoped = _learning(
        tool_name="pg_dump",
        trigger_keys=["dump"],
        category="db",
        applicability={"tools": ["bash"]},
    )
    lid_tool_scoped = await store.store(tool_scoped)
    assert lid_scoped is not None and lid_unscoped is not None and lid_tool_scoped is not None

    # Active rows first (find_relevant serves `active` rows only).
    # Declared applicability, no axis match: neither the task type nor the
    # tools the caller holds matches what the row declared.
    review_ctx = LearningContext(task_type="review")
    relevant = {
        lr.id
        for lr in await store.find_relevant("volume plan dump", org_id=_ORG, context=review_ctx)
    }
    assert lid_scoped not in relevant, "the row only applies to deploy tasks"
    assert lid_tool_scoped not in relevant, "the row only applies with bash"
    assert lid_unscoped in relevant, "a pre-M4B row keeps today's behaviour"

    # A declared axis that does match lets the row through.
    deploy_ctx = LearningContext(task_type="deploy")
    relevant_deploy = {
        lr.id
        for lr in await store.find_relevant("volume plan dump", org_id=_ORG, context=deploy_ctx)
    }
    assert lid_scoped in relevant_deploy

    # So does a match on the tools axis.
    bash_ctx = LearningContext(tools=("bash", "terraform"))
    relevant_bash = {
        lr.id for lr in await store.find_relevant("volume plan dump", org_id=_ORG, context=bash_ctx)
    }
    assert lid_tool_scoped in relevant_bash

    # An unknown context (``None`` or valueless) enforces nothing: the
    # promoter's context-free candidate enumeration must keep seeing
    # declared rows, or promotion silently loses candidates.
    assert {lr.id for lr in await store.find_relevant("volume plan dump", org_id=_ORG)} == {
        lid_scoped,
        lid_unscoped,
        lid_tool_scoped,
    }
    assert {
        lr.id
        for lr in await store.find_relevant(
            "volume plan dump", org_id=_ORG, context=LearningContext()
        )
    } == {lid_scoped, lid_unscoped, lid_tool_scoped}

    # Promoted rows: the same gate on the promoted read path.
    assert (
        await store.promote_learning(lid_scoped, org_id=_ORG, validated_by="gauntlet-9") is not None
    )
    assert (
        await store.promote_learning(lid_unscoped, org_id=_ORG, validated_by="gauntlet-9")
        is not None
    )
    promoted = {lr.id for lr in await store.get_promoted(org_id=_ORG, context=review_ctx)}
    assert lid_scoped not in promoted
    assert lid_unscoped in promoted
    assert {lr.id for lr in await store.get_promoted(org_id=_ORG, context=LearningContext())} == {
        lid_scoped,
        lid_unscoped,
    }


@pytest.mark.contract("behavioral")
@pytest.mark.scope("unit")
@pytest.mark.ac("#2937/AC-2")
def test_learning_in_context_predicate_rules() -> None:
    """The shared predicate's own edge rules, independent of any backend."""
    # Matching is exact and case-insensitive, never a substring probe: the
    # row names a context, not a keyword.
    row = Learning(avoid_in=["Migrations "])
    assert not learning_in_context(row, context=LearningContext(task_type="migrations"))
    assert learning_in_context(row, context=LearningContext(task_type="migration"))
    assert not learning_in_context(row, context=LearningContext(tools=("migrations",)))
    assert learning_in_context(row, context=LearningContext(tools=("bashx",)))

    # The same exactness on the applicability axes.
    scoped = Learning(applicability={"tools": ["Bash"]})
    assert learning_in_context(scoped, context=LearningContext(tools=("bash",)))
    assert not learning_in_context(scoped, context=LearningContext(tools=("bashx",)))

    # A declared axis the predicate cannot evaluate matches nothing: guessing
    # a match for an unverifiable constraint is how a scoped row leaks.
    foreign_axis = Learning(applicability={"orgs": ["org-ctx"]})
    assert not learning_in_context(
        foreign_axis, context=LearningContext(task_type="deploy", tools=("bash",))
    )

    # Empty declared lists declare nothing.
    empty_axis = Learning(applicability={"task_types": []})
    assert learning_in_context(empty_axis, context=LearningContext(task_type="review"))

    # An unknown context decides nothing (see the store-level tests).
    assert learning_in_context(Learning(avoid_in=["migrations"]), context=LearningContext())
