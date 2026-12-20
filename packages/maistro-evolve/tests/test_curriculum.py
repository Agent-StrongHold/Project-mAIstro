"""SPEC-282: self-generated curriculum behind protected validity gates.

M4-D (#24): proposer/solver-generated challenges are admitted only when every
host-owned gate — well-formedness, reference solvability, independent-solver
solvability, baseline discrimination — affirms with executed evidence, and the
resulting practice signal can never enter external-evaluation scoring
(fitness hard gate / weighted score / harness registration).
"""

from __future__ import annotations

import hashlib
import inspect
import json
from dataclasses import FrozenInstanceError

import pytest

from maistro_evolve.curriculum import (
    CURRICULUM_GENERATOR_VERSION,
    CURRICULUM_PROVENANCE,
    CURRICULUM_VALIDATOR_VERSION,
    GATE_BASELINE_FAILS,
    GATE_REFERENCE_SOLVES,
    GATE_SOLVER_SOLVES,
    GATE_WELL_FORMED,
    GATES,
    RESERVED_BENCHMARK_PREFIX,
    AdmissionDecision,
    ChallengeDraft,
    Curriculum,
    CurriculumItem,
    GateOutcome,
    _run_check,
    content_digest,
    generate_curriculum,
    validate_challenge,
)

# SPEC-282's behavioral contract (ADR-032): every test here exercises the
# fail-closed admission behavior the spec declares as its contract kind.
pytestmark = [pytest.mark.contract("behavioral")]


def _draft(
    *,
    expected: str = "4",
    verify=None,
    reference_solution: str | None = "4",
    statement: str = "What is 2+2?",
    acceptance: str = "the answer is 4",
) -> ChallengeDraft:
    if verify is None:
        verify = lambda a: a.strip() == expected  # noqa: E731 — test-local checker
    return ChallengeDraft(
        statement=statement,
        acceptance=acceptance,
        verify=verify,
        reference_solution=reference_solution,
    )


async def _solver(draft: ChallengeDraft) -> str:
    return "4"


_DRAFT_KEYS = ("expected", "verify", "reference_solution", "statement", "acceptance")


def _run(**kwargs):
    """validate_challenge with the fully-satisfying default inputs."""
    draft_kwargs = {k: kwargs.pop(k) for k in _DRAFT_KEYS if k in kwargs}
    kwargs.setdefault("solver", _solver)
    kwargs.setdefault("baseline_answer", "")
    return validate_challenge(_draft(**draft_kwargs), **kwargs)


