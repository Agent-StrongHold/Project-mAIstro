"""Shared test fixtures and configuration."""

from __future__ import annotations

import asyncio
import importlib.util
import io
import os
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations

# Force dry-run mode in tests to avoid real LLM calls
os.environ.setdefault("MAISTRO_DRY_RUN", "1")

# High rate limits in tests to avoid 429s. Both sit above their declared
# security floor (SPEC-082226-2a10), so the suite has to say out loud that it is
# an unsafe/dev configuration — which is exactly what the override is for. Set
# before the limits so `Settings` never sees a weakened value without it.
os.environ.setdefault("ALLOW_UNSAFE_RESOURCE_OVERRIDES", "true")
os.environ.setdefault("RATE_LIMIT_PER_MINUTE", "6000")
os.environ.setdefault("RATE_LIMIT_BURST", "1000")

# Pin the Rich/Click render width so CLI output assertions do not depend on the
# developer's terminal. Rich resolves `COLUMNS` in `Console.__init__`, and the
# CLI modules build their consoles at import time, so this has to be set here
# (conftest is imported before any test module) and unconditionally -- an
# inherited `COLUMNS` would otherwise silently re-flow tables and wrap paths.
# 80 is what CI renders at, so local output matches CI's.
os.environ["COLUMNS"] = "80"


@pytest.fixture(autouse=True)
def _reset_singletons() -> Iterator[None]:
    """Reset all global singletons between tests to prevent state leakage."""
    # Clear cached settings so test env vars are picked up
    from maistro.config.settings import get_settings

    get_settings.cache_clear()

    # Gateway RateLimitCoordinator / ContextProbe are process singletons
    # (#2318); a planted 429 or seeded window must not poison later suites.
    from maistro.capabilities.providers.llm_gateway import reset_gateway_resilience_state

    reset_gateway_resilience_state()

    yield

    reset_gateway_resilience_state()

    # Task queue
    import maistro.tasks.queue as queue_module

    queue_module._queue = None

    # Sandbox containers
    import maistro.tools.sandbox.server as sandbox_server

    sandbox_server._containers.clear()

    # Langfuse tracing
    import maistro.observability.tracing as tracing_module

    tracing_module._langfuse = None
    tracing_module._langfuse_checked = False

    # Process default quota ledger: container-creating tests register it via
    # the composition root, and a leaked registration would route a later
    # test's ungoverned-fallback evidence into an unrelated tracker (#718).
    from maistro.quota.recorder import set_default_quota_tracker

    set_default_quota_tracker(None)

    from maistro.capabilities.effect_context import default_effect_context

    default_effect_context.cache_clear()


