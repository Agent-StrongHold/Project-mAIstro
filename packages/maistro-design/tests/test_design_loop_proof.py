"""The M7-A6 public proof: one Goal, one pack, one planted failure, one refine.

Walks the fixed proof scenario (`docs/product/M7-A6-DESIGN-LOOP-PROOF.md`)
end to end through canonical APIs only — the ``product`` pack's Graph executed
as one Run on the canonical spine (``run_durable_graph`` over
``CanonicalDurableRunStore``), Rubric revisions in the ``RubricStore``, eval
records as spine-validated ``RunEvalScore`` rows, fence decisions as answers
to canonical human pauses, and lineage read back out of the store with
``maistro.runs.lineage``.

Acceptance mapping (each test class names the criteria it proves):

- AC "Planted Rubric failure is visible on the Run before refine"
  → ``TestPlantedFailureIsDurableEvidence``
- AC "Fence: park, then redirect-Rubric, then accept after refine" and
  AC "Refresh mid-loop restores Goal, Rubric, Run, fence, and eval records"
  → ``TestFenceCycleIsCanonical`` (every mid-loop state is re-read from the
  stores, which is what a refresh restores from)
- AC "After refine, both Attempts are visible; the accepted artifact names
  the winning Attempt" → ``TestRefineAttemptsAndAcceptance``
- AC "Canvas-unavailable path is honest; Canvas-available path shares the
  same Run id" → ``TestCanvasHonesty``
- AC "Lineage from artifact → Attempt → NodeRun → Run → Graph → Rubric
  revision → Goal revision is complete" → ``TestLineageIsQueryable``
- AC "No production path in the proof uses client timers for pipeline
  stages" → the driver has no sleeps or timers; ``test_proof_advances_only_on
  _decisions`` pins that the parked Run never moves without an answer.

Both durable backends are exercised: the in-memory store and the SQLite
store (a real on-disk-format database; the Postgres leg of the spine is
covered by the conformance suites in ``maistro-core``).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

import pytest

from maistro.graph.durable_runs import (
    CanonicalDurableRunStore,
    InMemoryGraphContinuationStore,
    RunStatus,
)
from maistro.graph.durable_runs.attempt_executor import (
    resume_durable_graph,
    run_durable_graph,
)
from maistro.graph.durable_runs.launch import durable_graph_launch_provenance
from maistro.graph.durable_runs.stores import answer_record
from maistro.graph.nodes.base import PAUSE_AWAITING_HUMAN_REVIEW
from maistro.ontology import InMemoryOntology
from maistro.ontology.rubric import RubricGate, RubricProvenance
from maistro.projects.rubric_store import GoalRevisionSnapshot, RubricStore
from maistro.runs.eval import eval_summary
from maistro.runs.sqlite_store import SqliteRunStore
from maistro.runs.store import InMemoryRunStore
from maistro_design import proof as proof_module
from maistro_design.packs import PackRegistry, pack_graph_template
from maistro_design.proof import (
    _CLAIM_EVIDENCE_CITATION,
    PLANTED_DIMENSION_ID,
    PRODUCT_GOAL_STATEMENT,
    PROOF_GOAL_ID,
    InMemoryGoalRevisionCatalog,
    _proof_node_resolver,
    pack_rubric_dimensions,
    run_design_loop_proof,
    score_artifact_against_rubric,
)

WORKSPACE_ID = "ws-795-proof"

#: The thick product catalog's dimension ids (M7-A9, #985), in manifest
#: order — the full set the proof's Rubric revisions carry.
_PRODUCT_DIMENSION_IDS = (
    "job",
    "metric",
    "scope",
    "surface",
    "empty",
    "authority",
)
#: The spec fields the presence-check dimensions read (everything but the
#: planted ``authority`` dimension, which reads the claims' citations).
_SPEC_FIELDS = {
    "job": "Keep one hydration promise on a single-SKU store page",
    "metrics": ["Return rate under 2% in the first 30 days"],
    "surfaces": ["store"],
    "non_goals": ["No marketplace listings", "No B2B pricing"],
    "empty_state": "An empty store page renders the first-product guide",
}


@pytest.fixture(params=["memory", "sqlite"])
async def proof_spine(request: pytest.FixtureRequest) -> Any:
    from maistro.projects.scope_store import InMemoryProjectScopeStore

    projects = InMemoryProjectScopeStore()
    root = await projects.create_root(WORKSPACE_ID)
    project = await projects.create(
        workspace_id=WORKSPACE_ID, parent_project_id=root.project_id, name="Proof"
    )
    goals = InMemoryGoalRevisionCatalog()
    rubrics = RubricStore(InMemoryOntology(), goals)
    if request.param == "memory":
        yield InMemoryRunStore(project_store=projects), rubrics, goals, project.project_id
        return
    import aiosqlite

    conn = await aiosqlite.connect(":memory:")
    store = SqliteRunStore(conn, project_store=projects)
    await store.ensure_schema()
    try:
        yield store, rubrics, goals, project.project_id
    finally:
        await conn.close()


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestPlantedFailureIsDurableEvidence:
    async def test_planted_failure_is_visible_before_refine(self, proof_spine: Any) -> None:
        """The seeded artifact genuinely fails ``claim_evidence`` on Rubric v1."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        # v1 records survive on the Run after everything that followed.
        summary_v1 = await eval_summary(
            run_store,
            proof.run_id,
            rubric_id=proof.rubric_id,
            rubric_revision=proof.rubric_revision_initial,
            dimension_ids=list(_PRODUCT_DIMENSION_IDS),
        )
        assert summary_v1.complete
        assert summary_v1.failed_dimensions == (PLANTED_DIMENSION_ID,)
        failed = summary_v1.latest_by_dimension[PLANTED_DIMENSION_ID]
        # The record names the exact spine triple it scored: the evaluate
        # NodeRun and its first Attempt, at the exact revisions applied.
        assert failed.run_id == proof.run_id
        assert failed.node_run_id == proof.node_run_ids["evaluate.rubric"]
        assert failed.goal_id == PROOF_GOAL_ID
        assert failed.goal_revision == 1
        assert failed.rubric_revision == proof.rubric_revision_initial
        assert failed.detail["reasons"] == ["claim 0 has no evidence"]
        # Nothing justified a pass, so the failing record cites nothing.
        assert failed.evidence_pointers == []

    async def test_the_planted_failure_is_real_not_scripted(self, proof_spine: Any) -> None:
        """The scorer fails any unevidenced claim, passes an evidenced one."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        rubric_v1 = await rubrics.get_revision(proof.rubric_id, proof.rubric_revision_initial)
        assert rubric_v1 is not None
        unevidenced = {
            "claims": [{"text": "c", "evidence": None}],
            **_SPEC_FIELDS,
        }
        scores = {s.dimension_id: s for s in score_artifact_against_rubric(unevidenced, rubric_v1)}
        assert scores[PLANTED_DIMENSION_ID].passed is False
        # An unevidenced artifact cites nothing: the empty pointer list is
        # truthful, not a lost lineage.
        assert scores[PLANTED_DIMENSION_ID].evidence_pointers == []
        evidenced = {
            "claims": [
                {"text": "c", "evidence": "source:x#1"},
                {"text": "c2", "evidence": "source:x#1"},
                {"text": "c3", "evidence": "source:y#2"},
            ],
            **_SPEC_FIELDS,
        }
        scores = {s.dimension_id: s for s in score_artifact_against_rubric(evidenced, rubric_v1)}
        assert scores[PLANTED_DIMENSION_ID].passed is True
        # The evidence record names the citations that justified the pass —
        # deduped, first-seen order — and only the evidence dimension cites.
        assert scores[PLANTED_DIMENSION_ID].evidence_pointers == [
            "source:x#1",
            "source:y#2",
        ]
        assert scores["job"].evidence_pointers == []
        assert scores["surface"].evidence_pointers == []


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestFenceCycleIsCanonical:
    async def test_park_redirect_and_accept_are_canonical_pauses(self, proof_spine: Any) -> None:
        """Park → redirect-Rubric → accept, with the parked states proven."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        # The Run the loop ended with is one Run: same id everywhere.
        for node in proof.lineage.node_runs:
            assert node.run_id == proof.run_id
        assert proof.lineage.status == "completed"

        # redirect-Rubric: revision 2 exists, bound to the SAME Goal
        # revision; revision 1 is intact and immutable.
        v1 = await rubrics.get_revision(proof.rubric_id, proof.rubric_revision_initial)
        v2 = await rubrics.get_revision(proof.rubric_id, proof.rubric_revision_redirected)
        assert v1 is not None and v2 is not None
        assert v2.revision == v1.revision + 1
        assert (v2.goal_id, v2.goal_revision) == (v1.goal_id, v1.goal_revision)
        assert v1.dimensions == v2.dimensions  # the redirect re-stated, not rewrote

        # The Run's provenance names the scenario's Goal/Rubric identity.
        run = await run_store.get_run(proof.run_id)
        assert run is not None
        assert run.provenance["goal_id"] == PROOF_GOAL_ID
        assert run.provenance["pack_id"] == "product"
        assert (
            PRODUCT_GOAL_STATEMENT
            in run.provenance["durable_graph_launch"]["initial_inputs"]["payload"]["goal_statement"]
        )

    async def test_refresh_mid_loop_restores_every_record(self, proof_spine: Any) -> None:
        """A fresh store handle mid-loop re-reads Goal, Rubric, Run, eval records."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        # "Refresh": every fact is queried again from the stores alone.
        reread_run = await run_store.get_run(proof.run_id)
        assert reread_run is not None
        assert reread_run.status is RunStatus.COMPLETED
        scores = await run_store.list_eval_scores(proof.run_id)
        # Six dimensions at v1 (one failing) + six passing at v2.
        assert len(scores) == 12
        v1_failed = [s for s in scores if s.rubric_revision == 1 and not s.passed]
        assert [s.dimension_id for s in v1_failed] == [PLANTED_DIMENSION_ID]
        assert await rubrics.get_revision(proof.rubric_id, 1) is not None
        assert await rubrics.get_revision(proof.rubric_id, 2) is not None
        assert goals.resolve(PROOF_GOAL_ID, 1) is not None


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestRefineAttemptsAndAcceptance:
    async def test_both_attempts_visible_and_artifact_names_the_winner(
        self, proof_spine: Any
    ) -> None:
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        evaluate = next(n for n in proof.lineage.node_runs if n.node_name == "evaluate.rubric")
        refine = next(n for n in proof.lineage.node_runs if n.node_name == "refine.revise")
        # The evaluate NodeRun kept both of its Attempts: the planted-failure
        # visit and the redirect-resolution visit.
        assert [a.ordinal for a in evaluate.attempts] == [1, 2]
        # The refine NodeRun kept the proposal visit, the re-evaluation
        # Attempt opened by open_re_eval_attempt, and the accept visit.
        assert [a.ordinal for a in refine.attempts] == [1, 2, 3]
        assert proof.re_eval_attempt_id == refine.attempts[1].attempt_id

        # The failed record is preserved, not rewritten, and the winning
        # Attempt's records all pass.
        failed_records = [s for s in proof.lineage.eval_scores if not s.passed]
        assert len(failed_records) == 1
        assert failed_records[0].attempt_id == evaluate.attempts[0].attempt_id
        winning = [s for s in proof.lineage.eval_scores if s.attempt_id == proof.re_eval_attempt_id]
        assert len(winning) == 6
        assert all(s.passed for s in winning)
        assert all(s.rubric_revision == proof.rubric_revision_redirected for s in winning)
        # The passing claim_evidence record cites the exact repair citation,
        # so the score-to-evidence lineage is readable from the canonical
        # record alone — no excavation of the Attempt payload required.
        claim_score = next(s for s in winning if s.dimension_id == PLANTED_DIMENSION_ID)
        assert claim_score.evidence_pointers == [_CLAIM_EVIDENCE_CITATION]
        assert all(
            s.evidence_pointers == [] for s in winning if s.dimension_id != PLANTED_DIMENSION_ID
        )

        # The accepted artifact names the winning Attempt (and the refine
        # Attempt that produced it).
        accepted = proof.accepted_artifact["accepted"]
        assert accepted["re_eval_attempt_id"] == proof.re_eval_attempt_id
        assert accepted["produced_by_attempt"] == refine.attempts[0].attempt_id
        assert accepted["decision"] == "accept"
        assert accepted["rubric_revision"] == proof.rubric_revision_redirected
        # ...and every claim on it is evidenced — the refine really repaired
        # the planted failure.
        assert all(c["evidence"] for c in proof.accepted_artifact["claims"])


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestCanvasHonesty:
    async def test_canvas_unavailable_is_recorded_not_faked(self, proof_spine: Any) -> None:
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        canvas = proof.accepted_artifact["backends"]["canvas"]
        assert canvas["produced"] is False
        assert canvas["available"] is False
        assert "no canvas artifact exists" in canvas["reason"]
        # The loop still completed on the non-Canvas branch — same Run.
        assert proof.lineage.status == "completed"
        assert proof.accepted_artifact["backends"]["builders"]["produced"] is True

    async def test_canvas_available_produces_on_the_same_run_id(self, proof_spine: Any) -> None:
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
            canvas_available=True,
        )
        canvas = proof.accepted_artifact["backends"]["canvas"]
        assert canvas["produced"] is True
        assert canvas["artifact"] == "hero-banner"
        # Same Run: the canvas work is node evidence on this Run's spine.
        builders = proof.accepted_artifact["backends"]["builders"]
        assert canvas["attempt_id"] and builders["attempt_id"]
        assert proof.lineage.status == "completed"


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestLineageIsQueryable:
    async def test_lineage_is_complete_from_artifact_to_goal(self, proof_spine: Any) -> None:
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        lineage = proof.lineage
        # artifact → Attempt → NodeRun (the accepted artifact's producing chain)
        node_run, _attempt = lineage.find_artifact(proof.accepted_artifact)
        assert node_run.node_name == "refine.revise"
        assert node_run.run_id == proof.run_id
        # Run → Graph: the executed pack template identity, snapshotted on the
        # Run. `instantiate()` mints a fresh graph_id, so the pack identity is
        # proven by the snapshot's own source_template provenance, not the id.
        assert lineage.graph_id
        assert lineage.graph_content_hash
        definition = json.loads(lineage.graph_definition_json)
        assert definition["source_template"]["template_id"] == "pack.product"
        assert '"pack.phase"' in lineage.graph_definition_json
        # Run → Rubric revision → Goal revision: both revisions the Run scored
        # against, each naming the same Goal revision, from eval records only.
        assert {b.rubric_revision for b in lineage.rubric_bindings} == {
            proof.rubric_revision_initial,
            proof.rubric_revision_redirected,
        }
        for binding in lineage.rubric_bindings:
            assert (binding.goal_id, binding.goal_revision) == (PROOF_GOAL_ID, 1)
            assert binding.rubric_id == proof.rubric_id
        # Every stage the scenario promises exists as a persisted NodeRun,
        # carrying the Graph definition's semantic name.
        assert [n.node_name for n in lineage.node_runs] == [
            "explore.positioning",
            "explore.audience",
            "explore.artifact_plan",
            "execute.produce",
            "evaluate.rubric",
            "refine.revise",
        ]
        # Explore outputs are durable artifacts on their own NodeRuns, keyed
        # by the minted node id the spine executed.
        explore_nodes = [n for n in lineage.node_runs if n.node_name.startswith("explore.")]
        for node in explore_nodes:
            payload = (node.result or {}).get("payload", {}).get("explore", {})
            assert node.node_id in payload

    async def test_an_artifact_the_run_never_made_has_no_lineage(self, proof_spine: Any) -> None:
        from maistro.runs import ArtifactNotInRunLineage

        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        with pytest.raises(ArtifactNotInRunLineage):
            proof.lineage.find_artifact({"artifact_kind": "artifact-from-nowhere"})


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestNoTimers:
    async def test_proof_advances_only_on_decisions(self, proof_spine: Any) -> None:
        """A parked Run moves when a person answers — never on its own."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        # The two fence pauses are recorded in the durable graph state as
        # human pauses, and the Run's total wall-clock cost is three walks —
        # there is no polling loop to wait out.
        run = await run_store.get_run(proof.run_id)
        assert run is not None
        assert run.finished_at is not None
        # The parked windows carried the decision vocabulary.
        accepted = proof.accepted_artifact["accepted"]
        assert accepted["answered_at"]