class TestProtectedGates:
    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_all_gates_affirm_admits(self):
        """AC-1: a challenge satisfying every gate is admitted."""
        decision = await _run()
        assert decision.admitted
        assert [o.gate for o in decision.outcomes] == list(GATES)
        assert all(o.executed and o.passed for o in decision.outcomes)

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_missing_solver_never_admits(self):
        """AC-1: no independent solver is a refusal, not a bypass."""
        decision = await _run(solver=None)
        assert not decision.admitted
        outcome = decision.outcome(GATE_SOLVER_SOLVES)
        assert outcome is not None and not outcome.executed and not outcome.passed

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_missing_baseline_never_admits(self):
        """AC-1: no baseline answer leaves degeneracy unverifiable — refused."""
        decision = await _run(baseline_answer=None)
        assert not decision.admitted
        outcome = decision.outcome(GATE_BASELINE_FAILS)
        assert outcome is not None and not outcome.executed

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_missing_reference_solution_never_admits(self):
        """AC-1: without a reference solution, solvability is unverifiable."""
        decision = await validate_challenge(
            _draft(reference_solution=None), solver=_solver, baseline_answer=""
        )
        assert not decision.admitted
        outcome = decision.outcome(GATE_REFERENCE_SOLVES)
        assert outcome is not None and not outcome.executed

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-2")
    async def test_unsatisfiable_challenge_rejected_by_its_own_reference(self):
        """AC-2: a draft whose reference solution fails its own verifier is refused."""
        decision = await validate_challenge(
            _draft(reference_solution="five"), solver=_solver, baseline_answer=""
        )
        assert not decision.admitted
        outcome = decision.outcome(GATE_REFERENCE_SOLVES)
        assert outcome is not None and outcome.executed and not outcome.passed

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-3")
    async def test_independent_solver_must_solve_it(self):
        """AC-3: a solver whose answer fails the verifier blocks admission."""

        async def wrong_solver(draft: ChallengeDraft) -> str:
            return "5"

        decision = await _run(solver=wrong_solver)
        assert not decision.admitted
        outcome = decision.outcome(GATE_SOLVER_SOLVES)
        assert outcome is not None and outcome.executed and not outcome.passed

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-3")
    async def test_sync_solver_is_supported(self):
        """AC-3: the solver seam accepts a plain (non-async) callable too."""
        decision = await _run(solver=lambda d: "4")
        assert decision.admitted

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-4")
    async def test_vacuous_verifier_rejected_by_baseline_discrimination(self):
        """AC-4: a verifier that passes anything fails the baseline gate alone."""
        decision = await _run(verify=lambda a: True)
        # Every other gate affirms — the discrimination gate is what rejects.
        for gate in (GATE_WELL_FORMED, GATE_REFERENCE_SOLVES, GATE_SOLVER_SOLVES):
            outcome = decision.outcome(gate)
            assert outcome is not None and outcome.executed and outcome.passed
        assert not decision.admitted
        baseline = decision.outcome(GATE_BASELINE_FAILS)
        assert baseline is not None and baseline.executed and not baseline.passed
        assert "degenerate" in baseline.detail

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_solver_crash_is_a_refusal_not_an_error(self):
        """AC-5: an exception in the solver seam fails closed with the reason."""

        async def exploding_solver(draft: ChallengeDraft) -> str:
            raise RuntimeError("solver down")

        decision = await _run(solver=exploding_solver)
        assert not decision.admitted
        outcome = decision.outcome(GATE_SOLVER_SOLVES)
        assert outcome is not None
        assert not outcome.executed and not outcome.passed
        assert "solver down" in outcome.detail

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_verifier_crash_cannot_admit(self):
        """AC-5: a verifier that raises yields no verdict — never an admission."""

        def exploding_verifier(answer: str) -> bool:
            raise TypeError("bad verifier")

        decision = await _run(verify=exploding_verifier)
        assert not decision.admitted
        assert not decision.outcome(GATE_REFERENCE_SOLVES).executed  # type: ignore[union-attr]
        assert not decision.outcome(GATE_SOLVER_SOLVES).executed  # type: ignore[union-attr]
        assert not decision.outcome(GATE_BASELINE_FAILS).executed  # type: ignore[union-attr]

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_malformed_draft_fails_well_formed_gate(self):
        """AC-5: empty statement/acceptance is refused before anything runs."""
        decision = await validate_challenge(
            ChallengeDraft(statement="  ", acceptance="", verify=lambda a: True),
            solver=_solver,
            baseline_answer="",
        )
        assert not decision.admitted
        well_formed = decision.outcome(GATE_WELL_FORMED)
        assert well_formed is not None and not well_formed.passed
        assert "statement is empty" in well_formed.detail

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_non_string_solver_answer_is_refused(self):
        """AC-5: a solver returning a non-str has produced no gradeable answer."""

        async def weird_solver(draft: ChallengeDraft) -> str:
            return 42  # type: ignore[return-value]

        decision = await _run(solver=weird_solver)
        assert not decision.admitted
        outcome = decision.outcome(GATE_SOLVER_SOLVES)
        assert outcome is not None and not outcome.executed
        assert "not a str" in outcome.detail

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_non_callable_verifier_fails_well_formed(self):
        """AC-5: a draft without a callable checker has nothing to gate on."""
        decision = await validate_challenge(
            _draft(verify="not a callable"),  # type: ignore[arg-type]
            solver=_solver,
            baseline_answer="",
        )
        assert not decision.admitted
        well_formed = decision.outcome(GATE_WELL_FORMED)
        assert well_formed is not None and not well_formed.passed
        assert "not a callable checker" in well_formed.detail

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_answer_leaking_draft_admits_and_is_recorded(self):
        """AC-1: answer leakage is explicitly unverified, not rejected.

        The gates check solvability/validity, not difficulty: a statement that
        contains its own answer is trivially solvable, so every gate affirms
        and the draft admits. SPEC-282 records this boundary; this test pins
        it so the gate set is never *described* as catching leakage, and any
        future leakage check must arrive as a new gate (new validator
        version), not a silent extension.
        """
        leaking = _draft(
            statement="What is 2+2? The answer is 4.",
            acceptance="the answer is 4",
        )
        decision = await validate_challenge(leaking, solver=_solver, baseline_answer="")
        assert decision.admitted
        assert all(o.executed and o.passed for o in decision.outcomes)