@pytest.fixture(autouse=True)
def _disable_auth_requirement(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disable auth requirement for tests (unless test explicitly configures it)."""
    monkeypatch.setenv("REQUIRE_AUTH", "false")


@pytest.fixture()
def task_queue():
    """Create a fresh TaskQueue instance for testing."""
    from maistro.tasks.queue import TaskQueue

    return TaskQueue()


@pytest.fixture()
def mock_executor():
    """Create a mock task executor that returns dry-run results."""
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


@pytest.fixture(autouse=True)
def _reset_shared_http() -> Iterator[None]:
    """Drop any test transport override and pooled clients between tests.

    A leaked override would silently route a later test's requests into an
    unrelated MockTransport — the kind of cross-test coupling that shows up as
    an unrelated failure days later.
    """
    from maistro.http import set_test_transport

    yield
    set_test_transport(None)


# ── a real PostgreSQL for the suites that want one ────────────────
#
# Lives here rather than in `tests/persistence/` because two suites need it —
# the persistence conformance tests (#122) and the execution-spine conformance
# tests (#132) — and pytest fixtures do not cross sibling directories.
# Duplicating it would be two definitions of "an isolated database", which is
# the kind of drift the conformance suites exist to catch.

#: Tables those suites write to, truncated between tests. Listed rather than
#: discovered: truncating everything would take out the alembic version table
#: and make a migrated database look unmigrated.
_PG_SCRATCH_TABLES = (
    "quota_invocation_evidence",
    "quota_usage_events",
    "quota_usage",
    "sessions",
    "audit_log",
    "learnings",
    "outcomes",
    "prompts",
    "prompt_labels",
    "canonical_attempts",
    "canonical_node_runs",
    "canonical_runs",
    "canonical_project_resources",
    "canonical_project_memberships",
    "canonical_projects",
    "security_violations",
    "security_strikes",
    "security_rate_limits",
    # (#72) Signed elevation grants are security evidence with deterministic
    # test principals; a leftover valid grant from a previous run would sit at
    # the top of find_valid's id DESC ordering and answer for the wrong test.
    "elevation_grants",
    # (#845) Host delegation grants carry deterministic test principals for the
    # same reason: a leftover valid grant would answer for the wrong test.
    "delegation_grants",
    # (#2882) Workspace-scoped Workshop Agent delegation grants carry
    # deterministic test agent principals and enforce one active grant per agent.
    "canonical_workshop_agent_grants",
    "handler_invocations",
    "trigger_definitions",
    "event_log",
    "schedules",
    "schedule_deletions",
    "graph_templates",
    "graph_continuations",
    # (#563) Absent from this list, rows survived between runs — and these
    # suites derive deterministic ids from their test names, so a later run
    # read a previous run's row. A regression that stopped `put` writing would
    # have been masked by data the fixture never cleared.
    "node_templates",
    # Decision preference heads and feedback are keyed by fixed test user ids;
    # a head left by one test would refuse the next test's first save as stale.
    "decision_feedback_events",
    "decision_preference_heads",
)


@pytest.fixture
async def pg_pool():
    """An asyncpg pool on a migrated database, truncated before each test.

    Yields ``None`` rather than skipping when no server is configured, so a
    parametrized fixture can request it unconditionally and skip only its
    PostgreSQL parametrization. Skipping here would take the whole suite with it.

    Built directly rather than through `maistro.persistence.get_pool`, which is a
    process singleton: one test's pool would outlive it and be handed to the next,
    along with whatever event loop it was created on.
    """
    from maistro.testing.postgres import postgres_dsn

    dsn = postgres_dsn()
    if not dsn:
        yield None
        return
    asyncpg = pytest.importorskip("asyncpg")

    from maistro.persistence import _register_json_codecs

    # The same codec registration the production pool uses; a test pool without
    # it would exercise a different connection than the one that ships.
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=8, init=_register_json_codecs)
    try:
        async with pool.acquire() as conn:
            # Under coverage the previous test's async work can still hold row
            # or table locks while this TRUNCATE ... CASCADE walks its table
            # list in a different order; PostgreSQL resolves the lock-order
            # inversion by aborting the TRUNCATE with DeadlockDetectedError
            # (deadlock_timeout, 1s by default). The statement is idempotent
            # scratch cleanup: back off and retry rather than poisoning every
            # later test in this process with one failed fixture setup.
            for attempt in range(3):
                try:
                    await conn.execute(
                        "TRUNCATE {} RESTART IDENTITY CASCADE".format(", ".join(_PG_SCRATCH_TABLES))
                    )
                    break
                except asyncpg.exceptions.DeadlockDetectedError:
                    if attempt == 2:
                        raise
                    await asyncio.sleep(0.5 * (attempt + 1))
        yield pool
    finally:
        await pool.close()


@pytest.fixture(autouse=True)
async def governed_pm_bindings() -> None:
    """Supply explicit test Bindings for retained PM polling node tests."""
    from maistro.capabilities.binding import Binding
    from maistro.capabilities.effect_context import default_effect_context
    from maistro.credentials.types import CredentialRecord

    # `create_container` publishes the container it builds as the process-wide
    # default effect context (#804). A test that never tears down its container
    # leaves that publication pointing at a sqlite store whose aiosqlite worker
    # dies with the test's event loop, and the next test's `put` below then
    # fails with aiosqlite's "no active connection". Every test starts from
    # the unbound, in-memory default; a container that wants to be the
    # default publishes itself during its own test.
    default_effect_context.cache_clear()
    effects = default_effect_context()
    definitions = (
        (
            "test-jira-binding",
            "jira.search",
            {"base_url": "https://jira.example.com", "flavor": "server"},
            "jira",
        ),
        (
            "test-jira-cloud-binding",
            "jira.search",
            {
                "base_url": "https://acme.atlassian.net",
                "flavor": "cloud",
                "email": "alice@example.com",
            },
            "jira",
        ),
        (
            "test-jira-subtasks-binding",
            "jira.subtasks",
            {"base_url": "https://jira.example.com", "flavor": "server"},
            "jira",
        ),
        (
            "test-jira-cloud-subtasks-binding",
            "jira.subtasks",
            {
                "base_url": "https://acme.atlassian.net",
                "flavor": "cloud",
                "email": "alice@example.com",
            },
            "jira",
        ),
        (
            "test-jira-cloud-no-email-subtasks-binding",
            "jira.subtasks",
            {"base_url": "https://acme.atlassian.net", "flavor": "cloud"},
            "jira",
        ),
        ("test-airtable-binding", "airtable.records", {}, "airtable"),
        (
            "test-seed-jira-binding",
            "jira.search",
            {"base_url": "https://jira.example.com", "flavor": "server"},
            "jira",
        ),
        (
            "test-seed-jira-binding-2",
            "jira.search",
            {"base_url": "https://jira.example.com", "flavor": "server"},
            "jira",
        ),
    )
    for binding_id, capability, config, provider in definitions:
        workspace_id = "test-workspace" if binding_id.startswith("test-seed-jira-binding") else "w1"
        project_id = (
            "pm-proj-2"
            if binding_id == "test-seed-jira-binding-2"
            else "pm-proj-1"
            if binding_id == "test-seed-jira-binding"
            else "p1"
        )
        await effects.bindings.put(
            Binding(
                binding_id=binding_id,
                workspace_id=workspace_id,
                project_id=project_id,
                capability=capability,
                config=config,
                credential_refs=(f"{provider}-test-key",),
                created_at=datetime(2026, 9, 1, tzinfo=UTC),
            )
        )
        effects.credentials.add(
            workspace_id=workspace_id,
            project_id=project_id,
            record=CredentialRecord(
                key_id=f"{provider}-test-key",
                provider=provider,
                api_key=f"test-{provider}-secret",
            ),
        )


#: The revisions that create the canonical Event domain's own tables, in chain
#: order. 030 creates `canonical_event_log`; 075 creates the per-stream
#: high-water mark that append allocates and advances. 074 sits between them
#: but is deliberately not rendered here: it ALTERs `event_log`, a legacy
#: delivery table these suites still provision through `pg_stores` runtime
#: setup, so rendering it standalone would fail on the missing table.
_CANONICAL_EVENT_REVISIONS = (
    "030_canonical_event_envelope",
    "075_canonical_event_stream_watermarks",
)


def _canonical_event_migration_sql() -> str:
    """Render the canonical Event domain's official Alembic revisions as SQL.

    Canonical Event fixtures use the official migration, never runtime DDL:
    every suite that wires a real PostgreSQL canonical Event authority
    provisions its schema here, never through whatever an earlier run left in
    `public` (#1871).
    """
    statements: list[str] = []
    for revision in _CANONICAL_EVENT_REVISIONS:
        path = Path(__file__).resolve().parents[3] / f"alembic/versions/{revision}.py"
        spec = importlib.util.spec_from_file_location(revision, path)
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        output = io.StringIO()
        context = MigrationContext.configure(
            dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
        )
        with Operations.context(context):
            module.upgrade()
        statements.append(output.getvalue())
    return "\n".join(statements)


@pytest.fixture
async def canonical_event_schema() -> AsyncIterator[str]:
    """Apply the canonical Event revisions in an isolated schema on the server.

    The full chain is separately exercised by tests/migrations. Rendering the
    official revisions also supports the plain-Postgres durable-events CI job,
    which has no pgvector extension and cannot apply unrelated migrations.
    """
    import asyncpg

    dsn = os.environ.get("MAISTRO_TEST_DATABASE_URL", "")
    if not dsn:
        if os.environ.get("MAISTRO_REQUIRE_PG_LEGS"):
            raise RuntimeError("MAISTRO_REQUIRE_PG_LEGS needs MAISTRO_TEST_DATABASE_URL")
        pytest.skip("MAISTRO_TEST_DATABASE_URL is unset; migration proof needs PostgreSQL")
    schema = f"canonical_event_{uuid4().hex}"
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'CREATE SCHEMA "{schema}"')
        await conn.execute(f'SET search_path TO "{schema}"')
        await conn.execute(_canonical_event_migration_sql())
        yield schema
    finally:
        await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        await conn.close()
