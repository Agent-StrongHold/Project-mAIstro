"""Container-level wiring of the Gauntlet-gated promotion door (M4-B slice 4).

The properties under test, per shipped backend composition (in-memory,
SQLite, PostgreSQL):

- the container constructs a Gauntlet-configured ``LearningPromoter`` only
  when a learning evaluator is supplied — no evaluator, no door — so no
  shipped configuration promotes a learning that lacks validation
  provenance;
- through that door, a Gauntlet-accepted candidate reaches
  ``stage=REPERTOIRE`` / ``status='promoted'`` carrying the full verdict
  provenance, and a rejected candidate stays ``active``, local, evidence
  intact;
- the threshold and Gauntlet knobs come from ``config.learnings``, not from
  inherited defaults.

The evaluator here is a test-local one (the production evaluator is slice 3's
scope): it runs the candidate's trials as canonical Runs through
``RunExecutionService`` on the *container's* run store, so the provenance the
Gauntlet reads back is the container's own spine, not a private one.
"""

from __future__ import annotations

import os
from typing import Any
from uuid import uuid4

import pytest

from maistro.container import create_container
from maistro.graph import Graph, Node
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.gauntlet import (
    GAUNTLET_TRIAL_PURPOSE,
    ChainedGauntlet,
    EvaluationRecord,
    IndependentTrialsGauntlet,
    OutcomeEvidenceGauntlet,
    TrialResult,
)
from maistro.memory.learnings.promoter import LearningPromoter
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.types import Learning, LearningStage
from maistro.runs import RunExecutionService
from maistro.runtime import PythonExecutionRuntime
from maistro.types.config import AgentConfig, LearningsConfig
from maistro.types.memory import ANTI_PATTERN_CONFIDENCE_FLOOR, EpistemicType

PRODUCER_RUN = "run-producer-m4b-slice4"


def make_learning(**kwargs: Any) -> Learning:
    """A promotable candidate: above threshold, producer-attributed, measured.

    The outcome counters clear the OutcomeEvidenceGauntlet's defaults (3 uses,
    all successful, confidence 1.0) so the only thing standing between the
    accepted candidate and the repertoire is the trial evaluation — this
    suite pins the wiring, not the evidence verdict (test_evidence_promotion
    owns that).
    """
    defaults: dict[str, Any] = {
        "category": "tooling",
        "trigger_keys": ["deploy"],
        "learning": f"snapshot the workspace before deploying {uuid4().hex}",
        "tool_name": "bash",
        "run_id": PRODUCER_RUN,
        "hit_count": 10,
        "success_after_use": 3,
        "failure_after_use": 0,
        "confidence": 1.0,
    }
    defaults.update(kwargs)
    return Learning(**defaults)


def _trial_work() -> Any:
    async def executor(_work: Any, _context: Any) -> str:
        return "trial ok"

    return executor


class ContainerTrialEvaluator:
    """Runs each candidate's trials as canonical Runs on the container spine.

    Bound to a container after `create_container` returns (the run store and
    project tree are the container's own), then used through the
    `LearningEvaluator` protocol the promotion door is wired with.
    """

    name = "container-trials"
    version = "0.4.1"

    def __init__(self) -> None:
        self._service: RunExecutionService | None = None
        self._graph: Graph | None = None

    def bind(self, run_store: Any, graph: Graph) -> None:
        self._service = RunExecutionService(store=run_store, runtime=PythonExecutionRuntime())
        self._graph = graph

    async def evaluate(self, candidate: Any) -> EvaluationRecord:
        assert self._service is not None and self._graph is not None
        if "rejected-by-evaluation" in candidate.learning:
            # No trials: the record proves nothing, the Gauntlet fails closed.
            return EvaluationRecord(
                evaluator=self.name,
                evaluator_version=self.version,
                content_hash=candidate.content_hash,
                trials=(),
            )
        trials: list[Any] = []
        for context_id in ("ctx-a", "ctx-b", "ctx-held-out"):
            run = await self._service.create_run(
                self._graph,
                actor_principal_id="principal-gauntlet",
                provenance={
                    "purpose": GAUNTLET_TRIAL_PURPOSE,
                    "gauntlet_candidate_content_hash": candidate.content_hash,
                    "trial_context_id": context_id,
                    "trial_regime": "tooling",
                    "held_out": context_id == "ctx-held-out",
                },
            )
            await self._service.execute_node(
                run.run_id,
                "node-1",
                {"learning": candidate.learning, "context_id": context_id},
                None,
                executor=_trial_work(),
            )
            trials.append(
                TrialResult(
                    context_id=context_id,
                    regime="tooling",
                    run_id=run.run_id,
                    success=True,
                    held_out=context_id == "ctx-held-out",
                )
            )
        return EvaluationRecord(
            evaluator=self.name,
            evaluator_version=self.version,
            content_hash=candidate.content_hash,
            trials=tuple(trials),
        )