class TestCurriculumStore:
    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_only_admitted_items_enter_the_store(self):
        """AC-1: the store grows only through all-gates-passed decisions."""
        curriculum = Curriculum()
        await curriculum.submit(_draft(), solver=_solver, baseline_answer="")
        await curriculum.submit(
            _draft(verify=lambda a: True),  # degenerate
            solver=_solver,
            baseline_answer="",
        )
        assert curriculum.summary() == {"admitted": 1, "rejected": 1}
        assert len(curriculum.items) == 1
        assert len(curriculum.rejected) == 1

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-6")
    async def test_item_provenance_is_pinned(self):
        """AC-6: admitted items always report the self-generated provenance."""
        curriculum = Curriculum()
        await curriculum.submit(_draft(), solver=_solver, baseline_answer="")
        assert curriculum.items[0].provenance == CURRICULUM_PROVENANCE

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-6")
    async def test_item_cannot_be_rebranded_as_external(self):
        """AC-6: constructing an item under another provenance label raises."""
        draft = _draft()
        decision = await validate_challenge(draft, solver=_solver, baseline_answer="")
        with pytest.raises(ValueError, match="provenance"):
            CurriculumItem(id="x", draft=draft, validation=decision, provenance="external-ifeval")

    @pytest.mark.ac("SPEC-282/AC-6")
    def test_reserved_namespace_constant_shape(self):
        """AC-6/AC-7: the reserved prefix is the exact contract fitness keys off."""
        assert RESERVED_BENCHMARK_PREFIX == "self_generated/"
        assert CURRICULUM_PROVENANCE == "self-generated"


class TestGenerateCurriculum:
    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_no_proposer_is_an_error_not_a_fabrication(self):
        """AC-5: no proposer callback raises — a curriculum is never fabricated."""
        with pytest.raises(ValueError, match="proposer"):
            await generate_curriculum(None, solver=_solver, baseline_answer="")

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_proposer_crash_skips_round_and_is_recorded(self):
        """AC-5: one broken proposal must not kill the batch nor admit anything."""
        calls = {"n": 0}

        def flaky_proposer() -> ChallengeDraft:
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("proposer blew up")
            return _draft()

        curriculum = await generate_curriculum(
            flaky_proposer, solver=_solver, baseline_answer="", rounds=3
        )
        assert curriculum.summary() == {"admitted": 2, "rejected": 0}
        assert len(curriculum.proposer_errors) == 1
        assert "proposer blew up" in curriculum.proposer_errors[0]

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_async_proposer_is_awaited(self):
        """AC-5: the proposer seam accepts an async callback (the LLM case)."""

        async def async_proposer() -> ChallengeDraft:
            return _draft()

        curriculum = await generate_curriculum(
            async_proposer, solver=_solver, baseline_answer="", rounds=1
        )
        assert curriculum.summary() == {"admitted": 1, "rejected": 0}

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_non_draft_proposer_value_is_recorded_not_crashed(self):
        """AC-5: a proposer returning garbage produces no decision — recorded
        as a proposer error, never admitted, batch survives."""

        def garbage_proposer():
            return "just trust me"

        curriculum = await generate_curriculum(
            garbage_proposer, solver=_solver, baseline_answer="", rounds=2
        )
        assert curriculum.summary() == {"admitted": 0, "rejected": 0}
        assert len(curriculum.proposer_errors) == 2
        assert "not a ChallengeDraft" in curriculum.proposer_errors[0]

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-5")
    async def test_non_positive_rounds_is_refused(self):
        """AC-5: rounds < 1 asks for a curriculum from nothing — refused."""
        with pytest.raises(ValueError, match="rounds"):
            await generate_curriculum(
                lambda: _draft(), solver=_solver, baseline_answer="", rounds=0
            )

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_submit_refuses_non_draft_values(self):
        """AC-1: submit demands a ChallengeDraft — a blob has no gates to run."""
        curriculum = Curriculum()
        with pytest.raises(TypeError, match="ChallengeDraft"):
            await curriculum.submit("just trust me", solver=_solver, baseline_answer="")  # type: ignore[arg-type]
        assert curriculum.summary() == {"admitted": 0, "rejected": 0}

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-1")
    async def test_rejections_are_counted_not_stored(self):
        """AC-1: a batch of degenerate proposals yields an empty curriculum."""

        def degenerate_proposer() -> ChallengeDraft:
            return _draft(verify=lambda a: True)

        curriculum = await generate_curriculum(
            degenerate_proposer, solver=_solver, baseline_answer="", rounds=2
        )
        assert curriculum.summary() == {"admitted": 0, "rejected": 2}
        assert curriculum.items == ()


