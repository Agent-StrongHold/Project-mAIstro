"""Measured effect on later Runs with canonical promotion traceability (#2942).

ADR-100126-a9c4, as amended, adopts the canonical promotion ledger for the
learning family: a Gauntlet-accepted repertoire commit maps onto a
``PromotionRecord`` whose evidence is the verdict's validation Run ids and
evaluator versions, and later Run outcomes attach as effect measurements
through ``PromotionLedger.attach_effect``, each citing the exact canonical
Run that produced it. The property under test — the one term of epic #22's
Goal no child owned — is that "measured effect on later Runs" is traceable
in the contract's shape (record id -> validation Run ids -> effect Run ids),
through a read surface that is org-isolated and grants no authority.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from maistro.agents.base import Agent
from maistro.governance.promotion import (
    PromotionContract,
    PromotionLedger,
    PromotionRefused,
    PromotionScope,
)
from maistro.memory.exposure import MemoryExposureMode
from maistro.memory.learnings.gauntlet import (
    GAUNTLET_TRIAL_PURPOSE,
    EvaluationRecord,
    GauntletVerdict,
    IndependentTrialsGauntlet,
    TrialResult,
)
from maistro.memory.learnings.promoter import (
    LEARNING_APPROVAL_POLICY,
    LEARNING_AUTHOR,
    LearningPromoter,
    learning_promotion_approval,
    learning_promotion_candidate,
    learning_subject,
    learning_version_payload,
    parse_learning_subject,
)
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.observability.correlation import bind_execution_context
from maistro.runs import RunStatus
from maistro.types.agent import AgentIdentity, ReasoningResult
from maistro.types.memory import Learning, LearningStage

PRODUCER_RUN = "run-producer-1"
LATER_SUCCESS_RUN = "run-later-success-1"
LATER_FAILURE_RUN = "run-later-failure-1"
VALIDATION_RUN_IDS = ("run-eval-1", "run-eval-2", "run-eval-3")


def make_learning(**kwargs: Any) -> Learning:
    """A promotable candidate: producer provenance, measured confidence, hits."""
    defaults: dict[str, Any] = {
        "category": "tooling",
        "trigger_keys": ["deploy"],
        "learning": "snapshot the workspace before deploying",
        "tool_name": "bash",
        "org_id": "org-1",
        "run_id": PRODUCER_RUN,
        "hit_count": 10,
        "confidence": 0.9,
    }
    defaults.update(kwargs)
    return Learning(**defaults)


# --- the Gauntlet harness (the shipped promotion door, judged independently) ---


def passing_trials(content_hash: str) -> EvaluationRecord:
    """A record the Gauntlet accepts: held-out canonical trial Runs, all good."""
    contexts = ("ctx-held-out-a", "ctx-held-out-b", "ctx-c")
    return EvaluationRecord(
        evaluator="trial-evaluator",
        evaluator_version="1.4.2",
        content_hash=content_hash,
        trials=tuple(
            TrialResult(
                context_id=contexts[i % len(contexts)],
                regime=("tooling", "bash")[i % 2],
                run_id=VALIDATION_RUN_IDS[i],
                success=True,
                held_out=i < 2,
            )
            for i in range(3)
        ),
    )


class TrialRunStore:
    """Minimal canonical Run store: resolves only the trials registered on it."""

    def __init__(self) -> None:
        self.runs: dict[str, Any] = {}

    async def get_run(self, run_id: str, *, principal_id: str | None = None) -> Any:
        return self.runs.get(run_id)

    def register(
        self,
        run_id: str,
        *,
        content_hash: str,
        context_id: str,
        held_out: bool = False,
        status: Any = RunStatus.COMPLETED,
    ) -> None:
        self.runs[run_id] = SimpleNamespace(
            status=status,
            provenance={
                "purpose": GAUNTLET_TRIAL_PURPOSE,
                "gauntlet_candidate_content_hash": content_hash,
                "trial_context_id": context_id,
                "held_out": held_out,
            },
        )


class StoreRegisteringEvaluator:
    """Registers every returned trial as a completed, bound canonical Run."""

    def __init__(self, record_factory: Any, store: TrialRunStore) -> None:
        self._factory = record_factory
        self._store = store
        self.name = "trial-evaluator"
        self.version = "1.4.2"

    async def evaluate(self, candidate: Any) -> EvaluationRecord:
        record = self._factory(candidate.content_hash)
        for trial in record.trials:
            self._store.register(
                trial.run_id,
                content_hash=candidate.content_hash,
                context_id=trial.context_id,
                held_out=trial.held_out,
            )
        return record


def gauntlet() -> IndependentTrialsGauntlet:
    """A gate whose evaluator's trials resolve to real, completed, bound Runs."""
    store = TrialRunStore()
    return IndependentTrialsGauntlet(
        StoreRegisteringEvaluator(passing_trials, store), run_store=store
    )