def postgres_dsn() -> str:
    return os.getenv("MAISTRO_TEST_PG_DSN", "").strip()


def _config(backend: str, dsn: str, *, learnings: LearningsConfig | None = None) -> AgentConfig:
    url = {"sqlite": "sqlite://", "postgres": dsn}.get(backend, "")
    kwargs: dict[str, Any] = {
        "router_api_key": "test-key",
        "database_url": url,
    }
    if learnings is not None:
        kwargs["learnings"] = learnings
    return AgentConfig(**kwargs)


async def _container_with_promotion_door(
    backend: str, dsn: str, *, learnings: LearningsConfig | None = None
) -> Any:
    """A container whose promotion door is armed with the container-trials evaluator."""
    evaluator = ContainerTrialEvaluator()
    container = await create_container(
        _config(backend, dsn, learnings=learnings),
        learning_evaluator=evaluator,  # type: ignore[arg-type]
    )
    # Provision the Workspace the trial Graph runs in, the way the product
    # does: through the Workspace store, then the scope store's Root Project.
    workspace_id = f"ws-m4b-gauntlet-{backend}"
    if await container.workspace_store.get(workspace_id) is None:
        await container.workspace_store.create(
            creator_user_id="test", name=workspace_id, workspace_id=workspace_id
        )
    root = await container.project_scope_store.create_root(workspace_id)
    project = await container.project_scope_store.create(
        workspace_id=workspace_id,
        parent_project_id=root.project_id,
        name=f"Gauntlet trials {uuid4().hex}",
    )
    evaluator.bind(
        container.run_store,
        Graph(
            workspace_id=workspace_id,
            project_id=project.project_id,
            name="Gauntlet trial",
            nodes=[Node(node_id="node-1", node_type="agent")],
        ),
    )
    return container, evaluator


# --- No evaluator, no door --------------------------------------------------


async def test_without_evaluator_no_promoter_is_constructed() -> None:
    """A promoter without a Gauntlet is never constructed in shipped composition.

    Without a learning evaluator there is no door at all: the legacy
    threshold-only promotion path is exactly the second, ungated promotion
    path this wiring closes, so ``learning_promoter`` stays ``None`` and the
    turn-path promotion calls remain inert.
    """
    for config in (
        AgentConfig(router_api_key="test-key"),
        AgentConfig(router_api_key="test-key", database_url="sqlite://"),
    ):
        container = await create_container(config)
        try:
            assert container.learning_promoter is None
            # And nothing else promotes: a candidate that would clear every
            # legacy threshold stays exactly where extraction left it.
            store = container.learning_store
            learning = make_learning()
            await store.store(learning)
            rows = await store.list_all()
            assert all(row.status == "active" for row in rows)
            assert all(row.stage is LearningStage.MEMORY for row in rows)
        finally:
            await container.aclose()