async def _park_at_first_fence(
    run_store: Any, rubrics: RubricStore, goals: Any, project_id: str
) -> tuple[Any, Any, dict[str, str], Any, Any]:
    """Drive the proof scenario to its first park, exactly as the driver does.

    Mirrors the first half of ``run_design_loop_proof`` (Goal revision, Rubric
    revision 1, the pack Graph admitted as a Run, one walk) and stops at the
    ``evaluate.accept`` fence. Returns the driver's own handles — the durable
    store, the node resolver, the semantic-name → node-id map, the parked
    record, and Rubric revision 1 — so a test can stand at the fence and try
    to move the Run through the real executor.
    """
    goals.register_goal(
        GoalRevisionSnapshot(
            goal_id=PROOF_GOAL_ID,
            goal_revision=1,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        ),
    )
    pack = PackRegistry.builtin().get("product")
    rubric_v1 = await rubrics.create(
        workspace_id=WORKSPACE_ID,
        project_id=project_id,
        goal_id=PROOF_GOAL_ID,
        goal_revision=1,
        dimensions=pack_rubric_dimensions(pack),
        gate=RubricGate(pass_threshold=80.0),
        provenance=RubricProvenance(
            authored_by="proof-runner", origin="pack", pack_id=pack.pack_id.value
        ),
    )
    graph = pack_graph_template(pack, workspace_id=WORKSPACE_ID).instantiate(project_id=project_id)
    launch_inputs = {"payload": {"goal_statement": PRODUCT_GOAL_STATEMENT}}
    durable = CanonicalDurableRunStore(run_store, InMemoryGraphContinuationStore())
    admitted = await run_store.create_run(
        graph,
        initial_status=RunStatus.QUEUED,
        actor_principal_id="proof-runner",
        provenance={
            "goal_id": PROOF_GOAL_ID,
            "goal_revision": 1,
            "rubric_id": rubric_v1.rubric_id,
            "rubric_revision": rubric_v1.revision,
            "pack_id": pack.pack_id.value,
            "proof": "M7-A6",
            **durable_graph_launch_provenance(inputs=launch_inputs),
        },
    )
    resolver = _proof_node_resolver(run_store, rubrics, rubric_v1.rubric_id)
    node_ids = {node.name: node.node_id for node in graph.nodes}
    record = await run_durable_graph(
        graph,
        store=durable,
        node_resolver=resolver,
        run_id=admitted.run_id,
        run_store=run_store,
        inputs=launch_inputs,
    )
    assert record.run.status is RunStatus.PAUSED
    return durable, resolver, node_ids, record, rubric_v1