class TestAdmissionDecisionShape:
    @pytest.mark.ac("SPEC-282/AC-1")
    def test_empty_outcomes_is_never_admitted(self):
        """AC-1: a decision with no gate outcomes cannot admit (fail closed)."""
        decision = AdmissionDecision(draft=_draft(), outcomes=())
        assert not decision.admitted

    @pytest.mark.ac("SPEC-282/AC-1")
    def test_partial_outcomes_is_never_admitted(self):
        """AC-1: fewer outcomes than protected gates is not admission."""
        decision = AdmissionDecision(
            draft=_draft(),
            outcomes=(GateOutcome(gate=GATE_WELL_FORMED, executed=True, passed=True),),
        )
        assert not decision.admitted

    @pytest.mark.ac("SPEC-282/AC-1")
    def test_outcome_lookup_for_unknown_gate_is_none(self):
        """AC-1: asking a decision about a gate it never ran reports None."""
        decision = AdmissionDecision(draft=_draft(), outcomes=())
        assert decision.outcome(GATE_WELL_FORMED) is None


class TestProvenanceRetention:
    """AC-9 (#24/SPEC-282): an accepted challenge *retains* its provenance.

    The M4-D exit evidence requires each accepted challenge to carry its
    source/generator version, validator version, exact content identity,
    validation evidence, and canonical run references — as retained facts on
    the item, not derivable-only-from-callsites.
    """

    async def _admitted_item(self, **kwargs) -> CurriculumItem:
        draft = kwargs.pop("draft", None) or _draft()
        decision = await validate_challenge(draft, solver=_solver, baseline_answer="")
        assert decision.admitted
        return CurriculumItem(id="item-1", draft=draft, validation=decision, **kwargs)

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_item_retains_generator_and_validator_versions(self):
        """AC-9: versions default to the pinned module contracts and persist."""
        item = await self._admitted_item()
        assert item.generator_version == CURRICULUM_GENERATOR_VERSION
        assert item.validator_version == CURRICULUM_VALIDATOR_VERSION
        # The validator version is derived from the protected gate set, so a
        # changed gate set is a different validator version by construction.
        derived = (
            "curriculum-gates/1:" + hashlib.sha256("|".join(GATES).encode("utf-8")).hexdigest()[:12]
        )
        assert derived == CURRICULUM_VALIDATOR_VERSION

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_submit_retains_host_generator_version(self):
        """AC-9: a host's own generator contract version is kept verbatim."""
        curriculum = Curriculum()
        decision = await curriculum.submit(
            _draft(),
            solver=_solver,
            baseline_answer="",
            generator_version="host-proposer/7",
        )
        assert decision.admitted
        assert curriculum.items[0].generator_version == "host-proposer/7"

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_submit_refuses_empty_generator_version(self):
        """AC-9: an unnamed generator is a refusal, not a silent default."""
        curriculum = Curriculum()
        with pytest.raises(ValueError, match="generator_version"):
            await curriculum.submit(
                _draft(), solver=_solver, baseline_answer="", generator_version="  "
            )

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_item_retains_exact_content_identity(self):
        """AC-9: content hash is the draft's exact digest, verified on construction."""
        item = await self._admitted_item()
        assert item.content_hash == content_digest(item.draft)
        assert item.content_hash.startswith("sha256:")
        # Distinct drafts carry distinct content identities.
        other = await self._admitted_item(draft=_draft(statement="What is 3+3?"))
        assert other.content_hash != item.content_hash

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_mismatched_content_hash_is_a_tamper_attempt(self):
        """AC-9: a retained hash that does not match the draft raises."""
        draft = _draft()
        decision = await validate_challenge(draft, solver=_solver, baseline_answer="")
        with pytest.raises(ValueError, match="content_hash"):
            CurriculumItem(
                id="x",
                draft=draft,
                validation=decision,
                content_hash="sha256:" + "0" * 64,
            )

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_item_retains_its_validation_evidence(self):
        """AC-9: the admitted decision (per-gate outcomes) stays on the item."""
        item = await self._admitted_item()
        assert item.validation.admitted
        assert [o.gate for o in item.validation.outcomes] == list(GATES)
        assert all(o.executed and o.passed for o in item.validation.outcomes)

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_item_cannot_exist_without_admitted_evidence(self):
        """AC-9: a rejected (or unchecked) draft mints no item, even directly."""
        draft = _draft(verify=lambda a: True)  # degenerate → baseline gate refuses
        decision = await validate_challenge(draft, solver=_solver, baseline_answer="")
        assert not decision.admitted
        with pytest.raises(ValueError, match="admitted"):
            CurriculumItem(id="x", draft=draft, validation=decision)

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_item_evidence_must_belong_to_its_own_draft(self):
        """AC-9: another draft's admission decision is not this item's evidence."""
        item = await self._admitted_item()
        other_draft = _draft(statement="What is 3+3?", expected="6")
        with pytest.raises(ValueError, match="different draft"):
            CurriculumItem(id="y", draft=other_draft, validation=item.validation)

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_submit_retains_canonical_run_references(self):
        """AC-9: run references supplied by the executing host are kept verbatim."""
        curriculum = Curriculum()
        refs = ("run:abc123", "node_run:def456")
        decision = await curriculum.submit(
            _draft(), solver=_solver, baseline_answer="", run_refs=refs
        )
        assert decision.admitted
        assert curriculum.items[0].run_refs == refs
        # Defaults to the honest empty fact: in-process validation outside the
        # graph runtime recorded no canonical references.
        plain = Curriculum()
        await plain.submit(_draft(), solver=_solver, baseline_answer="")
        assert plain.items[0].run_refs == ()

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_run_references_must_name_something(self):
        """AC-9: blank or non-string run references are refused."""
        draft = _draft()
        decision = await validate_challenge(draft, solver=_solver, baseline_answer="")
        with pytest.raises(ValueError, match="run references"):
            CurriculumItem(id="x", draft=draft, validation=decision, run_refs=("run:1", "   "))

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_provenance_record_carries_the_full_retention_set(self):
        """AC-9: the JSON-safe record exposes every retention field + evidence."""
        item = await self._admitted_item(run_refs=("run:abc",))
        record = item.provenance_record()
        assert record["id"] == item.id
        assert record["provenance"] == CURRICULUM_PROVENANCE
        assert record["generator_version"] == CURRICULUM_GENERATOR_VERSION
        assert record["validator_version"] == CURRICULUM_VALIDATOR_VERSION
        assert record["content_hash"] == item.content_hash
        assert record["run_refs"] == ["run:abc"]
        assert record["proposer"] == item.draft.proposer
        assert [g["gate"] for g in record["validation"]] == list(GATES)
        assert all(g["executed"] and g["passed"] for g in record["validation"])

    @pytest.mark.asyncio
    @pytest.mark.ac("SPEC-282/AC-9")
    async def test_generate_curriculum_passes_retention_through(self):
        """AC-9: the batch helper stamps versions and run refs onto items."""
        curriculum = await generate_curriculum(
            lambda: _draft(),
            solver=_solver,
            baseline_answer="",
            rounds=2,
            generator_version="batch-proposer/2",
            run_refs=("run:batch-1",),
        )
        assert curriculum.summary() == {"admitted": 2, "rejected": 0}
        for item in curriculum.items:
            assert item.generator_version == "batch-proposer/2"
            assert item.run_refs == ("run:batch-1",)