async def test_promoter_is_gauntlet_configured_with_explicit_knobs() -> None:
    """The wired promoter carries the Gauntlet chain and the config's knobs."""
    config = AgentConfig(
        router_api_key="test-key",
        learnings=LearningsConfig(
            promotion_threshold=2,
            promotion_min_confidence=0.6,
            gauntlet_min_trials=3,
            gauntlet_min_contexts=3,
            gauntlet_min_regimes=1,
            gauntlet_min_held_out=1,
            gauntlet_min_success_rate=0.9,
        ),
    )
    container = await create_container(config, learning_evaluator=ContainerTrialEvaluator())  # type: ignore[arg-type]
    try:
        promoter = container.learning_promoter
        assert isinstance(promoter, LearningPromoter)
        # The knobs are the config's, not the library defaults.
        assert promoter._threshold == 2
        assert promoter._min_confidence == 0.6
        gauntlet = promoter._gauntlet
        assert isinstance(gauntlet, ChainedGauntlet)
        assert len(gauntlet._members) == 2
        trials_gauntlet = gauntlet._members[0]
        assert isinstance(trials_gauntlet, IndependentTrialsGauntlet)
        # The trial Runs are judged against the container's canonical run
        # store — no private run store beside the spine.
        assert trials_gauntlet._run_store is container.run_store
        assert trials_gauntlet._min_trials == 3
        assert trials_gauntlet._min_contexts == 3
        assert trials_gauntlet._min_success_rate == 0.9
        outcome_gauntlet = gauntlet._members[1]
        assert isinstance(outcome_gauntlet, OutcomeEvidenceGauntlet)
        assert outcome_gauntlet._min_confidence == 0.6
    finally:
        await container.aclose()


async def test_wired_promoter_enforces_configured_min_confidence() -> None:
    """Configured ``promotion_min_confidence`` is enforced by the wired Gauntlet.

    A candidate whose measured confidence clears OutcomeEvidenceGauntlet's
    library default (0.4) but falls below the deployment's configured
    ``promotion_min_confidence`` must stay active and local even when its
    independent trials succeed.
    """
    container, _evaluator = await _container_with_promotion_door(
        "memory",
        "",
        learnings=LearningsConfig(promotion_min_confidence=0.9),
    )
    try:
        store = container.learning_store
        below_floor = make_learning(
            trigger_keys=["below-floor"],
            success_after_use=3,
            failure_after_use=1,
            confidence=0.75,
        )
        above_floor = make_learning(
            trigger_keys=["above-floor"],
            success_after_use=4,
            failure_after_use=0,
            confidence=1.0,
        )
        below_id = await store.store(below_floor)
        above_id = await store.store(above_floor)

        promoter = container.learning_promoter
        assert promoter is not None
        promoted = await promoter.check_and_promote()

        assert [row.id for row in promoted] == [above_id]
        all_rows = await store.list_all()
        rejected_row = next(r for r in all_rows if r.id == below_id)
        assert rejected_row.status == "active"
        assert rejected_row.stage is LearningStage.MEMORY
    finally:
        await container.aclose()


# --- Promoter fault containment (inline turn-path safety) -------------------