def _assert_human_pause_without_deadline(record: Any, node_id: str) -> dict[str, Any]:
    """The node's parked state is a canonical human pause with no wakeup time.

    ``resume_at`` is the durable executor's timer: a pause that carries one
    resumes on its own when the deadline passes. The proof's fences must carry
    none — only a person's answer moves them.
    """
    pauses = record.graph_state.metadata["pauses"]
    assert node_id in pauses
    pause = pauses[node_id]
    assert pause["kind"] == "hitl"
    assert pause["resume_at"] is None
    assert pause["metadata"]["fence_point"] == "evaluate.accept"
    return pause


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestRunNeverAdvancesWithoutDecision:
    """The parked Run moves when — and only when — a person answers.

    ``test_proof_advances_only_on_decisions`` observes a *completed* Run; a
    timer-driven driver would complete too, so that test alone cannot tell
    the two apart. This class stands at the fence itself, through the real
    durable executor: the parked proof Run is a canonical human pause with no
    wakeup deadline, the resume path refuses it while no answer exists and
    leaves the parked record untouched, and the person's answer is what moves
    it — to the next fence, which is again a human pause.
    """

    async def test_parked_run_refuses_resume_until_a_person_answers(self, proof_spine: Any) -> None:
        run_store, rubrics, goals, project_id = proof_spine
        durable, resolver, node_ids, record, rubric_v1 = await _park_at_first_fence(
            run_store, rubrics, goals, project_id
        )
        run_id = record.run.run_id
        evaluate_id = node_ids["evaluate.rubric"]
        refine_id = node_ids["refine.revise"]

        # Parked in a canonical human pause at the fence — with no wakeup
        # deadline, and no decision recorded from anyone.
        assert record.run.status is RunStatus.PAUSED
        assert record.resume_at is None
        _assert_human_pause_without_deadline(record, evaluate_id)
        assert record.hitl_answers == {}

        # No decision: the resume path refuses, and the parked record is the
        # same record it was — same version, same pause, still no answer.
        with pytest.raises(ValueError, match="must receive an answer before resume"):
            await resume_durable_graph(
                run_id, store=durable, node_resolver=resolver, run_store=run_store
            )
        still = await durable.get(run_id)
        assert still is not None
        assert still.version == record.version
        assert still.run.status is RunStatus.PAUSED
        assert still.graph_state.metadata["pauses"] == record.graph_state.metadata["pauses"]
        assert still.hitl_answers == {}

        # The person's redirect is the only thing that moves it — and it moves
        # it to the *next* fence (the refine proposal), which is a human pause
        # too: the evaluate fence is behind, exactly one decision is on the
        # record, and it is the answered fence that moved.
        rubric_v2 = await rubrics.update_dimensions(
            rubric_v1.rubric_id,
            dimensions=[d.model_copy(deep=True) for d in rubric_v1.dimensions],
        )
        answered = answer_record(
            record,
            evaluate_id,
            {"decision": "redirect_rubric", "rubric_id": rubric_v2.rubric_id},
        )
        await durable.update(answered)
        record = await resume_durable_graph(
            run_id, store=durable, node_resolver=resolver, run_store=run_store
        )
        assert record.run.status is RunStatus.PAUSED
        assert record.resume_at is None
        assert evaluate_id not in record.graph_state.metadata["pauses"]
        refine_pause = _assert_human_pause_without_deadline(record, refine_id)
        assert refine_pause["metadata"]["proposal"] == "accept"
        assert set(record.hitl_answers) == {evaluate_id}
        assert record.hitl_answers[evaluate_id]["decision"] == "redirect_rubric"

        # The second fence holds the same rule: parked, no deadline, and the
        # resume path refuses until the person accepts.
        with pytest.raises(ValueError, match="must receive an answer before resume"):
            await resume_durable_graph(
                run_id, store=durable, node_resolver=resolver, run_store=run_store
            )
        still = await durable.get(run_id)
        assert still is not None
        assert still.version == record.version
        assert still.run.status is RunStatus.PAUSED
        assert still.graph_state.metadata["pauses"] == record.graph_state.metadata["pauses"]
        assert set(still.hitl_answers) == {evaluate_id}

    async def test_lineage_carries_every_attempt_of_every_node_run(self, proof_spine: Any) -> None:
        """Lineage names every Attempt exactly, not "at least one per node"."""
        run_store, rubrics, goals, project_id = proof_spine
        proof = await run_design_loop_proof(
            run_store,
            rubrics,
            goals,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
        # Explore x1 each, Execute x1, Evaluate x2 (planted-failure visit,
        # redirect-resolution visit), Refine x3 (proposal, re-evaluation
        # Attempt, accept) -- nine Attempts, every one on this Run's spine.
        assert {n.node_name: [a.ordinal for a in n.attempts] for n in proof.lineage.node_runs} == {
            "explore.positioning": [1],
            "explore.audience": [1],
            "explore.artifact_plan": [1],
            "execute.produce": [1],
            "evaluate.rubric": [1, 2],
            "refine.revise": [1, 2, 3],
        }
        attempts = [a for n in proof.lineage.node_runs for a in n.attempts]
        assert len(attempts) == 9
        assert {a.node_run_id for a in attempts} == set(proof.node_run_ids.values())
        # The re-evaluation Attempt's durable result is itself a parked
        # continuation naming the canonical human-pause reason — the fence,
        # not a clock, is what it waits on.
        refine = next(n for n in proof.lineage.node_runs if n.node_name == "refine.revise")
        re_eval = next(a for a in refine.attempts if a.attempt_id == proof.re_eval_attempt_id)
        assert re_eval.result["status"] == "paused"
        assert re_eval.result["metadata"]["paused_reason"] == PAUSE_AWAITING_HUMAN_REVIEW
        assert re_eval.result["metadata"]["fence_point"] == "evaluate.accept"


def test_proof_driver_imports_no_timer_primitives() -> None:
    """Static tripwire: the driver cannot sleep, schedule, or time out.

    The behavioral proof above shows a parked Run refuses to move unanswered;
    this pins the other half — that no timer primitive is even reachable in
    the driver. ``proof.py`` imports neither ``asyncio`` nor ``time`` and
    calls no scheduling primitive, so a timer cannot be introduced into the
    proof without this test failing.
    """
    source = Path(proof_module.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source, filename="proof.py")
    imported_roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_roots |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported_roots.add((node.module or "").split(".")[0])
    assert not imported_roots & {"asyncio", "time"}, (
        f"timer-capable import in the proof driver: {sorted(imported_roots & {'asyncio', 'time'})}"
    )
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    scheduling = {"sleep", "call_later", "call_at", "call_soon", "wait_for", "Timer"}
    assert not called & scheduling, (
        f"scheduling primitive called in the proof driver: {sorted(called & scheduling)}"
    )


# ---------------------------------------------------------------------------
# Degenerate paths: every guard on the proof path fails closed, loudly, and
# names what was missing. These pin the unhappy arcs the happy-path proof walk
# never reaches — a scorer that silently passes a field-less artifact, a fence
# node that accepts a decision it does not know, an acceptance built from
# caller memory instead of durable evidence.
# ---------------------------------------------------------------------------


def _proof_rubric(rubrics: RubricStore, goals: Any, project_id: str) -> Any:
    """Rubric revision 1, built exactly the way the driver builds it."""
    from maistro.ontology.rubric import RubricGate, RubricProvenance
    from maistro.projects.rubric_store import GoalRevisionSnapshot
    from maistro_design.packs import PackRegistry
    from maistro_design.proof import pack_rubric_dimensions

    goals.register_goal(
        GoalRevisionSnapshot(
            goal_id=PROOF_GOAL_ID,
            goal_revision=1,
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
        )
    )
    pack = PackRegistry.builtin().get("product")
    return rubrics.create(
        workspace_id=WORKSPACE_ID,
        project_id=project_id,
        goal_id=PROOF_GOAL_ID,
        goal_revision=1,
        dimensions=pack_rubric_dimensions(pack),
        gate=RubricGate(pass_threshold=80.0),
        provenance=RubricProvenance(
            authored_by="proof-runner", origin="pack", pack_id=pack.pack_id.value
        ),
    )


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestScorerDegeneratePaths:
    async def test_missing_prose_fields_fail_with_their_reasons(self, proof_spine: Any) -> None:
        """An artifact with evidenced claims but a bare spec fails exactly the
        five presence dimensions — and only them."""
        _run_store, rubrics, goals, project_id = proof_spine
        rubric = await _proof_rubric(rubrics, goals, project_id)
        artifact = {"claims": [{"text": "c", "evidence": "source:x#1"}]}
        verdicts = {s.dimension_id: s for s in score_artifact_against_rubric(artifact, rubric)}
        assert verdicts[PLANTED_DIMENSION_ID].passed is True
        assert verdicts["job"].passed is False
        assert verdicts["job"].detail["reasons"] == ["no job statement on the artifact"]
        assert verdicts["metric"].passed is False
        assert verdicts["metric"].detail["reasons"] == ["no success metric on the artifact"]
        assert verdicts["scope"].passed is False
        assert verdicts["scope"].detail["reasons"] == ["no non-goal fence on the artifact"]
        assert verdicts["surface"].passed is False
        assert verdicts["surface"].detail["reasons"] == ["no surface named on the artifact"]
        assert verdicts["empty"].passed is False
        assert verdicts["empty"].detail["reasons"] == ["no empty/error state on the artifact"]

    async def test_planted_dimension_fails_when_there_are_no_claims(self, proof_spine: Any) -> None:
        """A claim-free artifact cannot pass the authority dimension by
        vacuity: ``no claims to evaluate`` is a failure, not a pass."""
        _run_store, rubrics, goals, project_id = proof_spine
        rubric = await _proof_rubric(rubrics, goals, project_id)
        artifact = {"claims": [], **_SPEC_FIELDS}
        verdicts = {s.dimension_id: s for s in score_artifact_against_rubric(artifact, rubric)}
        assert verdicts[PLANTED_DIMENSION_ID].passed is False
        assert verdicts[PLANTED_DIMENSION_ID].detail["reasons"] == ["no claims to evaluate"]
        assert verdicts["job"].passed is True
        assert verdicts["surface"].passed is True

    async def test_raw_scores_sit_on_the_declared_anchor_scale(self, proof_spine: Any) -> None:
        """The declared 1-5 anchor scale is what the scorer records: a pass
        is the high anchor, a fail the low anchor — never a synthetic value
        outside the range the manifest names."""
        _run_store, rubrics, goals, project_id = proof_spine
        rubric = await _proof_rubric(rubrics, goals, project_id)
        evidenced = {"claims": [{"text": "c", "evidence": "source:x#1"}], **_SPEC_FIELDS}
        scores = score_artifact_against_rubric(evidenced, rubric)
        assert all(s.raw_score == 5.0 for s in scores)
        assert all(s.passed for s in scores)
        failing = score_artifact_against_rubric({"claims": []}, rubric)
        assert all(s.raw_score == 1.0 and not s.passed for s in failing)

    async def test_rubric_projection_carries_the_manifest_thickness(self, proof_spine: Any) -> None:
        """The ontology projection keeps the thick catalog's weights, anchors,
        and declared method — the judgment a Goal instantiates is the pack's
        own, not a flattened name list."""
        from maistro.ontology.rubric import NumericScale, ScoringMethod

        _run_store, rubrics, goals, project_id = proof_spine
        rubric = await _proof_rubric(rubrics, goals, project_id)
        assert [d.id for d in rubric.dimensions] == list(_PRODUCT_DIMENSION_IDS)
        assert [d.weight for d in rubric.dimensions] == [0.22, 0.20, 0.18, 0.16, 0.12, 0.12]
        for dimension in rubric.dimensions:
            assert dimension.method is ScoringMethod.MODEL_JUDGE
            scale = dimension.scale.numeric
            assert scale is not None and (scale.min_value, scale.max_value) == (1.0, 5.0)
        assert isinstance(rubric.dimensions[0].scale.numeric, NumericScale)
        assert rubric.dimensions[_PRODUCT_DIMENSION_IDS.index("authority")].evidence_required

    async def test_refine_preserves_an_existing_citation(self) -> None:
        """The refine repair adds evidence where it is missing and never
        overwrites a citation the artifact already carried."""
        from maistro_design.proof import _with_claim_evidence

        artifact = {
            "claims": [
                {"text": "kept", "evidence": "source:original#1"},
                {"text": "repaired", "evidence": None},
            ]
        }
        revised = _with_claim_evidence(dict(artifact))
        assert revised["claims"][0]["evidence"] == "source:original#1"
        assert revised["claims"][1]["evidence"]
        # The input artifact is untouched: the repair is a copy, not a
        # mutation of the executed output.
        assert artifact["claims"][1]["evidence"] is None


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestNodeFencesFailClosed:
    """The two fence nodes answer only the decisions the scenario names."""

    def _ctx(self, node_id: str, answers: dict[str, Any]) -> Any:
        from maistro.graph.nodes import NodeContext

        return NodeContext(
            run_id="run-degenerate",
            dag_id="dag-degenerate",
            node_id=node_id,
            metadata={"hitl_answers": answers},
        )

    async def test_evaluate_node_rejects_an_unsupported_decision(self, proof_spine: Any) -> None:
        from maistro_design.proof import _EvaluateNode

        run_store, rubrics, _goals, _project_id = proof_spine
        node = _EvaluateNode(run_store, rubrics, "rubric-unused")
        result = await node.run(
            {"payload": {}}, self._ctx("eval-1", {"eval-1": {"decision": "accept"}})
        )
        assert result.success is False
        assert result.error_code == "ValueError"
        assert "evaluate node received unsupported decision 'accept'" in (
            result.error_message or ""
        )

    async def test_refine_node_rejects_an_unsupported_decision(self, proof_spine: Any) -> None:
        from maistro_design.proof import _RefineNode

        _run_store, _rubrics, _goals, _project_id = proof_spine
        node = _RefineNode()
        result = await node.run(
            {"payload": {}}, self._ctx("refine-1", {"refine-1": {"decision": "maybe"}})
        )
        assert result.success is False
        assert "refine node received unsupported decision 'maybe'" in (result.error_message or "")

    async def test_evaluate_node_fails_closed_when_the_rubric_vanished(
        self, proof_spine: Any
    ) -> None:
        """Scoring against a rubric that is not in the store raises — it
        never scores against nothing."""
        from maistro_design.proof import _EvaluateNode

        run_store, rubrics, _goals, _project_id = proof_spine
        node = _EvaluateNode(run_store, rubrics, "rubric-absent")
        result = await node.run({"payload": {}}, self._ctx("eval-1", {}))
        assert result.success is False
        assert "rubric 'rubric-absent' vanished from the store" in (result.error_message or "")

    async def test_refine_accept_refuses_to_accept_from_caller_memory(
        self, proof_spine: Any
    ) -> None:
        """An accept answer with no durable pause behind it is refused: the
        accepted artifact must be the one the fence proposed."""
        from maistro_design.proof import _RefineNode

        _run_store, _rubrics, _goals, _project_id = proof_spine
        node = _RefineNode()
        result = await node.run(
            {"payload": {}}, self._ctx("refine-1", {"refine-1": {"decision": "accept"}})
        )
        assert result.success is False
        assert "refusing to accept from caller memory" in (result.error_message or "")


@pytest.mark.asyncio
@pytest.mark.contract("behavioral")
class TestProofGuardsFailLoudly:
    async def test_assert_run_status_names_the_phase_and_status(self) -> None:
        from types import SimpleNamespace

        from maistro_design.proof import _assert_run_status

        parked = SimpleNamespace(run=SimpleNamespace(status=RunStatus.PAUSED))
        with pytest.raises(AssertionError, match="proof expected the Run to complete"):
            _assert_run_status(parked, RunStatus.COMPLETED, "to complete")
        # The matching status passes silently.
        _assert_run_status(parked, RunStatus.PAUSED, "parked on the fence")

    async def test_refine_proposal_guard_requires_a_durable_artifact(self) -> None:
        from types import SimpleNamespace

        from maistro_design.proof import _refine_proposed_artifact

        empty_pause = SimpleNamespace(
            graph_state=SimpleNamespace(metadata={"pauses": {"refine-1": {}}})
        )
        with pytest.raises(AssertionError, match="refine proposal carried no durable artifact"):
            _refine_proposed_artifact(empty_pause, "refine-1")
        missing_pause = SimpleNamespace(graph_state=SimpleNamespace(metadata={}))
        with pytest.raises(AssertionError, match="refine proposal carried no durable artifact"):
            _refine_proposed_artifact(missing_pause, "refine-1")

    async def test_re_eval_refuses_an_unevidenced_artifact(self, proof_spine: Any) -> None:
        """The re-evaluation Attempt really scores: an unevidenced artifact
        fails the planted dimension on durable rows, and the driver refuses
        to hand back a passing Attempt that does not exist."""
        from maistro.graph import Graph, Node
        from maistro.runs.model import AttemptStatus
        from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID
        from maistro_design.proof import _re_evaluate_refined_artifact

        run_store, rubrics, goals, project_id = proof_spine
        rubric = await _proof_rubric(rubrics, goals, project_id)
        graph = Graph(
            workspace_id=WORKSPACE_ID,
            project_id=project_id,
            name="re-eval guard",
            nodes=[Node(node_id="refine.revise", node_type="agent")],
        )
        run = await run_store.create_run(graph, actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID)
        node_run = await run_store.create_node_run(run.run_id, node_id="refine.revise")
        unevidenced = {"claims": [{"text": "c", "evidence": None}]}
        with pytest.raises(AssertionError, match="re-evaluation did not pass"):
            await _re_evaluate_refined_artifact(
                run_store,
                rubrics,
                run_id=run.run_id,
                refine_node_id=node_run.node_run_id,
                rubric_id=rubric.rubric_id,
                rubric_revision=rubric.revision,
                proposed_artifact=unevidenced,
            )
        # The refusal is not free: the failing records were written first,
        # naming the re-evaluation Attempt the proof would have accepted.
        scores = await run_store.list_eval_scores(run.run_id)
        failed = [s for s in scores if not s.passed]
        assert PLANTED_DIMENSION_ID in {s.dimension_id for s in failed}
        assert all(
            s.node_run_id == node_run.node_run_id
            and s.rubric_id == rubric.rubric_id
            and s.rubric_revision == rubric.revision
            for s in failed
        )
        # And the opened Attempt is terminalized as FAILED: a created/running
        # attempt fences any new create_attempt on this NodeRun, so stranding
        # it RUNNING would make the paused node permanently un-re-evaluable.
        attempts = await run_store.list_attempts(node_run.node_run_id)
        assert [a.status for a in attempts] == [AttemptStatus.FAILED]
        assert attempts[0].error is not None and "re-evaluation did not pass" in attempts[0].error

    async def test_extract_accepted_artifact_fails_when_run_carries_none(
        self,
    ) -> None:
        """Every non-dict shape on the accepted artifact's path fails loudly
        instead of returning something falsy and calling it acceptance."""
        from types import SimpleNamespace

        from maistro_design.proof import _extract_accepted_artifact

        for bad_result in (None, {"payload": "nope"}, {"payload": {"artifact": "nope"}}):
            record = SimpleNamespace(
                node_runs=[SimpleNamespace(node_id="refine-1", result=bad_result)]
            )
            with pytest.raises(
                AssertionError, match="the accepted Run carries no accepted artifact"
            ):
                _extract_accepted_artifact(record, "refine-1")