def make_promoter(
    store: InMemoryLearningStore,
    *,
    ledger: PromotionLedger | None = None,
    gauntlet_gate: IndependentTrialsGauntlet | None = None,
    threshold: int = 5,
) -> LearningPromoter:
    """Wire the promoter the way a shipped composition would.

    ``ledger=None`` means the canonical contract is not wired at all — the
    degraded composition a pre-adoption caller runs. Otherwise the returned
    promoter records into exactly the ledger instance passed in, so tests
    assert on a ledger they own rather than reaching into the promoter.
    """
    if ledger is None:
        return LearningPromoter(store, gauntlet=gauntlet_gate, threshold=threshold)
    wired = PromotionContract(
        protected_refs={scope: frozenset() for scope in PromotionScope}, ledger=ledger
    )
    return LearningPromoter(
        store, gauntlet=gauntlet_gate, promotion_contract=wired, threshold=threshold
    )


async def _promote_one(
    store: InMemoryLearningStore, promoter: LearningPromoter, **learning_kwargs: Any
) -> Learning:
    """Seed one promotable candidate, run the Gauntlet door, return the row."""
    await store.store(make_learning(**learning_kwargs))
    promoted = await promoter.check_and_promote(org_id="org-1")
    assert len(promoted) == 1
    return promoted[0]


# --- the canonical record ----------------------------------------------------