async def test_promoter_contains_store_failure_on_validated_promotion() -> None:
    """A store fault during validated promotion is contained to that candidate.

    When ``promote_learning`` raises on one Gauntlet-accepted candidate, the
    pass does not abort: the failing candidate remains active for retry and
    subsequent accepted candidates still promote cleanly.
    """

    class _FlakyPromoteStore(InMemoryLearningStore):
        def __init__(self, failing_id: int) -> None:
            super().__init__(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            self._failing_id = failing_id
            self.failed_attempts: list[int] = []

        async def promote_learning(self, learning_id: int, *args: Any, **kwargs: Any) -> Any:
            if learning_id == self._failing_id:
                self.failed_attempts.append(learning_id)
                raise RuntimeError("transient store write failure")
            return await super().promote_learning(learning_id, *args, **kwargs)

    store = _FlakyPromoteStore(failing_id=-1)
    first_id = await store.store(make_learning(trigger_keys=["flaky-first"]))
    second_id = await store.store(make_learning(trigger_keys=["healthy-second"]))
    store._failing_id = first_id

    promoter = LearningPromoter(store, gauntlet=OutcomeEvidenceGauntlet())
    promoted = await promoter.check_and_promote()

    assert store.failed_attempts == [first_id]
    assert [row.id for row in promoted] == [second_id]
    all_rows = await store.list_all()
    first_row = next(r for r in all_rows if r.id == first_id)
    assert first_row.status == "active"
    assert first_row.stage is LearningStage.MEMORY


async def test_capture_anti_patterns_persists_through_sink_and_contains_write_faults() -> None:
    """Anti-pattern write-back persists via AntiPatternSink and contains faults.

    A store implementing ``AntiPatternSink`` receives ``mark_anti_pattern``
    calls during ``capture_anti_patterns``. If one row's write-back raises,
    the failure is contained to that row: the pass finishes, both rows carry
    their in-memory reclassification, and the remaining row persists cleanly.
    """

    class _FlakyAntiPatternSinkStore(InMemoryLearningStore):
        def __init__(self) -> None:
            super().__init__(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
            self.failing_id: int = -1
            self.attempted: list[int] = []
            self.persisted: list[tuple[int, float, str]] = []

        async def mark_anti_pattern(
            self,
            learning_id: int,
            confidence_floor: float,
            *,
            org_id: str = "",
        ) -> bool:
            self.attempted.append(learning_id)
            if learning_id == self.failing_id:
                raise RuntimeError("transient anti-pattern write-back fault")
            self.persisted.append((learning_id, confidence_floor, org_id))
            return True

    store = _FlakyAntiPatternSinkStore()
    first_id = await store.store(
        make_learning(
            trigger_keys=["bad-first"],
            success_after_use=0,
            failure_after_use=4,
            confidence=0.1,
        )
    )
    second_id = await store.store(
        make_learning(
            trigger_keys=["bad-second"],
            success_after_use=0,
            failure_after_use=4,
            confidence=0.2,
        )
    )
    store.failing_id = first_id

    promoter = LearningPromoter(store)
    captured = await promoter.capture_anti_patterns(min_uses=3)

    assert [row.id for row in captured] == [first_id, second_id]
    assert all(row.epistemic_type is EpistemicType.ANTI_PATTERN for row in captured)
    assert all(
        row.confidence is not None and row.confidence >= ANTI_PATTERN_CONFIDENCE_FLOOR
        for row in captured
    )
    assert store.attempted == [first_id, second_id]
    assert store.persisted == [(second_id, ANTI_PATTERN_CONFIDENCE_FLOOR, "")]


# --- The door promotes through the Gauntlet, per backend --------------------


backend_params = [
    pytest.param("memory", "", id="in-memory"),
    pytest.param("sqlite", "", id="sqlite"),
    pytest.param(
        "postgres",
        "",
        id="postgres",
        marks=pytest.mark.skipif(
            not os.getenv("MAISTRO_TEST_PG_DSN", "").strip(),
            reason="set MAISTRO_TEST_PG_DSN to a migrated PostgreSQL database to run these",
        ),
    ),
]


@pytest.fixture(autouse=True)
async def _fresh_pg_pool():
    """Close the process-wide asyncpg pool around every test.

    The PostgreSQL parametrization builds its container against the shared
    migrated database, whose pool `maistro.persistence.get_pool` holds as a
    process singleton bound to this test's event loop. Copy of the fixture in
    `tests/test_container_postgres.py`, scoped to this module.
    """
    from maistro.capabilities.effect_context import default_effect_context
    from maistro.persistence import close_pool

    await close_pool()
    default_effect_context.cache_clear()
    yield
    default_effect_context.cache_clear()
    await close_pool()


@pytest.mark.parametrize(("backend", "_dsn"), backend_params)
async def test_gauntlet_door_promotes_accepted_and_contains_rejected(
    backend: str, _dsn: str
) -> None:
    container, _evaluator = await _container_with_promotion_door(backend, _dsn)
    try:
        store = container.learning_store
        # Disjoint trigger keys: the stores dedup same-tool rows that overlap
        # half their trigger keys, and two distinct candidates must not fold
        # into one row before the Gauntlet ever sees them.
        accepted = make_learning(trigger_keys=["snapshot-workspace"])
        rejected = make_learning(
            learning=f"rejected-by-evaluation {uuid4().hex}", trigger_keys=["reject-pattern"]
        )
        accepted_id = await store.store(accepted)
        rejected_id = await store.store(rejected)

        promoter = container.learning_promoter
        assert promoter is not None
        promoted = await promoter.check_and_promote()

        assert [row.id for row in promoted] == [accepted_id]
        row = promoted[0]
        assert row.status == "promoted"
        assert row.stage is LearningStage.REPERTOIRE
        # Full verdict provenance on the promoted row. The chain is the judge,
        # so `validated_by` names the chain and the version is the member
        # evaluator's build identity carried through the chain verdict.
        assert row.validated_by == "gauntlet-chain"
        assert row.validated_evaluator_version == "0.4.1"
        assert len(row.validation_run_ids) == 3
        assert row.validation_content_hash
        # Every evaluation Run id resolves to a COMPLETED canonical Run on the
        # container's own run store, bound to this candidate's frozen content.
        for run_id in row.validation_run_ids:
            canonical = await container.run_store.get_run(run_id)
            assert canonical is not None
            assert canonical.status.value == "completed"
            provenance = canonical.provenance
            assert provenance["purpose"] == GAUNTLET_TRIAL_PURPOSE
            assert provenance["gauntlet_candidate_content_hash"] == row.validation_content_hash

        # The rejected candidate is untouched: active, local, evidence intact.
        all_rows = await store.list_all()
        rejected_row = next(r for r in all_rows if r.id == rejected_id)
        assert rejected_row.status == "active"
        assert rejected_row.stage is LearningStage.MEMORY
        assert rejected_row.validated_by == ""
        assert rejected_row.validation_run_ids == []
        assert rejected_row.run_id == PRODUCER_RUN
        assert rejected_row.success_after_use == 3
        assert rejected_row.failure_after_use == 0

        # The promoted row is what `get_promoted` serves — the repertoire read.
        repertoire = await store.get_promoted()
        assert [r.id for r in repertoire] == [accepted_id]
    finally:
        await container.aclose()


# --- One door: the promoter is the only production promotion caller ----------


_PROMOTION_CALL = (".promote_learning(", ".check_auto_promotions(")


def _promotion_call_sites() -> dict[str, list[str]]:
    """Call sites of the two promotion mutations across every shipped src tree."""
    from pathlib import Path

    # .../tests/memory/learnings/<this file> -> the worktree root five up.
    root = Path(__file__).resolve().parents[5]
    sites: dict[str, list[str]] = {}
    for py in sorted(root.glob("packages/*/src/**/*.py")):
        text = py.read_text(encoding="utf-8")
        # A call site is an invocation, not a definition: strip the `def` lines.
        hits = [
            pattern
            for pattern in _PROMOTION_CALL
            if any(pattern in line and "def " not in line for line in text.splitlines())
        ]
        if hits:
            sites[py.relative_to(root).as_posix()] = hits
    return sites


def test_promoter_is_the_only_production_promotion_caller() -> None:
    """Structural pin: no shipped module reaches the promotion mutations.

    The store twins define `promote_learning`/`check_auto_promotions` and the
    embeddings/durable wrappers delegate to their inner store — the only
    *caller* in shipped composition is the promoter, which the container
    wires only behind a Gauntlet. A new module calling either mutation is a
    second promotion door and fails here.
    """
    sites = _promotion_call_sites()
    allowed = {
        "packages/maistro-core/src/maistro/memory/learnings/promoter.py",
        "packages/maistro-core/src/maistro/memory/learnings/embeddings.py",
        "packages/maistro-core/src/maistro/memory/learnings/durable_hybrid.py",
    }
    unexpected = set(sites) - allowed
    assert not unexpected, f"new promotion call sites outside the promoter door: {unexpected}"
    # And the door itself is present — the promoter really calls the mutation.
    assert "packages/maistro-core/src/maistro/memory/learnings/promoter.py" in sites
