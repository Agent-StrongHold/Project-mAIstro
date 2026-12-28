"""Canonical-convergence wiring for the two RSI drivers (#50 / epic #552).

The adapters (``canonical_provenance``, ``work_source``,
``promotion_contract``) are proven elsewhere; these tests prove the *drivers
actually wired them*: the autorun campaign claims generic backlog work and
settles it against canonical Run identity, and the local loop records every
executed cycle as one canonical Run with an honest shared-contract leg on
each promotion review.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from maistro.backlog.agent_surface import AgentBacklogSurface
from maistro.backlog.model import BacklogItemStatus
from maistro.backlog.store import InMemoryBacklogStore
from maistro.projects.scope_store import InMemoryProjectScopeStore
from maistro.runs.model import RunStatus
from maistro.runs.store import InMemoryRunStore
from maistro.workspaces.backlog_history import InMemoryBacklogHistoryStore
from maistro_evolve.improvement import ImprovementKind
from maistro_rsi.autorun import AutorunConfig, _settle_sourced_objective, run_autonomous
from maistro_rsi.canonical_provenance import (
    RSI_WORK_ITEM_ID_KEY,
    CanonicalCycleRecord,
    RsiCycleProvenance,
)
from maistro_rsi.coordinator import CoordinatorResult, ExecutionReport, HypothesisEvidence
from maistro_rsi.htr import HypothesisTree
from maistro_rsi.intervention import Intervention, ReseedDirection
from maistro_rsi.local_loop import CycleOutcome, LocalRsiConfig, LocalRsiLoop
from maistro_rsi.work_source import RsiWorkSource

WS = "ws-convergence"
PROJECT = "proj-1"


async def _stack() -> tuple[
    RsiCycleProvenance, RsiWorkSource, InMemoryBacklogStore, InMemoryRunStore
]:
    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WS)
    runs = InMemoryRunStore(project_store=projects)
    provenance = RsiCycleProvenance(runs, workspace_id=WS, project_id=root.project_id)
    backlog = InMemoryBacklogStore()
    history = InMemoryBacklogHistoryStore()

    async def authorize(actor: str, workspace_id: str, action: str):
        if workspace_id != WS:
            return None
        return "editor" if actor == "rsi-campaign" else None

    surface = AgentBacklogSurface(backlog, authorize)
    work_source = RsiWorkSource(surface, history=history, backlog_store=backlog, project_id=PROJECT)
    return provenance, work_source, backlog, runs


def _autorun_config(tmp_path, **overrides) -> AutorunConfig:
    base = {
        "repo_url": "https://github.com/org/repo.git",
        "test_command": "pytest -q",
        "num_cycles": 1,
        "workspace_root": str(tmp_path),
    }
    base.update(overrides)
    return AutorunConfig(**base)


async def improving_executor(context):
    """The always-improving executor the settlement tests share."""
    return ExecutionReport(
        evidence=HypothesisEvidence(tests_passed=True, benchmarks_won=1, battles=1, improved=True)
    )


class TestAutorunCanonicalWiring:
    async def test_work_source_without_provenance_is_refused(self, tmp_path):
        """A claimed backlog item must be worked under canonical Run identity,
        never an RSI-private one — the wiring refuses the half-state."""
        _, work_source, _, _ = await _stack()
        config = _autorun_config(tmp_path)

        async def executor(context):
            return ExecutionReport(evidence=HypothesisEvidence())

        try:
            await run_autonomous(
                config,
                executor=executor,
                proposer=lambda ctx: "next",
                work_source=work_source,
            )
        except ValueError as exc:
            assert "work_source requires provenance" in str(exc)
        else:
            raise AssertionError("expected ValueError for work_source without provenance")

    async def test_campaign_claims_works_and_closes_it_with_run_evidence(self, tmp_path):
        provenance, work_source, backlog, runs = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Improve the router",
            details="make it faster",
            actor="human:owner",
            item_id="eng-001",
        )
        seen: list[str] = []

        async def executor(context):
            seen.append(context.node.hypothesis)
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=1, battles=1, improved=True
                )
            )

        await run_autonomous(
            _autorun_config(tmp_path),
            executor=executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )

        # The claimed objective was worked: it is the campaign's first cycle.
        assert seen and "Improve the router" in seen[0]
        # Every executed cycle left a completed canonical Run in the store.
        canonical = await runs.list_by_status(
            RunStatus.COMPLETED, limit=100, admission_source="rsi"
        )
        assert canonical, "the campaign's cycles must exist as canonical Runs"
        # The claimed item was closed with evidence citing the canonical Run.
        item = await backlog.get_item("eng-001")
        assert item is not None and item.status == BacklogItemStatus.DONE
        assert item.closure is not None
        cited = set(item.closure.evidence_refs)
        assert any(
            ref.startswith("run:") and ref[4:] in {r.run_id for r in canonical} for ref in cited
        )

    async def test_claimed_item_identity_rides_on_every_campaign_run(self, tmp_path):
        """The claimed BacklogItem's id and Goal binding are copied by reference
        onto every canonical Run the campaign admits (#50/#458): the Run alone
        says which authorized work it was — claiming never reassigns the Goal."""
        provenance, work_source, backlog, runs = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Improve the router",
            actor="human:owner",
            item_id="eng-003",
            goal_id="goal-9",
            goal_revision=4,
        )

        async def executor(context):
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=1, battles=1, improved=True
                )
            )

        await run_autonomous(
            _autorun_config(tmp_path),
            executor=executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )

        canonical = await runs.list_by_status(
            RunStatus.COMPLETED, limit=100, admission_source="rsi"
        )
        assert canonical, "the campaign's cycles must exist as canonical Runs"
        for run in canonical:
            assert run.provenance[RSI_WORK_ITEM_ID_KEY] == "eng-003"
            assert run.goal_id == "goal-9"
            assert run.goal_revision == 4

    async def test_claimed_binding_scopes_to_the_claimed_lineage(self, tmp_path):
        """The claimed identity rides only on the claimed lineage's Runs (#50).

        A campaign also executes nodes the claimed item never produced —
        here a configured seed — and stamping the claimed item's id and Goal
        binding onto those Runs would file durable evidence attributed to
        work the item never produced (the exact misattribution settlement
        refuses to close on).
        """
        provenance, work_source, backlog, runs = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Improve the router",
            actor="human:owner",
            item_id="eng-004",
            goal_id="goal-11",
            goal_revision=2,
        )

        async def executor(context):
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=0, battles=0, improved=False
                )
            )

        result = await run_autonomous(
            _autorun_config(
                tmp_path,
                num_cycles=3,
                seed_hypotheses=["unrelated seed work"],
            ),
            executor=executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )

        claimed_node = next(
            node
            for node in result.tree.nodes.values()
            if node.hypothesis.startswith("Improve the router")
        )

        def _in_claimed(node_id: str | None) -> bool:
            current: str | None = node_id
            while current is not None:
                if current == claimed_node.id:
                    return True
                current = result.tree.nodes[current].parent_id
            return False

        canonical = await runs.list_by_status(
            RunStatus.COMPLETED, limit=100, admission_source="rsi"
        )
        executed_cycles = {str(run.provenance["rsi_cycle_id"]) for run in canonical}
        # The campaign really did execute work outside the claimed lineage.
        assert any(not _in_claimed(cycle_id) for cycle_id in executed_cycles)
        assert any(_in_claimed(cycle_id) for cycle_id in executed_cycles)
        for run in canonical:
            if _in_claimed(str(run.provenance["rsi_cycle_id"])):
                assert run.provenance[RSI_WORK_ITEM_ID_KEY] == "eng-004"
                assert run.goal_id == "goal-11"
                assert run.goal_revision == 2
            else:
                assert RSI_WORK_ITEM_ID_KEY not in run.provenance
                assert run.goal_id is None and run.goal_revision is None

    async def test_unimproved_campaign_releases_the_claim(self, tmp_path):
        provenance, work_source, backlog, _ = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Try an improvement",
            actor="human:owner",
            item_id="eng-002",
        )

        async def executor(context):
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=0, battles=1, improved=False
                )
            )

        await run_autonomous(
            _autorun_config(tmp_path),
            executor=executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )

        # No proven improvement: the item stays open for the next claimant.
        item = await backlog.get_item("eng-002")
        assert item is not None and item.status != BacklogItemStatus.DONE

    async def test_resumed_tree_never_closes_a_new_item_on_stale_evidence(self, tmp_path):
        """A resumed tree is bound to the item actually claimed (P1 review).

        After invocation 1 closes eng-001, invocation 2 resumes the persisted
        tree and claims a *new* item eng-002. The tree's cumulative best
        (eng-001's proven improvement) must not settle eng-002: the new
        item's instruction is bound into the tree and worked, and closure is
        restricted to evidence from the claimed item's own executed lineage.
        """
        provenance, work_source, backlog, _ = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Improve the router",
            details="make it faster",
            actor="human:owner",
            item_id="eng-001",
        )
        config = _autorun_config(tmp_path)
        improving = ExecutionReport(
            evidence=HypothesisEvidence(
                tests_passed=True, benchmarks_won=1, battles=1, improved=True
            )
        )

        async def improving_executor(context):
            return improving

        # Invocation 1: claims eng-001, works it, closes it on the improvement.
        await run_autonomous(
            config,
            executor=improving_executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )
        closed = await backlog.get_item("eng-001")
        assert closed is not None and closed.status == BacklogItemStatus.DONE

        # Invocation 2 on the persisted tree: a new item is claimed ...
        await backlog.create_item(
            workspace_id=WS,
            title="Harden the parser",
            actor="human:owner",
            item_id="eng-002",
        )
        seen: list[str] = []

        async def unimproved_executor(context):
            seen.append(context.node.hypothesis)
            return ExecutionReport(
                evidence=HypothesisEvidence(
                    tests_passed=True, benchmarks_won=0, battles=1, improved=False
                )
            )

        await run_autonomous(
            config,
            executor=unimproved_executor,
            proposer=lambda ctx: "next",
            provenance=provenance,
            work_source=work_source,
            work_actor="rsi-campaign",
        )

        # ... and its instruction actually entered the tree and was worked.
        assert seen and seen[0].startswith("Harden the parser")
        # eng-001's stale cumulative best cannot close eng-002: no proven
        # improvement attributable to the newly claimed item's own work.
        item = await backlog.get_item("eng-002")
        assert item is not None and item.status != BacklogItemStatus.DONE

    async def test_discovered_directions_survive_closing_the_claimed_item(self):
        """Stall directions are filed even when settlement closes the item (P2).

        A campaign that stalls and *then* improves settles with ``close``
        before discovered work is filed — and the backlog forbids both
        decomposing a terminal parent and closing a parent with open
        children. Filing the directions as children of the claimed item
        therefore raised an uncaught ``BacklogClosureError`` that lost the
        campaign's discovered-work submissions. They must be filed
        standalone, linked by provenance instead of parentage.
        """
        _, work_source, backlog, _ = await _stack()
        await backlog.create_item(
            workspace_id=WS,
            title="Improve the router",
            actor="human:owner",
            item_id="eng-003",
        )
        sourced = await work_source.next_objective(actor="rsi-campaign", workspace_id=WS)
        assert sourced is not None and sourced.item_id == "eng-003"

        tree = HypothesisTree(root_hypothesis="Improve the router")
        node = tree.expand(tree.root_id, "Improve the router")
        node.evidence = HypothesisEvidence(
            tests_passed=True, benchmarks_won=1, battles=1, improved=True
        )
        result = CoordinatorResult(
            tree=tree,
            steps=[node.id],
            interventions=[
                Intervention(
                    index=0,
                    trigger_node_id=node.id,
                    stalled_cycles=2,
                    stall_threshold=2,
                    lineage=(),
                    archive=(),
                    directions=(ReseedDirection(text="Add caching to the parser"),),
                )
            ],
        )
        cycle = CanonicalCycleRecord(
            campaign_id="c1",
            cycle_id=node.id,
            run_id="run-1",
            node_run_id="nrun-1",
            attempt_id="att-1",
            run_status=RunStatus.COMPLETED.value,
            node_run_status=RunStatus.COMPLETED.value,
            attempt_status=RunStatus.COMPLETED.value,
        )

        # Must not raise: closure happens, and the direction is still filed.
        await _settle_sourced_objective(work_source, sourced, result, [cycle], actor="rsi-campaign")

        item = await backlog.get_item("eng-003")
        assert item is not None and item.status == BacklogItemStatus.DONE
        filed = await backlog.list_items(WS)
        filed = [i for i in filed if i.item_id != "eng-003"]
        assert len(filed) == 1
        child = filed[0]
        assert child.status == BacklogItemStatus.OPEN
        assert child.source == "rsi"
        assert child.parent_id is None
        assert "eng-003" in child.details


class TestDurableProfileRestart:
    """Restart composed on the production wiring's durable profile (#2952).

    The driver fixtures above run on hand-assembled in-memory stores; this
    class runs the autorun campaign through ``wire_canonical_rsi`` on a state
    database, re-wires it (a restart), and proves the canonical trail and the
    settled work survive, closed work is never re-claimed, and new work is
    consumable without reworking anything.
    """

    BACKLOG_MD = """# Backlog

## Engine

**[eng-101] Improve the router — Proposed**

Make every cycle an ordinary Run.
"""

    async def test_closed_work_survives_restart_and_is_never_reclaimed(self, tmp_path):
        pytest.importorskip("aiosqlite")
        from maistro_rsi.canonical_wiring import wire_canonical_rsi

        state_db = tmp_path / "state.db"
        backlog_md = tmp_path / "BACKLOG.md"
        backlog_md.write_text(self.BACKLOG_MD, encoding="utf-8")

        first = await wire_canonical_rsi(
            workspace_id=WS, actor="rsi-campaign", state_db=state_db, backlog_md=backlog_md
        )
        try:
            await run_autonomous(
                _autorun_config(tmp_path),
                executor=improving_executor,
                proposer=lambda ctx: "next",
                provenance=first.provenance,
                work_source=first.work_source,
                work_actor="rsi-campaign",
            )
        finally:
            await first.aclose()

        second = await wire_canonical_rsi(workspace_id=WS, actor="rsi-campaign", state_db=state_db)
        try:
            # The settled work is durable: closed, with its evidence intact.
            item = await second.backlog_store.get_item("eng-101")
            assert item is not None and item.status == BacklogItemStatus.DONE
            assert item.closure is not None and item.closure.evidence_refs

            # The canonical trail is durable and complete: every executed
            # cycle is a completed RSI Run carrying the claimed item's id.
            canonical = [
                run
                for status in RunStatus
                for run in await second.run_store.list_by_status(
                    status, limit=1_000, admission_source="rsi"
                )
            ]
            assert canonical, "the campaign's cycles must exist as durable canonical Runs"
            assert all(run.status is RunStatus.COMPLETED for run in canonical)
            assert all(run.provenance.get(RSI_WORK_ITEM_ID_KEY) == "eng-101" for run in canonical)

            # The closed item is ineligible: the restarted delivery claims
            # nothing, so restart admits no duplicate physical work.
            assert (
                await second.work_source.next_objective(actor="rsi-campaign", workspace_id=WS)
                is None
            )

            # Restart composes, it does not freeze: new authorized work is
            # claimable on the re-wired adapters.
            await second.backlog_store.create_item(
                workspace_id=WS, title="Follow-up work", actor="rsi-campaign", item_id="eng-102"
            )
            sourced = await second.work_source.next_objective(actor="rsi-campaign", workspace_id=WS)
            assert sourced is not None and sourced.item_id == "eng-102"
            await second.work_source.release(sourced, actor="rsi-campaign", reason="restart probe")
        finally:
            await second.aclose()


def _make_repo(path) -> None:
    """A minimal git repo the local loop can clone and improve."""
    import subprocess

    path.mkdir(parents=True, exist_ok=True)
    _git_cmd = ["git", "-C", str(path)]
    subprocess.run([*_git_cmd, "init", "-q"], check=True)
    subprocess.run([*_git_cmd, "config", "user.email", "rsi@test"], check=True)
    subprocess.run([*_git_cmd, "config", "user.name", "rsi-test"], check=True)
    (path / "value.txt").write_text("0\n", encoding="utf-8")
    subprocess.run([*_git_cmd, "add", "-A"], check=True)
    subprocess.run([*_git_cmd, "commit", "-q", "-m", "init"], check=True)


class TestLocalLoopCanonicalWiring:
    def test_each_executed_cycle_is_recorded_as_a_canonical_run(self, tmp_path):
        import asyncio

        projects = InMemoryProjectScopeStore()
        asyncio.run(projects.create_root(WS))
        root_created = None

        async def _setup():
            nonlocal root_created
            root_created = await projects.create_root(WS)

        asyncio.run(_setup())
        runs = InMemoryRunStore(project_store=projects)
        provenance = RsiCycleProvenance(runs, workspace_id=WS, project_id=root_created.project_id)

        repo = tmp_path / "src"
        _make_repo(repo)

        def bump(ws) -> None:
            f = ws / "value.txt"
            f.write_text(f.read_text() + "x\n", encoding="utf-8")

        async def apply(sandbox, workspace, model=None):
            bump(__import__("pathlib").Path(workspace))

        config = LocalRsiConfig(
            repo_path=str(repo),
            test_command="exit 0",
            work_root=str(tmp_path / "work"),
            report_dir=str(tmp_path / "report"),
            max_cycles=2,
        )
        loop = LocalRsiLoop(
            config,
            apply,
            provenance=provenance,
            campaign_id="camp-local",
            actor_principal_id="human:op-1",
        )
        result = loop.run()

        executed = [c for c in result.cycles if c.changed]
        assert executed, "fixture must produce real work"
        for outcome in executed:
            assert outcome.evaluation_run_ids, "each executed cycle must cite its Run"
        # The cited Runs are real, completed canonical Runs.
        import asyncio as _aio

        async def _fetch(run_id):
            return await runs.get_run(run_id)

        for outcome in executed:
            run = _aio.run(_fetch(outcome.evaluation_run_ids[0]))
            assert run is not None
            assert run.status is RunStatus.COMPLETED
            assert run.provenance.get("rsi_campaign_id") == "camp-local"

        # The promotion judgment is the PRE-MERGE one now (#302 conversion of
        # the checkpoint review): this fixture's candidates are judgment-path
        # (composite below the decisiveness floor, RLPHD cold-start), so the
        # pre-merge judge parks them BEFORE the fast-forward — the honest
        # report is a held candidate under flagged/, not a promotion record
        # for a merge the reviewer's model would deny. The flags carry the
        # same prediction metadata the checkpoint records used to carry.
        assert result.promotions == 0
        report_dir = tmp_path / "report"
        flagged = sorted((report_dir / "flagged").glob("*.json"))
        assert flagged
        # Every executed cycle was held exactly once, before its fast-forward:
        # the baseline carries none of the flagged candidates.
        assert len(flagged) == len(executed)
        for p in flagged:
            decision = json.loads(p.read_text())
            assert decision["predicted_p"] < decision["theta"]
            assert decision["review_path"] == "judgment"
            import subprocess

            ancestor = subprocess.run(
                [
                    "git",
                    "-C",
                    str(repo),
                    "merge-base",
                    "--is-ancestor",
                    decision["sha"],
                    "rsi-baseline",
                ],
                capture_output=True,
            )
            assert ancestor.returncode != 0, "a held candidate landed on the baseline"

    def test_the_review_pass_mints_shared_records_through_the_production_caller(
        self, tmp_path, monkeypatch
    ):
        """#2954 (epic #552, slice rsi-governed-promotion): the shared-governance
        CODE record for a kept RSI promotion is minted by the PRODUCTION review
        pass — ``run()`` → final checkpoint → ``_review_promotions`` → ``_record``
        → ``_shared_contract_leg`` → the real shared contract — not only by the
        leg called directly in the unit tests above.

        A decisive candidate (scorecard composite above the mechanical floor)
        takes the mechanical path: the pre-merge judge keeps it with no model,
        the fast-forward lands it, and the checkpoint review mints its shared
        record. The minted record must cite the canonical evaluation Run the
        loop recorded (real and COMPLETED in the run store), the evaluator
        provenance its trace note carries, the real base/head commit hashes, an
        authority outside the authoring path, and rollback metadata; the durable
        promotion record on disk must embed the minting result."""
        import asyncio
        import subprocess
        from pathlib import Path

        from maistro.governance.promotion import (
            REVERSAL_MECHANISM_BY_SCOPE,
            PromotionScope,
        )
        from maistro_evolve.scorecard import GateResult, MeasureKind, Scorecard, SignalScore
        from maistro_rsi import candidate_fitness
        from maistro_rsi import local_loop as local_loop_module
        from maistro_rsi.promotion_review import load_promotion_record, promotions_dir

        projects = InMemoryProjectScopeStore()
        root = asyncio.run(projects.create_root(WS))
        runs = InMemoryRunStore(project_store=projects)
        provenance = RsiCycleProvenance(runs, workspace_id=WS, project_id=root.project_id)

        repo = tmp_path / "src"
        _make_repo(repo)

        def bump(ws) -> None:
            f = ws / "value.txt"
            f.write_text(f.read_text() + "x\n", encoding="utf-8")

        async def apply(sandbox, workspace, model=None):
            bump(Path(workspace))

        def decisive_scorecard(cycle_dir, changed_files, **kwargs):
            """The production scorecard shape for a decisive clean candidate:
            gates green (including the #109 integrity gate carrying the loop's
            own trusted-oracle verdict), one decisive weighted signal."""
            return Scorecard(
                gates=[
                    GateResult(name="tests_pass", passed=True, reason="green"),
                    GateResult(
                        "evaluator_integrity",
                        True,
                        "oracle pinned",
                        detail={
                            "evaluator_digest": kwargs.get("evaluator_digest"),
                            "mutations": list(kwargs.get("evaluator_mutations") or []),
                            "authorized": bool(kwargs.get("evaluator_mutation_authorized")),
                        },
                    ),
                ],
                scores=[
                    SignalScore(
                        "capability",
                        MeasureKind.CALCULATED,
                        0.9,
                        1.0,
                        "decisive evidence",
                    )
                ],
            )

        monkeypatch.setattr(candidate_fitness, "evaluate_candidate", decisive_scorecard)
        # The tiny repo has no suite to collect; the inventory and coverage
        # signals are consumed by the (faked) scorecard, so give the loop
        # harmless stand-ins instead of running real collection against a
        # repo without tests.
        monkeypatch.setattr(
            local_loop_module,
            "collect_inventory",
            lambda root, args, **kw: SimpleNamespace(collection_ok=True, servable=[]),
        )
        monkeypatch.setattr(LocalRsiLoop, "_baseline_coverage", lambda self: None)

        config = LocalRsiConfig(
            repo_path=str(repo),
            test_command="exit 0",
            work_root=str(tmp_path / "work"),
            report_dir=str(tmp_path / "report"),
            max_cycles=2,
            use_fitness=True,
        )
        loop = LocalRsiLoop(
            config,
            apply,
            provenance=provenance,
            campaign_id="camp-governed",
            actor_principal_id="human:op-1",
        )
        result = loop.run()

        assert result.promotions == 2
        shas = [c.sha for c in result.cycles if c.promoted]
        assert len(shas) == 2

        # The durable promotion records embed the shared-contract minting.
        records_dir = promotions_dir(Path(config.report_dir))
        for i, sha in enumerate(shas, start=1):
            record = load_promotion_record(records_dir, sha)
            assert record is not None, f"no durable promotion record for {sha[:12]}"
            leg = record.decision["shared_contract"]
            assert leg["status"] == "recorded", leg
            assert leg["new_version"] == i
            assert leg["policy"] == "rsi-checkpoint-review-v1"
            assert leg["authority"] == "rsi-mechanical-policy-v1"

        # The ledger minted through the real shared contract, versions chained.
        minted = loop._shared_contract().ledger.records()
        assert [r.new_version for r in minted] == [1, 2]
        v1, v2 = minted

        # ...citing the canonical evaluation Runs the loop recorded — real,
        # completed Runs in the store, not fabricated ids.
        assert v1.evidence.evaluation_run_ids == (result.cycles[0].evaluation_run_ids[0],)
        assert v2.evidence.evaluation_run_ids == (result.cycles[1].evaluation_run_ids[0],)
        for cited in (v1.evidence.evaluation_run_ids[0], v2.evidence.evaluation_run_ids[0]):
            run = asyncio.run(runs.get_run(cited))
            assert run is not None
            assert run.status is RunStatus.COMPLETED

        # ...the evaluator provenance its trace note carries (the real #109
        # digest the loop computed, plus the note format version).
        for record in (v1, v2):
            assert "evaluator_oracle" in record.evidence.evaluator_versions
            assert record.evidence.evaluator_versions["evaluator_oracle"]
            assert "trace_note" in record.evidence.evaluator_versions

        # ...the real base/head commit hashes — v1 built on the baseline's
        # starting head, v2 built on exactly v1's head.
        init_sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert v1.prior_content_hash == init_sha
        assert v1.content_hash == shas[0]
        assert v2.prior_content_hash == shas[0]
        assert v2.content_hash == shas[1]

        # ...an authority outside the authoring path ("rsi" can never approve).
        for record in (v1, v2):
            assert record.approval.effective_authority == "rsi-mechanical-policy-v1"
            assert record.approval.effective_authority != "rsi"

        # ...and rollback metadata: the prior version is the target, reversal
        # is available, and the mechanism is the CODE scope's sanctioned one.
        assert v1.rollback.rollback_target_version == 0
        assert v2.rollback.rollback_target_version == 1
        for record in (v1, v2):
            assert record.rollback.reversible is True
            assert record.rollback.mechanism == REVERSAL_MECHANISM_BY_SCOPE[PromotionScope.CODE]

    def _loop(self, tmp_path) -> LocalRsiLoop:
        return LocalRsiLoop(
            LocalRsiConfig(
                repo_path=str(tmp_path / "repo"),
                test_command="exit 0",
                work_root=str(tmp_path / "work"),
            )
        )

    def test_shared_contract_leg_skips_without_canonical_runs(self, tmp_path):
        loop = self._loop(tmp_path)
        outcome = CycleOutcome(0, changed=True, tests_passed=True, promoted=True)
        leg = loop._shared_contract_leg(
            outcome,
            sha="b" * 40,
            built_on="a" * 40,
            touched_paths=["x.py"],
            note=None,
            decision={"outcome": "auto_keep_mechanical"},
        )
        assert leg["status"] == "skipped"
        assert "canonical evaluation Run" in leg["reason"]

    def test_shared_contract_leg_skips_without_evaluator_provenance(self, tmp_path):
        loop = self._loop(tmp_path)
        outcome = CycleOutcome(
            0, changed=True, tests_passed=True, promoted=True, evaluation_run_ids=("r1",)
        )
        leg = loop._shared_contract_leg(
            outcome,
            sha="b" * 40,
            built_on="a" * 40,
            touched_paths=["x.py"],
            note=None,
            decision={"outcome": "auto_keep_mechanical"},
        )
        assert leg["status"] == "skipped"
        assert "evaluator version provenance" in leg["reason"]

    def test_shared_contract_leg_records_a_kept_promotion(self, tmp_path):
        loop = self._loop(tmp_path)
        note = SimpleNamespace(evaluator={"evaluator_digest": "digest-1"}, version=2)
        outcome = CycleOutcome(
            1,
            changed=True,
            tests_passed=True,
            promoted=True,
            sha="b" * 40,
            kind=ImprovementKind.PERF,
            evaluation_run_ids=("run-1",),
        )
        leg = loop._shared_contract_leg(
            outcome,
            sha="b" * 40,
            built_on="a" * 40,
            touched_paths=["packages/app/src/thing.py"],
            note=note,
            decision={"outcome": "auto_keep_mechanical", "reason": "gates green"},
        )
        assert leg["status"] == "recorded", leg
        assert leg["new_version"] == 1
        assert leg["policy"] == "rsi-checkpoint-review-v1"
        assert leg["authority"] == "rsi-mechanical-policy-v1"
        # A second kept promotion on the same subject chains the version.
        second = loop._shared_contract_leg(
            outcome,
            sha="c" * 40,
            built_on="b" * 40,
            touched_paths=["packages/app/src/other.py"],
            note=note,
            decision={"outcome": "auto_keep_judgment", "reason": "reviewer keep"},
        )
        assert second["status"] == "recorded", second
        assert second["new_version"] == 2

    def test_shared_contract_leg_reports_a_refusal_loudly(self, tmp_path):
        from maistro_rsi.sensitive_paths import EVALUATOR_ORACLE_PATTERNS

        loop = self._loop(tmp_path)
        note = SimpleNamespace(evaluator={"evaluator_digest": "d"}, version=1)
        outcome = CycleOutcome(
            1,
            changed=True,
            tests_passed=True,
            promoted=True,
            sha="b" * 40,
            evaluation_run_ids=("run-1",),
        )
        leg = loop._shared_contract_leg(
            outcome,
            sha="b" * 40,
            built_on="a" * 40,
            touched_paths=[EVALUATOR_ORACLE_PATTERNS[0], "x.py"],
            note=note,
            decision={"outcome": "auto_keep_mechanical"},
        )
        assert leg["status"] == "refused", leg
        assert leg["reason"]
