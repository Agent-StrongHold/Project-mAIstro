"""Production wiring of RSI onto the canonical spine and work source (#50).

``canonical_wiring.wire_canonical_rsi`` is the one factory the RSI entry
points share: it selects the canonical stores the way ``maistro.runs.wiring``
does (durable SQLite when a state database is named, in-memory otherwise),
bootstraps the Workspace through the Workspace store's own creator-is-owner
rule, imports the interim root ``BACKLOG.md`` through the #102 cutover seam,
and answers the embedder's authorization from Workspace membership. These
tests prove the factory actually wires that: a campaign run through it leaves
a canonical Run/NodeRun/Attempt trail carrying the claimed work item's id
and Goal binding, and the trail is durable when a state database is named.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from maistro.backlog.agent_surface import AgentSurfaceError
from maistro.backlog.model import BacklogItemStatus
from maistro.backlog.prerequisites import PrerequisiteRequest
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import AttemptStatus, RunStatus
from maistro.workspaces.model import WorkspaceRole
from maistro.workspaces.store import InMemoryWorkspaceStore
from maistro_rsi.canonical_provenance import (
    RSI_WORK_ITEM_ID_KEY,
    CanonicalCycleRecord,
    RsiProvenanceError,
)
from maistro_rsi.canonical_wiring import (
    CanonicalWiringError,
    membership_authorizer,
    wire_canonical_rsi,
)

WS = "ws-rsi"
ACTOR = "alice"

BACKLOG_MD = """# Backlog

## Engine

**[engine-042] Converge RSI onto canonical Runs — Proposed**