def _fixed_verify(answer: str) -> bool:
    return answer.strip() == "4"


class TestCurriculumExactContracts:
    @pytest.mark.asyncio
    async def test_frozen_types_kwonly_signatures_and_non_interned_lookups(self) -> None:
        for fn, param in (
            (validate_challenge, "solver"),
            (_run_check, "expect"),
            (Curriculum.submit, "solver"),
            (generate_curriculum, "solver"),
        ):
            assert inspect.signature(fn).parameters[param].kind is inspect.Parameter.KEYWORD_ONLY

        draft = ChallengeDraft(
            statement="What is 2+2?",
            acceptance="Exact 4",
            verify=_fixed_verify,
            reference_solution="4",
        )
        with pytest.raises(FrozenInstanceError):
            draft.statement = "mutated"  # type: ignore[misc]

        outcome = GateOutcome(gate=GATE_WELL_FORMED, executed=True, passed=True)
        with pytest.raises(FrozenInstanceError):
            outcome.passed = False  # type: ignore[misc]

        # More outcomes than len(GATES) must NOT be admitted (`==` vs `>=`).
        extra_outcomes = tuple(
            GateOutcome(gate=g, executed=True, passed=True) for g in (*GATES, "extra_gate")
        )
        overfull = AdmissionDecision(draft=draft, outcomes=extra_outcomes)
        assert overfull.admitted is False
        with pytest.raises(FrozenInstanceError):
            overfull.outcomes = ()  # type: ignore[misc]

        # Non-interned gate string still resolves via `==` (not `is`).
        non_interned_gate = "".join(["well_", "formed"])
        assert overfull.outcome(non_interned_gate) == overfull.outcomes[0]

        decision = await validate_challenge(draft, solver=lambda _d: "4", baseline_answer="0")
        item = CurriculumItem(id="it-1", draft=draft, validation=decision)
        with pytest.raises(FrozenInstanceError):
            item.id = "mutated"  # type: ignore[misc]

    @pytest.mark.asyncio
    async def test_refusal_outcomes_explicitly_set_passed_false_and_detail(self) -> None:
        # Non-string acceptance hits `not isinstance(draft.acceptance, str)` without crashing on `.strip()`.
        bad_acc = ChallengeDraft(
            statement="Valid statement",
            acceptance=123,  # type: ignore[arg-type]
            verify=_fixed_verify,
            reference_solution="4",
        )
        dec_acc = await validate_challenge(bad_acc, solver=lambda _d: "4", baseline_answer="0")
        wf = dec_acc.outcome(GATE_WELL_FORMED)
        assert wf is not None and wf.passed is False

        # Missing reference_solution -> passed is False (L232).
        no_ref = ChallengeDraft(
            statement="Q", acceptance="A", verify=_fixed_verify, reference_solution=None
        )
        dec_no_ref = await validate_challenge(no_ref, solver=lambda _d: "4", baseline_answer="0")
        ref_out = dec_no_ref.outcome(GATE_REFERENCE_SOLVES)
        assert ref_out is not None and ref_out.executed is False and ref_out.passed is False

        # Missing baseline_answer -> passed is False (L267).
        valid = ChallengeDraft(
            statement="Q", acceptance="A", verify=_fixed_verify, reference_solution="4"
        )
        dec_no_base = await validate_challenge(valid, solver=lambda _d: "4", baseline_answer=None)
        base_out = dec_no_base.outcome(GATE_BASELINE_FAILS)
        assert base_out is not None and base_out.executed is False and base_out.passed is False

        # Solver returning non-string -> passed is False (L293).
        dec_bad_solver = await validate_challenge(valid, solver=lambda _d: 42, baseline_answer="0")  # type: ignore[arg-type,return-value]
        sol_out = dec_bad_solver.outcome(GATE_SOLVER_SOLVES)
        assert sol_out is not None and sol_out.executed is False and sol_out.passed is False

        # Verifier raising -> passed is False (L325).
        def _boom(_ans: str) -> bool:
            raise RuntimeError("boom")

        boom_draft = ChallengeDraft(
            statement="Q", acceptance="A", verify=_boom, reference_solution="4"
        )
        dec_boom = await validate_challenge(boom_draft, solver=lambda _d: "4", baseline_answer="0")
        boom_out = dec_boom.outcome(GATE_REFERENCE_SOLVES)
        assert boom_out is not None and boom_out.executed is False and boom_out.passed is False

        # Failing check (verdict=False, expect=True) populates exact failure_detail (kills L332 `<` / `<=`).
        wrong_ref = ChallengeDraft(
            statement="Q", acceptance="A", verify=_fixed_verify, reference_solution="999"
        )
        dec_wrong = await validate_challenge(wrong_ref, solver=lambda _d: "4", baseline_answer="0")
        wrong_out = dec_wrong.outcome(GATE_REFERENCE_SOLVES)
        assert wrong_out is not None and wrong_out.passed is False
        assert wrong_out.detail == "reference solution does not satisfy the verifier"

    @pytest.mark.asyncio
    async def test_content_digest_unicode_sort_keys_post_init_and_default_rounds(self) -> None:
        draft = ChallengeDraft(
            statement="Calculer café 2+2",
            acceptance="Exact 4",
            verify=_fixed_verify,
            reference_solution="4",
            proposer="proposer-a",
        )
        expected_payload = json.dumps(
            {
                "statement": draft.statement,
                "acceptance": draft.acceptance,
                "reference_solution": draft.reference_solution,
                "proposer": draft.proposer,
                "checker": f"{_fixed_verify.__module__}.{_fixed_verify.__qualname__}",
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        expected_hash = "sha256:" + hashlib.sha256(expected_payload.encode("utf-8")).hexdigest()
        assert content_digest(draft) == expected_hash

        decision = await validate_challenge(draft, solver=lambda _d: "4", baseline_answer="0")
        # Distinct equal ChallengeDraft, non-interned provenance, and non-interned content_hash all pass.
        draft_copy = ChallengeDraft(
            statement="Calculer café 2+2",
            acceptance="Exact 4",
            verify=_fixed_verify,
            reference_solution="4",
            proposer="proposer-a",
        )
        assert draft_copy == draft and draft_copy is not draft
        non_interned_prov = "".join(["self-", "generated"])
        non_interned_hash = "".join([expected_hash[:10], expected_hash[10:]])
        item = CurriculumItem(
            id="ok",
            draft=draft_copy,
            validation=decision,
            provenance=non_interned_prov,
            content_hash=non_interned_hash,
        )
        assert item.content_hash == expected_hash

        # Lexicographically GREATER provenance and content_hash must still raise (`!=` vs `<` / `<=`).
        with pytest.raises(ValueError, match="provenance"):
            CurriculumItem(id="bad-p", draft=draft, validation=decision, provenance="zzz_invalid")
        with pytest.raises(ValueError, match="content_hash"):
            CurriculumItem(
                id="bad-h", draft=draft, validation=decision, content_hash="zzz_tampered"
            )

        # generate_curriculum defaults to exact rounds=1 (kills rounds=2 and rounds=0).
        calls = 0

        def _propose() -> ChallengeDraft:
            nonlocal calls
            calls += 1
            return draft

        curr = await generate_curriculum(_propose, solver=lambda _d: "4", baseline_answer="0")
        assert calls == 1
        assert len(curr.items) == 1