class TestRepertoireCommitMapsOntoTheCanonicalRecord:
    async def test_promotion_mints_one_record_with_the_verdicts_evidence(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        row = await _promote_one(store, promoter)

        assert row.stage is LearningStage.REPERTOIRE
        records = [r for r in ledger.records() if r.scope is PromotionScope.LEARNING]
        assert len(records) == 1
        (record,) = records
        # The subject carries the org, and the record answers by id alone.
        assert record.subject == learning_subject("org-1", row.id or 0)
        assert parse_learning_subject(record.subject) == ("org-1", row.id)
        assert record.record_id.startswith("learning:")
        # The evidence is the verdict's own provenance, verbatim: the same
        # validation Run ids the store row carries, and the evaluator version.
        assert record.evidence.evaluation_run_ids == tuple(row.validation_run_ids)
        assert record.evidence.evaluation_run_ids == VALIDATION_RUN_IDS
        assert record.evidence.evaluator_versions == {"trial-evaluator": "1.4.2"}
        # The producing path never decided its own promotion: the independent
        # evaluator, acting as Actor.SYSTEM, did.
        assert record.approval.authority == "system"
        assert record.approval.approver == "trial-evaluator"
        assert record.approval.policy_id == LEARNING_APPROVAL_POLICY
        assert record.rollback.mechanism  # the record names how to reverse
        # The versioned payload is the frozen content at the commitment stage;
        # the frozen content hash itself stays verbatim on the row.
        assert record.content_hash == learning_version_payload(
            row.validation_content_hash, "repertoire"
        )
        assert row.validation_content_hash
        assert row.validated_by == "trial-evaluator"

    async def test_the_mapping_can_never_produce_a_self_approved_record(self) -> None:
        """``author="learning"`` is fixed and the approval's authority is the
        independent evaluator acting as SYSTEM — so the self-approval fence
        holds by construction, whatever verdict the Gauntlet returns."""
        verdict = GauntletVerdict(
            ok=True,
            evaluation_run_ids=VALIDATION_RUN_IDS,
            evaluator_name="any-evaluator",
            evaluator_version="9.9",
            content_hash="frozen-hash",
        )
        candidate = learning_promotion_candidate(
            make_learning(id=7), verdict, base_version=0, base_content_hash="prior", stage="memory"
        )
        assert candidate.author == LEARNING_AUTHOR
        approval = learning_promotion_approval(verdict)
        assert approval.effective_authority != candidate.author

    async def test_a_verdict_citing_no_runs_is_refused_at_minting(self) -> None:
        """The evidence fence holds for the learning family exactly as for
        every other: an evaluation citing no Runs mints no record."""
        wired = PromotionContract(protected_refs={scope: frozenset() for scope in PromotionScope})
        verdict = GauntletVerdict(
            ok=True,
            evaluation_run_ids=(),
            evaluator_name="trial-evaluator",
            evaluator_version="1.4.2",
            content_hash="frozen-hash",
        )
        candidate = learning_promotion_candidate(
            make_learning(id=7), verdict, base_version=0, base_content_hash="prior", stage="memory"
        )
        with pytest.raises(PromotionRefused) as caught:
            wired.promote(
                candidate,
                learning_promotion_approval(verdict),
                current_version=0,
                current_content_hash="prior",
            )
        assert caught.value.rule == "evidence"
        assert wired.ledger.records() == ()


# --- effect measurement and the end-to-end trace -----------------------------


class TestLaterRunOutcomesAreTraceableByRecordId:
    async def _promoted_fixture(
        self,
    ) -> tuple[InMemoryLearningStore, LearningPromoter, PromotionLedger, int]:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        row = await _promote_one(store, promoter)
        return store, promoter, ledger, row.id or 0

    async def test_a_later_success_and_failure_attach_citing_their_runs(self) -> None:
        store, promoter, _ledger, lid = await self._promoted_fixture()
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        record_id = snapshot.record_id
        assert record_id is not None

        await store.mark_outcome([lid], success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1")
        await store.mark_outcome([lid], success=False, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_FAILURE_RUN, success=False, org_id="org-1")

        trace = promoter.promotion_trace(record_id, org_id="org-1")
        assert trace is not None
        summaries = {effect.summary: effect for effect in trace.effects}
        assert set(summaries) == {"success-after-use", "failure-after-use"}
        assert summaries["success-after-use"].run_ids == (LATER_SUCCESS_RUN,)
        assert summaries["failure-after-use"].run_ids == (LATER_FAILURE_RUN,)
        # The row's counters moved with the measurements: one win, one loss.
        (row,) = await store.list_all(org_id="org-1")
        assert (row.success_after_use, row.failure_after_use) == (1, 1)

    async def test_trace_answers_record_to_validation_to_effect_end_to_end(self) -> None:
        store, promoter, _ledger, lid = await self._promoted_fixture()
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        assert snapshot.record_id is not None

        await store.mark_outcome([lid], success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1")

        # Re-read the report AFTER the effect attached: the snapshot above
        # was taken while the learning was still unmeasured.
        (fresh,) = await promoter.effect_report(org_id="org-1")
        # The whole question, answered from the record id alone:
        # record -> validation Run ids -> effect Run ids -> the learning row.
        trace = promoter.promotion_trace(fresh.record_id or "", org_id="org-1")
        assert trace is not None
        assert trace.record.evidence.evaluation_run_ids == fresh.validation_run_ids
        assert fresh.effect_run_ids == (LATER_SUCCESS_RUN,)
        assert (
            tuple(run_id for effect in trace.effects for run_id in effect.run_ids)
            == fresh.effect_run_ids
        )
        parsed_org, parsed_id = parse_learning_subject(trace.record.subject)
        assert (parsed_org, parsed_id) == ("org-1", lid)
        (row,) = await store.list_all(org_id="org-1")
        assert row.id == parsed_id

    async def test_the_same_run_reporting_twice_records_one_measurement(self) -> None:
        store, promoter, _ledger, lid = await self._promoted_fixture()
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        await store.mark_outcome([lid], success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1")

        trace = promoter.promotion_trace(snapshot.record_id or "", org_id="org-1")
        assert trace is not None
        assert len(trace.effects) == 1

    async def test_a_turn_outside_any_run_records_no_effect(self) -> None:
        """An effect measurement that cannot name its Run is precisely what
        the contract refuses: a blank run id records nothing, fabricated
        identifiers do not appear."""
        store, promoter, _ledger, lid = await self._promoted_fixture()
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        await store.mark_outcome([lid], success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id="", success=True, org_id="org-1")

        trace = promoter.promotion_trace(snapshot.record_id or "", org_id="org-1")
        assert trace is not None
        assert trace.effects == ()

    async def test_outcomes_of_unpromoted_learnings_attach_nothing(self) -> None:
        """A recall-injected row without a standing record still moves its
        counters, but nothing is fabricated for it in the ledger."""
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        await _promote_one(store, promoter)
        local_id = await store.store(make_learning(learning="a local, unpromoted twin"))

        await store.mark_outcome([local_id], success=True, org_id="org-1")
        await promoter.record_effect(
            [local_id], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1"
        )
        # Only the repertoire commit has a record; the local row has none.
        assert [r for r in ledger.records() if r.scope is PromotionScope.LEARNING]
        subjects = {r.subject for r in ledger.records()}
        assert learning_subject("org-1", local_id) not in subjects


# --- the read surface --------------------------------------------------------


class TestTheReadSurfaceIsOrgIsolatedAndGrantsNoAuthority:
    async def test_records_of_another_org_are_indistinguishable_from_absent(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        await store.store(make_learning(org_id="org-1"))
        await store.store(make_learning(org_id="org-2"))
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        promoted = await promoter.check_and_promote(org_id="org-2")
        assert len(promoted) == 1
        (snapshot,) = await promoter.effect_report(org_id="org-2")
        record_id = snapshot.record_id
        assert record_id is not None

        # Org-2 sees its own trace; org-1's caller cannot — and cannot tell
        # "another org's record" from "no such record".
        assert promoter.promotion_trace(record_id, org_id="org-2") is not None
        assert promoter.promotion_trace(record_id, org_id="org-1") is None
        assert promoter.promotion_trace("learning:no-such-record:v1", org_id="org-2") is None

        # The report is scoped the same way: org-1's caller sees only org-1.
        assert await promoter.effect_report(org_id="org-1") == []
        assert {s.org_id for s in await promoter.effect_report(org_id="org-2")} == {"org-2"}

    async def test_unmeasured_stays_distinguishable_from_measured_neutral(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        unmeasured = await store.store(make_learning())
        neutral = await store.store(
            make_learning(learning="a measured-neutral twin", trigger_keys=["rollback"])
        )
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        await promoter.check_and_promote(org_id="org-1")

        # Two outcomes that cancel: measured, and neutral — never "unmeasured".
        await store.mark_outcome([neutral], success=True, org_id="org-1")
        await store.mark_outcome([neutral], success=False, org_id="org-1")

        report = {s.learning_id: s for s in await promoter.effect_report(org_id="org-1")}
        assert set(report) == {unmeasured, neutral}
        assert report[unmeasured].effectiveness is None  # zero uses: no measurement
        assert report[neutral].effectiveness == 0.0  # one win, one loss: measured neutral

    async def test_reads_grant_no_authority(self) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        row = await _promote_one(store, promoter)
        lid = row.id or 0
        rows_before = await store.list_all(org_id="org-1")
        records_before = len(ledger.records())
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        assert snapshot.stage == LearningStage.REPERTOIRE.value

        for _ in range(3):
            await promoter.effect_report(org_id="org-1")
            await promoter.record_effect([lid], run_id="", success=True, org_id="org-1")

        rows_after = await store.list_all(org_id="org-1")
        # A read moved nothing: not the stage, not the status, not a counter,
        # not the ledger.
        assert [
            (r.id, r.stage, r.status, r.success_after_use, r.failure_after_use, r.hit_count)
            for r in rows_after
        ] == [
            (r.id, r.stage, r.status, r.success_after_use, r.failure_after_use, r.hit_count)
            for r in rows_before
        ]
        assert len(ledger.records()) == records_before


# --- degradation without a ledger -------------------------------------------


class TestDegradationWithoutALedger:
    async def test_promotion_without_a_contract_keeps_row_provenance_and_reads_degrade(
        self,
    ) -> None:
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        promoter = make_promoter(store, ledger=None, gauntlet_gate=gauntlet())
        row = await _promote_one(store, promoter)
        lid = row.id or 0
        assert row.stage is LearningStage.REPERTOIRE
        assert tuple(row.validation_run_ids) == VALIDATION_RUN_IDS

        # record_effect is a no-op without a ledger; the report still reads
        # the counters and the row's own validation provenance.
        await store.mark_outcome([lid], success=True, org_id="org-1")
        await promoter.record_effect([lid], run_id=LATER_SUCCESS_RUN, success=True, org_id="org-1")
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        assert snapshot.record_id is None
        assert snapshot.validation_run_ids == VALIDATION_RUN_IDS
        assert snapshot.effectiveness == 1.0
        assert snapshot.effect_run_ids == ()
        assert promoter.promotion_trace("learning:anything:v1", org_id="org-1") is None


# --- the turn path -----------------------------------------------------------


class _TurnAuth:
    user_id = "u1"
    org_id = "org-1"
    team_id = "team-1"


class TestTheTurnPathNamesTheCanonicalRun:
    def _agent(self, store: InMemoryLearningStore, promoter: LearningPromoter, lid: int) -> Agent:
        class _Builder:
            def __init__(self) -> None:
                self.learning_ids = [lid]

            async def build(
                self, messages: list[dict[str, Any]], _identity: Any, **_kwargs: Any
            ) -> tuple[list[dict[str, Any]], list[int]]:
                return messages, list(self.learning_ids)

        class _Warden:
            async def scan(self, _text: str, _surface: str, **_kwargs: Any) -> Any:
                return SimpleNamespace(clean=True, flags=())

        class _PromptManager:
            async def get(self, _name: str) -> str:
                return ""

        class _Strategy:
            async def reason(
                self, _messages: list[dict[str, Any]], _model: str, _llm: Any, **_kwargs: Any
            ) -> ReasoningResult:
                return ReasoningResult(response="ok", done=True)

        return Agent(
            identity=AgentIdentity(name="tester", model="test-model"),
            strategy=_Strategy(),
            llm=object(),
            context_builder=_Builder(),
            prompt_manager=_PromptManager(),
            warden=_Warden(),
            learning_store=store,
            learning_promoter=promoter,
        )

    async def test_a_later_run_outcome_yields_the_effect_measurement(self) -> None:
        """Turn 1 promotes through the Gauntlet door; turn 2 is a later Run
        whose outcome moves the counters AND the canonical record's effects,
        citing the exact canonical Run id the turn ran under."""
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        lid = await store.store(make_learning())
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        agent = self._agent(store, promoter, lid or 0)

        # Turn 1: the candidate is injected, its outcome is recorded, and the
        # Gauntlet door promotes it (no effect yet — the record is minted
        # after this turn's outcome is recorded).
        with bind_execution_context(run_id="run-turn-1"):
            await agent.handle(messages=[{"role": "user", "content": "deploy"}], auth=_TurnAuth())
        (row,) = await store.list_all(org_id="org-1")
        assert row.stage is LearningStage.REPERTOIRE
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        record_id = snapshot.record_id
        assert record_id is not None
        trace = promoter.promotion_trace(record_id, org_id="org-1")
        assert trace is not None
        assert trace.record.evidence.evaluation_run_ids == VALIDATION_RUN_IDS
        assert trace.effects == ()  # turn 1's outcome predates the record

        # Turn 2: a later Run, run under its own canonical id. Its outcome is
        # measured against the standing promotion and cites that exact Run.
        with bind_execution_context(run_id="run-turn-2"):
            await agent.handle(
                messages=[{"role": "user", "content": "deploy again"}], auth=_TurnAuth()
            )
        trace = promoter.promotion_trace(record_id, org_id="org-1")
        assert trace is not None
        assert [effect.run_ids for effect in trace.effects] == [("run-turn-2",)]
        (row,) = await store.list_all(org_id="org-1")
        assert (row.success_after_use, row.failure_after_use) == (2, 0)

    async def test_a_turn_without_a_run_records_no_effect(self) -> None:
        """A handle() call outside any canonical Run moves the counters but
        cites nothing: no effect measurement can name a Run that did not exist."""
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        lid = await store.store(make_learning())
        promoter = make_promoter(store, ledger=ledger, gauntlet_gate=gauntlet())
        agent = self._agent(store, promoter, lid or 0)
        await agent.handle(messages=[{"role": "user", "content": "deploy"}], auth=_TurnAuth())
        (snapshot,) = await promoter.effect_report(org_id="org-1")
        await agent.handle(messages=[{"role": "user", "content": "again"}], auth=_TurnAuth())

        trace = promoter.promotion_trace(snapshot.record_id or "", org_id="org-1")
        assert trace is not None
        assert trace.effects == ()
        (row,) = await store.list_all(org_id="org-1")
        assert row.success_after_use == 2  # the outcomes still measured


# --- containment -------------------------------------------------------------


class TestLedgerRefusalIsContained:
    async def test_a_refused_record_never_breaks_the_promotion(self) -> None:
        """If the canonical ledger refuses the mapping, the store's promotion
        stands with its own provenance and no record is minted — the fallback
        audit trail is the row, never a fabricated record.

        The trip-wire is a verdict that cites trial Runs but cannot name the
        evaluator that produced them: the evidence fence refuses an evidence
        with no evaluator version, and the containment clause (the same
        posture the Gauntlet's own containment keeps at the candidate level)
        must turn that refusal into a logged no-op, not a broken promotion.
        """
        store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        ledger = PromotionLedger()
        lid = await store.store(make_learning())
        wired = PromotionContract(
            protected_refs={scope: frozenset() for scope in PromotionScope}, ledger=ledger
        )
        promoter = LearningPromoter(
            store, gauntlet=gauntlet(), promotion_contract=wired, threshold=5
        )

        anonymous = GauntletVerdict(
            ok=True,
            evaluation_run_ids=VALIDATION_RUN_IDS,
            evaluator_name="",  # an evaluation that cannot name its judge
            evaluator_version="1.4.2",
            content_hash="frozen-hash",
        )
        candidate_row = await store.get(lid, org_id="org-1")
        assert candidate_row is not None
        # Snapshot the candidate BEFORE promotion: the store's `get` returns
        # the live row, whose stage the promotion flips underneath it.
        import dataclasses as _dc

        candidate_snapshot = _dc.replace(candidate_row)
        promoted = await store.promote_learning(
            lid,
            org_id="org-1",
            validated_by="trial-evaluator",
            evaluator_version="1.4.2",
            validation_run_ids=anonymous.evaluation_run_ids,
            validation_content_hash=anonymous.content_hash,
        )
        assert promoted is not None
        promoter._record_promotion(promoted, anonymous, prior_stage=candidate_snapshot.stage.value)

        # The fence refused (evidence cannot name its evaluator), the ledger
        # holds nothing, and the row keeps its own provenance anyway.
        assert ledger.records() == ()
        assert promoted.validation_run_ids == list(VALIDATION_RUN_IDS)
        assert promoted.stage is LearningStage.REPERTOIRE
        assert promoted.validated_by == "trial-evaluator"