Make every cycle an ordinary Run.
"""


def _context(cycle_id: str = "node-1", hypothesis: str = "improve the router") -> SimpleNamespace:
    return SimpleNamespace(node=SimpleNamespace(id=cycle_id, hypothesis=hypothesis))


class TestWiringValidation:
    async def test_blank_workspace_id_refused(self):
        with pytest.raises(CanonicalWiringError, match="workspace_id"):
            await wire_canonical_rsi(workspace_id="   ", actor=ACTOR)

    async def test_blank_actor_refused(self):
        with pytest.raises(CanonicalWiringError, match="actor"):
            await wire_canonical_rsi(workspace_id=WS, actor="")


class TestInMemoryWiring:
    async def test_bootstraps_workspace_owner_and_root_project(self):
        adapters = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR)
        try:
            workspace = await adapters.workspaces.get(WS)
            assert workspace is not None and workspace.workspace_id == WS
            membership = await adapters.workspaces.get_membership(WS, user_id=ACTOR)
            assert membership is not None
            assert membership.can_administer
            # The Root Project exists: a Run can be filed and read back in it.
            assert adapters.provenance.project_id.strip()
            run = await adapters.provenance.admit_cycle(
                campaign_id="camp-1",
                cycle_id="cy-1",
                objective="smoke",
                actor_principal_id=ACTOR,
            )
            assert (await adapters.run_store.get_run(run.run_id)) is not None
        finally:
            await adapters.aclose()

    async def test_existing_workspace_is_never_recreated(self, tmp_path):
        # Durable stores are shared across wirings on the same state db, so a
        # second wiring sees the Workspace already exists and must not grant
        # the new actor anything (bootstrap, not a grant).
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        await first.aclose()
        second = await wire_canonical_rsi(workspace_id=WS, actor="bob", state_db=state_db)
        try:
            membership = await second.workspaces.get_membership(WS, user_id="bob")
            assert membership is None, "a pre-existing Workspace must not be re-bootstrapped"
            owner = await second.workspaces.get_membership(WS, user_id=ACTOR)
            assert owner is not None and owner.can_administer
        finally:
            await second.aclose()


class TestMembershipAuthorizer:
    async def test_workspace_roles_map_onto_surface_roles(self):
        projects = InMemoryProjectScopeStore()
        workspaces = InMemoryWorkspaceStore(project_store=projects)
        await workspaces.create(creator_user_id="boss", name="w", workspace_id="w")
        await workspaces.set_membership("w", user_id="contrib", role=WorkspaceRole.CONTRIBUTOR)
        await workspaces.set_membership("w", user_id="plain", role=WorkspaceRole.MEMBER)
        authorize = membership_authorizer(workspaces)

        assert await authorize("boss", "w", "read") == "owner"
        assert await authorize("boss", "w", "claim") == "owner"
        assert await authorize("contrib", "w", "claim") == "editor"
        assert await authorize("plain", "w", "read") == "viewer"
        # A stranger — and a blank actor — get nothing, so the surface answers
        # with its own not-found semantics rather than an RSI-private rule.
        assert await authorize("stranger", "w", "read") is None
        assert await authorize("   ", "w", "read") is None


class TestSqliteWiring:
    async def test_runs_and_goal_binding_survive_a_rewire(self, tmp_path):
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        run = await first.provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cy-1",
            objective="durable smoke",
            actor_principal_id=ACTOR,
            work_item_id="engine-042",
            goal_id="goal-7",
            goal_revision=3,
        )
        await first.backlog_store.create_item(
            workspace_id=WS,
            title="claimed work",
            actor=ACTOR,
            item_id="eng-9",
        )
        await first.aclose()

        second = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            read_back = await second.run_store.get_run(run.run_id)
            assert read_back is not None, "the Run must be durable on the state db"
            assert read_back.goal_id == "goal-7"
            assert read_back.goal_revision == 3
            assert read_back.provenance[RSI_WORK_ITEM_ID_KEY] == "engine-042"
            item = await second.backlog_store.get_item("eng-9")
            assert item is not None and item.title == "claimed work"
        finally:
            await second.aclose()


class TestInterimBacklogConsumption:
    async def test_backlog_md_imports_through_the_cutover_seam_and_is_claimable(self, tmp_path):
        backlog_md = tmp_path / "BACKLOG.md"
        backlog_md.write_text(BACKLOG_MD, encoding="utf-8")
        adapters = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, backlog_md=backlog_md)
        try:
            items = await adapters.backlog_store.list_items(WS)
            assert [item.item_id for item in items] == ["engine-042"]
            assert items[0].status == BacklogItemStatus.OPEN
            assert items[0].source == "import:BACKLOG.md"

            # The same item is claimable through the authorized surface — the
            # file is consumed through the store, never parsed by RSI itself.
            sourced = await adapters.work_source.next_objective(actor=ACTOR, workspace_id=WS)
            assert sourced is not None
            assert sourced.item_id == "engine-042"
            assert "Converge RSI onto canonical Runs" in sourced.instruction
        finally:
            await adapters.aclose()

    async def test_stranger_is_refused_by_the_surface(self, tmp_path):
        adapters = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR)
        try:
            await adapters.backlog_store.create_item(
                workspace_id=WS, title="secret-ish work", actor=ACTOR
            )
            with pytest.raises(AgentSurfaceError):
                await adapters.work_source.next_objective(actor="stranger", workspace_id=WS)
        finally:
            await adapters.aclose()


class TestDurableRestartAdmitsNoDuplicateWork:
    """Restart composed on the production wiring's durable profile (#2952).

    A campaign that re-wires on the same state database re-admits the same
    canonical identity instead of minting duplicate physical work, cannot
    re-execute a cycle that already reached a terminal disposition, and finds
    its live claim exactly where it left it — duplicate delivery admits no
    duplicate work.
    """

    async def test_restarted_campaign_readmits_the_same_run(self, tmp_path):
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        run = await first.provenance.admit_cycle(
            campaign_id="camp-1",
            cycle_id="cy-1",
            objective="restart smoke",
            actor_principal_id=ACTOR,
            work_item_id="eng-1",
            budget={"max_cycles": 2},
        )
        await first.aclose()

        second = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            readmitted = await second.provenance.admit_cycle(
                campaign_id="camp-1",
                cycle_id="cy-1",
                objective="restart smoke",
                actor_principal_id=ACTOR,
                work_item_id="eng-1",
                budget={"max_cycles": 2},
            )
            assert readmitted.run_id == run.run_id
            # Exactly one RSI Run exists on the durable spine, across every
            # status: the restart admitted nothing new.
            durable = [
                r
                for status in RunStatus
                for r in await second.run_store.list_by_status(
                    status, limit=1_000, admission_source="rsi"
                )
            ]
            assert [r.run_id for r in durable] == [run.run_id]
        finally:
            await second.aclose()

    async def test_terminal_cycle_cannot_re_execute_after_restart(self, tmp_path):
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        record = await first.provenance.record_completed_cycle(
            campaign_id="camp-1",
            cycle_id="cy-done",
            objective="executed once",
            actor_principal_id=ACTOR,
            outcome={"ok": True},
        )
        await first.aclose()

        second = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            run = await second.provenance.find_cycle("camp-1", "cy-done")
            assert run is not None and run.run_id == record.run_id
            with pytest.raises(RsiProvenanceError, match="already terminal"):
                await second.provenance.run_cycle(run, lambda: _return_value(None))
            # The refused re-execution left the physical trail untouched: one
            # NodeRun, one Attempt, the original outcome.
            node_runs = await second.run_store.list_node_runs(record.run_id)
            assert [n.node_run_id for n in node_runs] == [record.node_run_id]
            attempts = await second.run_store.list_attempts(record.node_run_id)
            assert len(attempts) == 1
            assert attempts[0].result == {"ok": True}
        finally:
            await second.aclose()

    async def test_a_live_claim_survives_restart_and_duplicate_delivery_refuses(self, tmp_path):
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        await first.backlog_store.create_item(
            workspace_id=WS, title="the only work", actor=ACTOR, item_id="eng-9"
        )
        sourced = await first.work_source.next_objective(actor=ACTOR, workspace_id=WS)
        assert sourced is not None and sourced.item_id == "eng-9"
        await first.aclose()

        second = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            # The claim is durable and still live: the restarted delivery finds
            # nothing claimable, and the first campaign's claim is untouched.
            assert await second.work_source.next_objective(actor=ACTOR, workspace_id=WS) is None
            active = await second.backlog_store.active_claim("eng-9")
            assert active is not None
            assert active.claim_id == sourced.claim_id
            assert active.claimed_by == ACTOR
        finally:
            await second.aclose()


async def _return_value(value: object) -> object:
    return value


class TestClaimedWorkIdentityOnCanonicalRuns:
    async def test_wrapped_cycle_run_carries_item_id_and_goal_binding(self):
        adapters = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR)
        try:
            await adapters.backlog_store.create_item(
                workspace_id=WS,
                title="Converge RSI",
                actor=ACTOR,
                goal_id="goal-7",
                goal_revision=3,
            )
            sourced = await adapters.work_source.next_objective(actor=ACTOR, workspace_id=WS)
            assert sourced is not None
            assert (sourced.goal_id, sourced.goal_revision) == ("goal-7", 3)

            records: list[CanonicalCycleRecord] = []

            async def executor(context):
                return {"ok": True}

            wrapped = adapters.provenance.wrap_executor(
                executor,
                campaign_id="camp-1",
                actor_principal_id=ACTOR,
                records=records,
                work_item_id=sourced.item_id,
                goal_id=sourced.goal_id,
                goal_revision=sourced.goal_revision,
            )
            report = await wrapped(_context())
            assert report == {"ok": True}, "the executor's own report is returned unchanged"
            assert len(records) == 1

            run = await adapters.run_store.get_run(records[0].run_id)
            assert run is not None
            assert run.status is RunStatus.COMPLETED
            assert run.provenance[RSI_WORK_ITEM_ID_KEY] == sourced.item_id
            assert run.goal_id == "goal-7"
            assert run.goal_revision == 3
        finally:
            await adapters.aclose()

    async def test_run_cycle_context_factory_sees_the_persisted_attempt(self):
        adapters = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR)
        try:
            run = await adapters.provenance.admit_cycle(
                campaign_id="camp-1",
                cycle_id="cy-ctx",
                objective="context seam",
                actor_principal_id=ACTOR,
            )
            seen: list[tuple[str, str]] = []

            def factory(attempt, context):
                seen.append((attempt.attempt_id, str(context)))
                return {"attempt_id": attempt.attempt_id, "run_id": str(context["run_id"])}

            delivered: list[dict[str, str]] = []

            async def cycle(context):
                delivered.append(context)
                return "done"

            record = await adapters.provenance.run_cycle(run, cycle, context_factory=factory)
            assert record.attempt_status == AttemptStatus.COMPLETED.value
            # The factory ran once the Attempt was persisted, against the very
            # Attempt the record reports.
            assert [attempt_id for attempt_id, _ in seen] == [record.attempt_id]
            # And the cycle itself received the factory's materialized context.
            assert delivered == [{"attempt_id": record.attempt_id, "run_id": run.run_id}]
        finally:
            await adapters.aclose()


class TestPrerequisiteDedupeWiring:
    """#3104 through the production wiring, on the durable profile.

    The coordinator the wiring hands back (``adapters.prerequisites``) is
    composed on the same backlog store and a dedicated SQLite connection for
    the wait/wake registry, so two workers that discover one scoped
    prerequisite share one claim, and a worker that dies before its wake is
    delivered still resumes from the shared verified evidence after restart.
    """

    SUBJECT = "verify the corpus digest"

    @staticmethod
    def _request(requester: str) -> PrerequisiteRequest:
        return PrerequisiteRequest(
            workspace_id=WS,
            goal_id="goal-rsi",
            goal_revision=3,
            subject=TestPrerequisiteDedupeWiring.SUBJECT,
            input_revision="rev-1",
            verifier_contract="digest-v1",
            requester=requester,
        )

    async def test_two_workers_share_one_claim_and_wake_over_one_evidence(self, tmp_path):
        adapters = await wire_canonical_rsi(
            workspace_id=WS, actor=ACTOR, state_db=tmp_path / "state.db"
        )
        try:
            first = await adapters.prerequisites.ensure(self._request("lane-a"))
            second = await adapters.prerequisites.ensure(self._request("lane-b"))
            assert first.item_id == second.item_id
            assert first.wait_id != second.wait_id
            assert [o.leader for o in (first, second)].count(True) == 1
            item = await adapters.backlog_store.get_item(first.item_id)
            assert item is not None and item.goal_id == "goal-rsi"
            leader, follower = (first, second) if first.leader else (second, first)
            leader_actor, follower_actor = (
                ("lane-a", "lane-b") if first.leader else ("lane-b", "lane-a")
            )
            evidence = ("run-1/node-1/artifact",)
            woken = await adapters.prerequisites.landed(
                leader,
                actor=leader_actor,
                evidence_refs=evidence,
                expected_version=item.version,
                goal_revision=3,
            )
            assert woken == 2
            resumed = await adapters.prerequisites.consume(follower.wait_id, waiter=follower_actor)
            assert resumed.evidence_refs == evidence
        finally:
            await adapters.aclose()

    async def test_worker_dead_before_wake_delivery_resumes_after_restart(self, tmp_path):
        t0 = datetime.now(UTC)
        state_db = tmp_path / "state.db"
        first = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        # lane-a leads and dies holding the claim; lane-b waits on the same item.
        dead = await first.prerequisites.ensure(self._request("lane-a"), lease_seconds=100, at=t0)
        assert dead.leader is True
        waiter = await first.prerequisites.ensure(self._request("lane-b"), at=t0)
        assert waiter.leader is False
        item_id = dead.item_id
        await first.aclose()

        # Restart: the waits are still there, and the item is still open work.
        second = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            pending = await second.prerequisites.pending_wait(item_id, "lane-a")
            assert pending is not None and pending.status == "open"
            item = await second.backlog_store.get_item(item_id)
            assert item is not None and item.closure is None
            # The dead leader's lease has lapsed; the waiter re-claims the very
            # same item and lands it, waking both requesters with one evidence.
            reclaimed = await second.prerequisites.ensure(
                self._request("lane-b"), at=t0 + timedelta(seconds=101)
            )
            assert reclaimed.leader is True and reclaimed.item_id == item_id
            evidence = ("run-1/node-1/artifact",)
            assert (
                await second.prerequisites.landed(
                    reclaimed,
                    actor="lane-b",
                    evidence_refs=evidence,
                    expected_version=item.version,
                    goal_revision=3,
                )
                == 2
            )
        finally:
            await second.aclose()

        # A second restart: the worker that died before wake delivery finds
        # its wake and resumes from the shared verified evidence.
        third = await wire_canonical_rsi(workspace_id=WS, actor=ACTOR, state_db=state_db)
        try:
            late = await third.prerequisites.pending_wait(item_id, "lane-a")
            assert late is not None and late.status == "woken"
            consumed = await third.prerequisites.consume(late.wait_id, waiter="lane-a")
            assert consumed.status == "consumed"
            assert consumed.evidence_refs == evidence
            # One authoritative item, closed once, for the whole scope.
            assert consumed.item_id == item_id
            closed = await third.backlog_store.get_item(item_id)
            assert closed is not None and closed.closure is not None
            assert tuple(closed.closure.evidence_refs) == evidence
        finally:
            await third.aclose()
