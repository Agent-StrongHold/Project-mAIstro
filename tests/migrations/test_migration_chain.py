"""The alembic chain must apply to an empty PostgreSQL database (#177).

For a long time it could not: migration 003 declared foreign keys to `orgs.id`
and `teams.id`, and because alembic runs the chain under transactional DDL, 003
failing rolled 001 and 002 back with it. A fresh database ended with **zero**
tables, at the first command of every documented Postgres setup path. The fix
that landed created those two scope tables in 003 itself.

That made the chain apply and left the product unable to write: nothing
populated `orgs`, so the only `org_id` the Design Studio supplies failed the
key on every insert (#326). Migration 024 drops both constraints and both
tables — `org` and `team` are soft scope axes (ADR-068), which is what every
other table in this schema already assumed — so `orgs` and `teams` are absent
from `EXPECTED_TABLES` below, and their absence is the assertion.

It went unnoticed because nothing ever ran it: no workflow had a `postgres`
service, and the synchronous driver alembic needs was declared nowhere, so the
chain died with `ModuleNotFoundError` before it could reach the real error. A
migration chain that has never been applied has never been able to fail a
build. This suite is the half that keeps that from recurring — it asserts on
the **live catalog** rather than on the migration source, so it also sees a
future migration that reintroduces the shape.

Needs a real server and skips without one, so `MAISTRO_TEST_DATABASE_URL` is
what makes it run; `ci.yml`'s `postgres` job sets it against the same service
it already applies the chain to. Skipping when it is unset is deliberate — the
alternative is a suite that cannot run on a laptop — but the skip is exactly
what let the original bug survive, so the CI wiring is the part that matters.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path
from typing import ClassVar

import pytest

ROOT = Path(__file__).resolve().parents[2]
DATABASE_URL = os.environ.get("MAISTRO_TEST_DATABASE_URL", "")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="MAISTRO_TEST_DATABASE_URL is unset; these need a real PostgreSQL server",
)

#: Every table the chain is expected to leave behind, `alembic_version` aside.
#: Spelled out rather than counted: a count still passes when one table is
#: dropped and another added, which is precisely the change that wants reading.
EXPECTED_TABLES = frozenset(
    {
        "agents",
        "asset_definitions",
        "asset_instances",
        "asset_sheets",
        "audit_log",
        # The canonical Workspace BacklogItem work-source (#98/#102): the
        # item/board state, its append-only event history, the imported
        # document records and the claim leases (059_backlog_work_source),
        # plus the authority ledger that records which work source is
        # authoritative (060_backlog_authority_cutover).
        "backlog_authority",
        "backlog_claims",
        "backlog_documents",
        "backlog_events",
        "backlog_items",
        "books",
        # The Canvas store's own tables (044), created outside the repository
        # until #286 put them in the chain.
        "canvas_blobs",
        "canvases",
        "composite_records",
        "generation_jobs",
        "layers",
        # The canonical governed-capability boundary (039, renumbered from 032
        # after a collision with 032_asset_instance_org_scope; #1079).
        # Bindings and Invocations are separate tables: Bindings are immutable
        # authorization records, Invocations the logical effect ledger.
        "capability_approvals",
        # The tombstone half of the same authority (047). Separate from
        # `capability_bindings` because revoking deletes the binding row,
        # so a `revoked_at` column would be deleted along with the thing
        # it forbids and the id could be registered again (#846).
        "capability_binding_revocations",
        "capability_bindings",
        "capability_invocations",
        # The canonical-Envelope -> durable-log projection (#2506, 074): the
        # per-stream replay cursor beside the canonical watermark table it
        # reads, and the bounded poison bookkeeping for events whose log
        # append keeps failing. 075 puts that watermark table itself in the
        # chain: append allocates and advances it, so Alembic owns its DDL.
        "canonical_event_projection_streams",
        "canonical_event_stream_watermarks",
        "canonical_projection_failures",
        "consumer_cursors",
        # The canonical execution spine (012) and the template registry it
        # instantiates Runs from (014). Six tables and one, not seven of a
        # kind: `canonical_projects` and its two child tables are the scope a
        # Run is owned by, and they are listed here rather than left implicit
        # because a Run whose Project vanished is the orphan the foreign keys
        # exist to refuse.
        "canonical_attempts",
        "canonical_event_log",
        "canonical_node_runs",
        "canonical_project_memberships",
        "canonical_project_resources",
        "canonical_projects",
        "canonical_runs",
        # Eval scores as durable Run evidence on the spine (051, #792): a
        # score names the Run, NodeRun and Attempt it scored, so it is
        # execution evidence, not a sidecar lifecycle.
        "canonical_run_eval_scores",
        # The canonical Goal store (#1572, 063): identity + Subgoal lineage,
        # the append-only desired-state revision chain, and the recorded,
        # attributed transition ledger. Desired state and accountability, not
        # execution state — they are NOT children of canonical_runs.
        "canonical_goals",
        "canonical_goal_revisions",
        "canonical_goal_transitions",
        # The Workspace those Projects and Runs belong to (#516). Their
        # `workspace_id` columns were bare Text with nothing to reference
        # until migration 019 gave the Workspace a table of its own.
        "canonical_workspaces",
        "canonical_workspace_memberships",
        # Workspace-scoped Workshop Agent delegation grants (079, #2882).
        "canonical_workshop_agent_grants",
        # Deleted Workspaces stay deleted (#37, 073): the tombstone create()
        # refuses, and the quarantine that holds historical orphan Projects
        # with their provenance instead of deleting them.
        "canonical_workspace_deletions",
        "canonical_orphan_project_quarantine",
        # The live Persona beside that Workspace (#12, 064): one row per
        # Workspace, removed by the foreign key when the owner row goes.
        "canonical_personas",
        # The canonical human principal (081, #3196): the row every per-person
        # fact hangs off of — Workspace memberships, chat sessions, decision
        # preferences, user-model memories — with case-insensitive username
        # uniqueness owned by the database, not the store's callers.
        "canonical_users",
        # NOTE: tables the runtime provisions at wire time (capability
        # approvals/bindings/invocation effects, canonical_workspace_lifecycle)
        # are deliberately absent: they are not chain-owned, and a clean
        # database upgraded through the chain alone must not be expected to
        # hold them.
        "child_profiles",
        # The versioned creative artifact state (#780, 049): the append-only
        # version ledger, its explicit user locks, durable project guidance,
        # and per-branch control rows projected onto canonical execution.
        "design_artifact_versions",
        "design_artifact_locks",
        "design_branch_controls",
        "design_project_guidance",
        # Versioned CreativeBrief lineages (#774, 050) — the immutable creative
        # provenance Runs/artifacts cite; append-only by contract.
        "design_creative_briefs",
        "design_outputs",
        "design_projects",
        # Short-lived elevation grants (#72): durable so a grant issued before
        # a restart still answers `find_valid` instead of silently failing
        # closed and re-prompting. Lives at the end of the chain (039).
        "elevation_grants",
        # Host-authorized delegation grants (#845): the durable backing of the
        # delegation authority a Sentinel consults before honoring any
        # agent-to-agent handoff. Lives at the end of the chain (067; the
        # merged identity develop shipped, kept verbatim).
        "delegation_grants",
        # The decision engine's per-user learned state (ADR-121626-ebe5, 080):
        # one preference head per user and the append-only feedback events the
        # refit replays. The SQLite twin creates the same pair in
        # `SqlitePreferenceStore.ensure_schema`.
        "decision_feedback_events",
        "decision_preference_heads",
        # The durable Evolve domain snapshot + effect-publication ledger
        # (#1064, 069): versioned population/tournament reconstruction
        # snapshots and the exactly-once battle/finalize publication fence,
        # both keyed to canonical Run/NodeRun identities.
        "evolve_domain_publications",
        "evolve_domain_snapshots",
        "episodic_memories",
        "event_log",
        # The durable legacy replay acknowledgement (#836, 065): one row per
        # replay consumer, mirroring `consumer_cursors`' shape and rationale.
        "event_replay_cursors",
        "graph_continuations",
        "graph_templates",
        # The persistent Agent's proposal history as data (082, #3196): the
        # candidate definition, evidence, authority, and editor resolution
        # for every Graph change it offered — durable beside the
        # Continuation/Template state it proposed to change, where the
        # retiring hive's JSON blob could not be audited or replayed.
        "canonical_graph_proposals",
        "handler_invocations",
        "invocation_quota_allocations",
        "invocation_quota_budgets",
        "invocation_quota_evidence",
        "invocation_quota_reservations",
        "knowledge_nodes",
        "learnings",
        # The append-only provenance ledger for the knowledge-stage ladder
        # (049, M4-B1/ADR-103): one row per accepted MEMORY → LEARNING →
        # VALIDATED → REPERTOIRE transition, written in the same transaction
        # as the stage update itself.
        "learning_stage_transitions",
        "memory_entries",
        # The NodeTemplate half of the reusable-definition model (020). Its
        # GraphTemplate sibling has been durable since 014; without this one a
        # Node's `source_template` named a version nothing could resolve after a
        # restart (#556).
        "node_templates",
        "outcomes",
        # The persistent agent's durable identity (083, W1 #3231): the row
        # that survives model changes, restarts and hibernation while
        # AgentSessions (the interaction context) and runtime workers come
        # and go. One personal agent per canonical user, enforced by a
        # partial unique index rather than any store door's good behavior.
        "persistent_agents",
        # The durable record that the installer-era `default` principal became
        # `conductor` (068, #1095). The chain asserts on the live catalog, so a
        # migration that leaves a table behind must see it named here — the
        # suite failed until it did, which is the check working.
        "principal_identity_mappings",
        # A version and the label pointing at it were one row until 022; a
        # version may carry several labels, which that shape had no room for
        # (#328).
        "prompt_labels",
        "prompts",
        "quota_usage",
        # One immutable evidence row per canonical physical Invocation (041,
        # #718): at-most-once quota accounting and explicit unreported usage
        # evidence, projected into `quota_usage`.
        "quota_invocation_evidence",
        # Durable per-event identities that make `record_usage` retries and
        # crash-ambiguous commits harmless (#1204).
        "quota_usage_events",
        # Eligible referral provenance/attribution, one row per customer
        # (076, #2717): opaque tenant-scoped identifiers and policy metadata
        # only — the protected customer payload stays in its own store.
        "referral_attribution",
        # Schedule definitions and their fire cursors (016). Durable so that a
        # cursor survives a restart and two scheduler replicas share one rather
        # than each keeping a private copy (#231).
        "schedules",
        # Durable deletion markers for those schedules (069, #2467): a Hive
        # projection row that outlives its canonical delete must never be
        # re-imported as "never canonical" on the next startup backfill.
        "schedule_deletions",
        "security_rate_limits",
        "security_strikes",
        "security_violations",
        # Session ownership (081, #3196): one row per `sessions`
        # conversation, written under the session lock on its first append
        # and never rewritten, so a client-supplied session id cannot read
        # anyone else's retained conversation — the IDOR `sessions` rows
        # alone could not refuse, since they never carried an owner.
        "session_owners",
        # A turn's at-most-once marker, a row of its own since 023: one turn
        # writes several messages, so the key that admits a turn once cannot
        # live on the message table (#327).
        "session_turns",
        "sessions",
        # Admission claims for task submission (038). Durable and replica-shareable
        # so a retried submit resolves to the original receipt rather than minting
        # a second Run (#1176).
        "task_idempotency",
        "tasks",
        # The durable cross-Workspace user model (#1047, 056 — the identity
        # develop merged in #1951's c560d4c, kept so installed databases
        # upgrade forward without a stamp edit):
        # one row per fact
        # revision, plus the owner-bound statement keys that keep a tombstone
        # blocking every wording its lineage ever held.
        "user_model_facts",
        "user_model_statement_keys",
        "trigger_definitions",
        # The per-Workspace working log (#301, M4-H; 072): the lossless
        # observation log and the content-addressed results behind its
        # references — the PostgreSQL durable twin of the SQLite tables the
        # runtime bootstrap has always created.
        "workspace_working_log",
        "workspace_working_results",
    }
)


def _alembic_env() -> dict[str, str]:
    """alembic/env.py resolves one URL through `require_database_url` (#187)."""
    return {**os.environ, "DATABASE_URL": DATABASE_URL}


def _alembic(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=ROOT,
        env=_alembic_env(),
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _head_revision() -> str:
    """The chain's single head, as alembic itself resolves it.

    Spelled as a query instead of a literal because a tip literal here already
    rotted once: `038` was head when the adoption tests below were written, and
    the reconciliation onto develop's chain (`039` -> `040` ->
    `036_audit_log_org_scope`) moved the tip without touching what those tests
    actually verify — that an upgrade from below head reaches head, not any
    particular revision id. Comparing against `alembic heads` keeps the
    assertion about the stamp, not about a number that belongs to history.
    """
    result = _alembic("heads")
    assert result.returncode == 0, result.stderr
    revisions = [line.split()[0] for line in result.stdout.splitlines() if line.strip()]
    assert len(revisions) == 1, f"expected exactly one head, found: {revisions}"
    return revisions[0]


def _query(sql: str, params: tuple[object, ...] = ()) -> list[tuple[object, ...]]:
    # psycopg 3: the declared synchronous driver. A bare `postgresql://` URL
    # resolves to psycopg2 inside SQLAlchemy, which is why `to_sync_url` names
    # this one explicitly — and why importing it by name here is the honest
    # spelling rather than reaching for whatever happens to be installed.
    import psycopg

    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, params)  # type: ignore[arg-type]
        return list(cur.fetchall())


def _execute(sql: str, params: tuple[object, ...] = ()) -> None:
    """Run a statement that returns no rows. `_query` always fetches, so an
    INSERT through it raises `the last operation didn't produce records`."""
    import psycopg

    with psycopg.connect(DATABASE_URL) as conn, conn.cursor() as cur:
        cur.execute(sql, params)  # type: ignore[arg-type]


def _tables() -> set[str]:
    return {
        str(row[0])
        for row in _query("select tablename from pg_tables where schemaname = %s", ("public",))
    }


def _drop_all_tables() -> None:
    """Empty `public` entirely, not only the chain's own tables.

    `downgrade base` unwinds only what the chain created, but standalone-path
    stores bootstrap their tables with `CREATE TABLE IF NOT EXISTS` outside the
    chain — `pg_strikes._SCHEMA` among them — and the strike conformance suite
    exercises exactly that path. One suite then poisoned the next: the raw
    `security_strikes` survived the downgrade, `alembic_version` sat at base,
    and `upgrade head` died in 005 with `relation security_strikes already
    exists` (reproduced by running the strike suite against this shared DB
    before this suite). Dropping everything is what this fixture's name
    promises, and it cannot strand a later suite: runtime stores recreate
    their own tables on connect, and a chain table is one `upgrade head` away.
    """
    for (name,) in _query("select tablename from pg_tables where schemaname = 'public'"):
        # Identifiers come from the catalog, not users; still quote them so a
        # mixed-case or reserved name cannot turn the drop into something else.
        quoted = str(name).replace('"', '""')
        _execute(f'drop table if exists "{quoted}" cascade')


@pytest.fixture
def empty_database():
    """Start each test from `base`, so one failure cannot cascade into the next."""
    _alembic("downgrade", "base")
    _drop_all_tables()
    yield
    _alembic("downgrade", "base")
    _drop_all_tables()


class TestAuditCursorIndexes:
    def test_indexes_upgrade_and_reverse_without_losing_audit_rows(self, empty_database) -> None:
        """The shipping chain installs every seek and rolls back only its indexes."""
        assert _alembic("upgrade", "061").returncode == 0
        _execute("INSERT INTO audit_log (boundary, user_id) VALUES ('login', 'alice')")

        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stderr
        indexes = dict(
            _query(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname = 'public' AND tablename = 'audit_log' "
                "AND indexname LIKE %s",
                ("ix_audit_page_%",),
            )
        )
        assert set(indexes) == {f"ix_audit_page_{index}" for index in range(8)}
        assert all("org_id" in definition for definition in indexes.values())
        assert all('"timestamp" DESC, id DESC' in definition for definition in indexes.values())

        result = _alembic("downgrade", "061")
        assert result.returncode == 0, result.stderr
        assert not _query(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
            "AND tablename = 'audit_log' AND indexname LIKE %s",
            ("ix_audit_page_%",),
        )
        assert _query("SELECT boundary, user_id FROM audit_log") == [("login", "alice")]
        # Rolling back audit indexes must not undo develop's preceding revision.
        assert _query("SELECT version_num FROM alembic_version") == [("061",)]
        assert _query(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'graph_continuations' "
            "AND column_name = 'has_hitl_pause'"
        ) == [("has_hitl_pause",)]
        assert _query(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
            "AND tablename = 'graph_continuations' "
            "AND indexname = 'ix_graph_continuations_hitl_paused'"
        ) == [("ix_graph_continuations_hitl_paused",)]
        assert _query(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
            "AND tablename = 'canonical_runs' "
            "AND indexname = 'ix_canonical_runs_status_created'"
        ) == [("ix_canonical_runs_status_created",)]
        assert {
            "backlog_items",
            "backlog_events",
            "backlog_documents",
            "backlog_claims",
            "backlog_authority",
            "user_model_facts",
            "user_model_statement_keys",
            "invocation_quota_allocations",
            "invocation_quota_budgets",
            "invocation_quota_evidence",
            "invocation_quota_reservations",
        } <= _tables()
        assert _query(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'task_idempotency' "
            "AND column_name = 'generation_id'"
        ) == [("generation_id",)]
        # The preceding learning-lifecycle migration must still be present.
        assert _query(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'learnings' "
            "AND column_name = 'confidence'"
        ) == [("confidence",)]


class TestTheChainApplies:
    def test_upgrade_head_succeeds_on_an_empty_database(self, empty_database) -> None:
        """The exact command the README gives, against the state it assumes."""
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stderr

    def test_upgrade_head_creates_every_expected_table(self, empty_database) -> None:
        """Not merely "did not raise". The original failure left zero tables
        while the process still had to be read to know that."""
        _alembic("upgrade", "head")
        assert _tables() - {"alembic_version"} == EXPECTED_TABLES

    def test_no_migration_references_a_table_the_chain_does_not_create(
        self, empty_database
    ) -> None:
        """The specific defect: a foreign key to a table nothing makes.

        Asserted against the live catalog rather than by reading the migration
        source, so it also covers a reference introduced by a future migration.
        """
        _alembic("upgrade", "head")
        tables = _tables()
        # Without this the test passes vacuously on exactly the bug it is for:
        # the broken chain left zero tables, so there were zero foreign keys and
        # `set() <= set()` held. An empty database must fail here, not pass.
        assert tables >= EXPECTED_TABLES, "the chain did not reach head; nothing to check"

        references = {
            str(row[1])
            for row in _query(
                """
                select conrelid::regclass::text, confrelid::regclass::text
                from pg_constraint
                where contype = 'f' and connamespace = 'public'::regnamespace
                """
            )
        }
        assert references, "no foreign keys at all; this check would prove nothing"
        assert references <= tables, f"foreign keys to absent tables: {references - tables}"

    def test_the_chain_round_trips(self, empty_database) -> None:
        """`downgrade base` then `upgrade head` must reach the same schema.

        A downgrade that does not fully undo its upgrade leaves the next
        migration to land on a shape nobody has tested.
        """
        _alembic("upgrade", "head")
        first = _tables()
        assert _alembic("downgrade", "base").returncode == 0
        assert _tables() - {"alembic_version"} == set()
        assert _alembic("upgrade", "head").returncode == 0
        assert _tables() == first

    def test_reapplying_the_chain_over_an_already_migrated_schema_is_adopted(
        self, empty_database
    ) -> None:
        """Stamp-back + re-upgrade is the repair path a live database takes.

        The Canvas store conformance suite drives exactly this scenario over
        the shared chain (#286): upgrade head, stamp to 044's parent, upgrade
        head again. A revision whose DDL assumes a fresh database — a bare
        ``ADD COLUMN``, say — fails that re-application with ``DuplicateColumn``
        even though the schema it would build is the schema that already
        exists (#1194's 045 broke CI's coverage (PostgreSQL) leg exactly this
        way). Adoption-unchanged is the contract 044 states for the chain;
        this pins the same contract at the chain level, against the live
        catalog, with a pre-existing row that must survive untouched.
        """
        assert _alembic("upgrade", "head").returncode == 0
        _execute(
            """
            insert into capability_invocations
                (invocation_id, run_id, node_run_id, attempt_id, binding_id,
                 effect_key, effect_scope, status, created_at, payload)
            values ('inv-adopted', 'run-adopted', 'node-1', 'att-1', 'bind-1',
                    'effect-1', 'run-adopted:charge:order-42', 'completed', 0.0, '{}')
            """
        )
        # 044's parent: the re-application walks 044 and 046 over the existing
        # schema — the exact walk the Canvas conformance suite drives.
        assert _alembic("stamp", "039_quota_usage_event_identity").returncode == 0
        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stderr
        # The effect-claim shape the durable stores and migration 035 agree on
        # still exists exactly once, the guarded elevation-grants table (046)
        # was adopted rather than duplicated, and the pre-existing row kept
        # its claimed scope rather than being rewritten by a re-run default.
        assert _query(
            "select count(*) from information_schema.columns "
            "where table_name = 'capability_invocations' "
            "and column_name = 'effect_scope'"
        ) == [(1,)]
        assert _query(
            "select count(*) from pg_indexes where tablename = 'capability_invocations' "
            "and indexname = 'uq_capability_invocation_active_effect'"
        ) == [(1,)]
        assert _query(
            "select count(*) from information_schema.tables where table_name = 'elevation_grants'"
        ) == [(1,)]
        assert _query(
            "select effect_scope from capability_invocations where invocation_id = 'inv-adopted'"
        ) == [("run-adopted:charge:order-42",)]


class TestTaskIdentityMigration:
    def test_pre_provenance_receipts_become_explicit_system_work(self, empty_database) -> None:
        """Migration 041 must not invent an empty user actor for old receipts.

        This uses the live PostgreSQL schema rather than inspecting migration
        source, because the relevant contract is the value an upgrade writes
        into an existing task row.
        """
        assert _alembic("upgrade", "034").returncode == 0
        _execute(
            "insert into tasks (id, status, description, workspace) values (%s, %s, %s, %s)",
            ("legacy-task", "queued", "legacy work", "/tmp/maistro-workspace"),
        )

        assert _alembic("upgrade", "041_task_identity_provenance").returncode == 0
        assert _query("select user_id, actor_kind from tasks where id = %s", ("legacy-task",)) == [
            ("system", "system")
        ]


class TestIndexIntent:
    def test_the_recency_indexes_are_actually_descending(self, empty_database) -> None:
        """`postgresql_order_by=` is not a real argument — SQLAlchemy raises on
        it rather than ignoring it, so this was unreachable behind the foreign
        key error. Read from the catalog, because the point is what the server
        built, not what the migration asked for.
        """
        _alembic("upgrade", "head")
        # Only these two. `ix_outcomes_created_at` (migration 001) is a plain
        # ascending index and never claimed otherwise — sweeping every
        # `%_created_at` index into this assertion tests a decision nobody made.
        descending = ("idx_design_projects_created_at", "idx_design_outputs_created_at")
        definitions = {
            str(name): str(definition)
            for name, definition in _query(
                "select indexname, indexdef from pg_indexes "
                "where schemaname = 'public' and indexname = any(%s)",
                (list(descending),),
            )
        }
        assert set(definitions) == set(descending), f"missing: {set(descending) - set(definitions)}"
        for name, definition in definitions.items():
            assert "created_at DESC" in definition, f"{name} is not descending: {definition}"


class TestTheChainSurvivesRuntimeSelfProvisioning:
    """The claims table has two owners (#1176): this chain, and the runtime —
    `PgTaskIdempotencyStore.ensure_schema` provisions it at wire time, before
    the chain has necessarily reached 038. The first cut of the migration met
    that table and died on `DuplicateTable`, so `alembic upgrade head` — the
    command every documented Postgres setup path runs — exited 1 on exactly
    the deployments that provisioned early. The upgrade now adopts a table
    carrying the columns it owns, and refuses a foreign shape loudly."""

    CLAIM_COLUMNS: ClassVar[set[str]] = {
        "scope_key",
        "claim_token",
        "fingerprint",
        "request",
        "task_id",
        "run_id",
        "completed_at",
        "created_at",
        "expires_at",
        "lease_expires_at",
    }
    FORWARD_GENERATION_COLUMNS: ClassVar[set[str]] = {
        "format_version",
        "generation_id",
        "workspace_id",
        "project_id",
        "origin_principal_id",
        "actor_principal_id",
        "action",
        "receipt_id",
        "receipt_snapshot",
        "provenance_snapshot",
        "acknowledged_at",
    }

    def _provision_at_runtime(self) -> None:
        """What wiring does on a spine-ready pool below head: the real
        `ensure_schema`, not a re-spelling of its DDL."""

        async def provision() -> None:
            import asyncpg

            from maistro.tasks.idempotency import PgTaskIdempotencyStore

            pool = await asyncpg.create_pool(dsn=DATABASE_URL, min_size=1, max_size=1)
            try:
                await PgTaskIdempotencyStore(pool).ensure_schema()
            finally:
                await pool.close()

        asyncio.run(provision())

    def _claim_columns(self) -> set[str]:
        return {
            str(row[0])
            for row in _query(
                "select column_name from information_schema.columns "
                "where table_name = 'task_idempotency'"
            )
        }

    def test_upgrade_head_adopts_the_runtime_provisioned_table(self, empty_database) -> None:
        _alembic("upgrade", "033")
        self._provision_at_runtime()
        assert "claim_token" in self._claim_columns(), "provisioning did not run"

        result = _alembic("upgrade", "head")
        assert result.returncode == 0, result.stderr
        assert self._claim_columns() == self.CLAIM_COLUMNS | self.FORWARD_GENERATION_COLUMNS
        assert "ix_task_idempotency_expires" in {
            str(row[0])
            for row in _query(
                "select indexname from pg_indexes where tablename = 'task_idempotency'"
            )
        }
        assert _query("select version_num from alembic_version") == [(_head_revision(),)]

    def test_adopts_runtime_provisioned_table_without_a_primary_key(self, empty_database) -> None:
        """A provisioning that predates the PRIMARY KEY in ensure_schema leaves
        a column-complete table with no unique constraint — adopting it as-is
        would stamp head over a shape the store's ON CONFLICT cannot use. The
        migration must reconstruct the PK, or refuse."""
        _alembic("upgrade", "033")
        # All ten columns, but no PK — the shape the prior finding reported:
        # the store's INSERT ... ON CONFLICT(scope_key) failed because no
        # unique constraint existed.
        _execute(
            "create table task_idempotency ("
            "scope_key text not null,"
            "claim_token text not null,"
            "fingerprint text not null,"
            "request text not null,"
            "task_id text,"
            "run_id text,"
            "completed_at bigint not null default 0,"
            "created_at bigint not null,"
            "expires_at bigint not null,"
            "lease_expires_at bigint not null"
            ")"
        )
        try:
            result = _alembic("upgrade", "head")
            assert result.returncode == 0, result.stderr
            assert _query("select version_num from alembic_version") == [(_head_revision(),)]
            pks = {
                str(row[0])
                for row in _query(
                    "select a.attname from pg_index i "
                    "join pg_attribute a on a.attnum = any(i.indkey) and a.attrelid = i.indrelid "
                    "where i.indrelid = 'task_idempotency'::regclass and i.indisprimary"
                )
            }
            assert pks == {"scope_key"}, f"primary key missing or wrong: {pks}"
        finally:
            _execute("drop table task_idempotency")

    def test_upgrade_refuses_incompatible_column_definitions(self, empty_database) -> None:
        """Column names alone do not prove the runtime can use the table."""
        _alembic("upgrade", "033")
        _execute(
            "create table task_idempotency ("
            "scope_key text primary key,"
            "claim_token text not null,"
            "fingerprint text not null,"
            "request text not null,"
            "task_id text,"
            "run_id text,"
            "completed_at text not null default '0',"
            "created_at bigint not null,"
            "expires_at bigint not null,"
            "lease_expires_at bigint not null"
            ")"
        )
        try:
            result = _alembic("upgrade", "head")
            assert result.returncode != 0
            assert "incompatible" in result.stderr
            assert _query("select version_num from alembic_version") == [("033",)]
        finally:
            _execute("drop table task_idempotency")

    def test_upgrade_refuses_to_stamp_over_a_foreign_table_shape(self, empty_database) -> None:
        """A table under the claims name WITHOUT the columns migration 038
        owns is not the runtime's provisioning, and stamping head over a shape
        the store cannot read would hide the damage behind a green upgrade."""
        _alembic("upgrade", "033")
        _execute("create table task_idempotency (scope_key text primary key)")
        try:
            result = _alembic("upgrade", "head")

            assert result.returncode != 0
            assert "missing" in result.stderr
            assert _query("select version_num from alembic_version") == [("033",)]
            # And the foreign table was left exactly as found — visible, not
            # silently adopted or dropped.
            assert self._claim_columns() == {"scope_key"}
        finally:
            # The refusal leaves the foreign table standing by design; the
            # `empty_database` fixture can only downgrade what the chain owns,
            # so the foreign table is removed here — leaving it would poison
            # every later test's `upgrade head` exactly the way the refusal
            # just proved it poisons the chain.
            _execute("drop table task_idempotency")


class TestADesignProjectIsWritableOnACleanDatabase:
    """The half a schema assertion cannot reach (#326, SPEC-083026-6bc5).

    Every check above asks what the chain built. This one asks whether the
    product can use it, which is where #177's repair stopped: `orgs` and `teams`
    existed, so the tables were all present and the round trip was clean, and an
    ordinary insert still failed the foreign key because nothing ever put a row
    in either.
    """

    #: What `routes/design.py` supplies for the Agent Conductor. Written out
    #: rather than imported: the Conductor's package is not on this suite's path,
    #: and a test that imported the value under test could not have caught a
    #: constraint that rejected every value.
    CONDUCTOR_ORG_ID = "default-org"

    def _insert(self, org_id: str) -> None:
        _execute(
            "insert into design_projects (name, skill_slug, design_system_slug, org_id) "
            "values (%s, %s, %s, %s)",
            ("probe", "login-flow", "default", org_id),
        )

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_the_scope_the_product_supplies_can_be_written(self, empty_database) -> None:
        _alembic("upgrade", "head")
        self._insert(self.CONDUCTOR_ORG_ID)
        assert _query("select count(*) from design_projects")[0][0] == 1

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_a_project_naming_no_scope_is_refused(self, empty_database) -> None:
        """The constraint that replaces the key. It asks whether the caller
        named a scope, which is a question with an answer; the key asked whether
        the scope was a row in a table nothing writes."""
        import psycopg

        _alembic("upgrade", "head")
        with pytest.raises(psycopg.errors.CheckViolation):
            self._insert("")

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_no_table_exists_only_to_be_referenced(self, empty_database) -> None:
        """`orgs` and `teams` held nothing but ids for the foreign keys to
        resolve. Leaving them standing is an invitation for the next migration
        to reference them again."""
        _alembic("upgrade", "head")
        assert {"orgs", "teams"} & _tables() == set()

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_the_round_trip_survives_a_project_with_an_empty_team(self, empty_database) -> None:
        """`team_id` is nullable and unchecked, so `''` and `NULL` both meant
        "no team" — two spellings of one fact. The downgrade has to give every
        non-null `team_id` an anchor row before it can restore the foreign key,
        and `''` is a value no sensible anchor can carry, so one such project
        aborted the rollback (Codex, #326). 024 normalizes it to `NULL`.
        """
        _alembic("upgrade", "head")
        self._insert(self.CONDUCTOR_ORG_ID)
        _execute("update design_projects set team_id = ''")

        assert _alembic("downgrade", "023").returncode == 0
        assert _query("select id from teams") == [], "an empty team is no team"
        assert _alembic("upgrade", "head").returncode == 0
        assert _query("select team_id from design_projects") == [(None,)]

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_an_empty_team_is_normalised_on_upgrade(self, empty_database) -> None:
        """Normalized where the rows are written, not only where they are read
        back: a later migration reading `team_id` should not have to know that
        two values mean the same thing."""
        _alembic("upgrade", "023")
        # Before 024 the FK is still in place, so the anchor rows have to exist.
        _execute("insert into orgs (id, name) values (%s, %s)", ("o", "o"))
        _execute("insert into teams (id, org_id, name) values (%s, %s, %s)", ("", "o", ""))
        _execute(
            "insert into design_projects (name, skill_slug, design_system_slug, org_id, team_id) "
            "values (%s, %s, %s, %s, %s)",
            ("probe", "s", "ds", "o", ""),
        )
        assert _alembic("upgrade", "head").returncode == 0
        assert _query("select team_id from design_projects") == [(None,)]

    @pytest.mark.ac("SPEC-083026-6bc5/AC-1")
    def test_the_round_trip_survives_a_row_whose_scope_names_nothing(self, empty_database) -> None:
        """Re-adding a foreign key over such a row aborts, and after 024 every
        row is such a row — so the downgrade has to backfill the anchors before
        it restores the keys. That is why the pre-024 shape was never
        round-trippable with data in it.
        """
        _alembic("upgrade", "head")
        self._insert(self.CONDUCTOR_ORG_ID)
        _execute("update design_projects set team_id = 'team-a'")

        assert _alembic("downgrade", "023").returncode == 0
        assert _query("select id from orgs") == [(self.CONDUCTOR_ORG_ID,)]
        assert _query("select id, org_id from teams") == [("team-a", self.CONDUCTOR_ORG_ID)]

        assert _alembic("upgrade", "head").returncode == 0
        assert _query("select count(*) from design_projects")[0][0] == 1
        assert {"orgs", "teams"} & _tables() == set()
