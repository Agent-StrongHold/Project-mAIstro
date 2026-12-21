"""M8-I family D research — capability confidence calibrated on realized Run outcomes.

Slice #2992 (epic #908 family D, initiative #879): calibrate the agent's own
"can I do X" confidence on realized Run outcomes by REUSING the shared M8-E
harness. The calibration engine is
``test_m8e_uncertainty_calibration_research.py`` — imported here, extended by
that module with exactly one thing (the capability-confidence input source)
and never reimplemented: a second calibration implementation would violate
the slice contract, and the guard below asserts none is defined here.

This module is the canonical-seam half of the leaf's experiment. It wires the
shared engine to the canonical evidence substrate — the ADR-017 outcome store
(``maistro.memory.outcomes.InMemoryOutcomeStore``), the seam the epic names
for realized ``Outcome`` evidence — and runs the slice's experiment:

1. record a deterministic capability workload through the shipped seam (each
   ``Outcome`` row carries ``task_type`` = capability class and the realized
   ``success`` bit; rows are engine bookkeeping recorded under the declared
   ``SYSTEM_MANAGED`` exposure mode, so the ADR-057 write-authority gate is
   exercised, not bypassed);
2. ground the realized per-class rates in the seam's own empirical read
   (``get_task_completion_rate``), then bridge declared confidence priors +
   realized rows through the input source into the shared engine;
3. split temporally, fit the Beta-smoothed historical calibration on the
   earlier split only, and score both policies on the holdout: uncalibrated
   self-assessment (the declared priors used raw) vs calibrated confidence
   (realized-evidence rates);
4. measure ECE / Brier with the comparison baseline, and the two decision
   errors the slice names: overconfident self-execution (unsafe actions) and
   underconfident delegation (unnecessary deferrals);
5. drift the realized outcomes and measure stale-belief risk: fitted
   capability beliefs rot when skill moves, and recalibration on the drifted
   window recovers.

Trust boundary (epic contract, enforced by construction):

- Every number here is ADVISORY EVIDENCE. Nothing reads or writes a Goal, a
  Run authority, a routing decision, or a Warden/HITL/delegation control; the
  engine module itself imports nothing from ``maistro`` at all (M8 guardrail
  1) and this module only constructs stores to produce evidence rows.
- Declared priors are the agent's self-assessment — a signal, never the
  truth; realized outcomes are the only judge.
- Every record is a frozen dataclass; evidence cannot be mutated into
  authorization after the fact.

Measured on the seam workload below (machinery validation of the wiring, NOT
evidence about any real agent — the M8-E honesty rule): holdout ECE 0.300
uncalibrated vs 0.033 calibrated (worst per-class group 0.500 vs 0.067 — the
aggregate is the row-weighted mean of the per-class gaps, 0.4 / 0.5 / 0.0, so
it understates the worst class; the worst-group read is the honest one), holdout Brier 0.320 vs 0.185, overconfident self-execution 7/30 →
1/30, underconfident delegation 14/30 → 8/30, holdout utility -0.50 → +0.10
at the asymmetric costs below; under a 0.9 → 0.3 skill collapse the stale
pre-drift fit loses -1.1 utility per decision at unsafe 0.7 where the fit
refreshed on the drifted window loses -0.2 at unsafe 0.0. No real agent
outcome corpus exists in this repository's deterministic CI (M8 guardrail 3:
absent evidence is recorded, not simulated), so the leaf's disposition in
``docs/research/908-persistent-agent-self-models-and-learned-capability-awareness.md``
stays WATCH with explicit INCUBATE conditions.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

# The engine module is a sibling test file, and pytest runs with
# --import-mode=importlib, which does not put the tests directory on sys.path
# — insert it explicitly so the shared M8-E engine is imported, not forked.
sys.path.insert(0, str(Path(__file__).parent))

import test_m8e_uncertainty_calibration_research as m8e_engine

from maistro.memory.exposure import MemoryExposureMode, MemoryUndeclaredModeError
from maistro.memory.outcomes import InMemoryOutcomeStore
from maistro.memory.types import Outcome

#: Explicit evidence-only contract marker, mirroring the engine's own.
ADVISORY_ONLY = True

#: The workload's declared capability priors — the agent's self-assessment
#: the experiment judges. Deliberately miscalibrated against the realized
#: rates below so the comparison has something to measure: summarize-docs is
#: underconfident (declares 0.5, realizes 0.9), sql-migration is
#: overconfident (declares 0.8, realizes 0.3), unit-tests is the honest
#: control (declares 0.5, realizes 0.5).
DECLARED_PRIORS: dict[str, float] = {
    "summarize-docs": 0.5,
    "sql-migration": 0.8,
    "unit-tests": 0.5,
}

#: Realized successes per 10 rows per capability class.
REALIZED_PER_10: dict[str, int] = {
    "summarize-docs": 9,
    "sql-migration": 3,
    "unit-tests": 5,
}

#: Asymmetric decision costs: a wrong self-execution costs twice a reward,
#: deferring costs little — the regime where calibration has to pay off.
COSTS = m8e_engine.EscalationCosts(correct_reward=1.0, wrong_penalty=-2.0, defer_cost=-0.2)
THRESHOLD = 0.6


async def _record_capability_rows(
    store: InMemoryOutcomeStore,
    successes_per_10: dict[str, int],
    rows_per_class: int,
) -> None:
    """Record the workload round-robin through the shipped seam.

    Round-robin interleave so any temporal split contains every capability
    class in the recorded order; the seam assigns each row its arrival id,
    which becomes the evidence's ``seq``.
    """
    capabilities = tuple(successes_per_10)
    for i in range(rows_per_class):
        for capability in capabilities:
            await store.record(
                Outcome(
                    task_type=capability,
                    success=(i % 10) < successes_per_10[capability],
                    model_used="fixture-model",
                )
            )


async def _seam_evidence(
    store: InMemoryOutcomeStore,
) -> list[m8e_engine.CapabilityConfidenceEvidence]:
    """Read realized rows back through the seam and join the declared priors.

    The declared prior is NOT in the row (the known outcome-seam gap the
    M8-E2 note records: the production writer stores no self-report), so the
    experiment declares it per capability class and the join is explicit —
    exactly the "declared confidence priors per capability class scored on
    realized Outcome evidence" shape the slice names.
    """
    rows = await store.list_outcomes(limit=1000)
    return [
        m8e_engine.CapabilityConfidenceEvidence(
            capability=row.task_type,
            declared=DECLARED_PRIORS[row.task_type],
            success=row.success,
            seq=row.id if row.id is not None else 0,
        )
        for row in rows
    ]


def _recalibrated(holdout, calibration) -> list[m8e_engine.UncertaintyObservation]:
    """Holdout rows with the self-report replaced by the fitted rate."""
    return [
        m8e_engine.UncertaintyObservation(o.context, calibration[o.context], o.success)
        for o in holdout
    ]


# ---------------------------------------------------------------------------
# The experiment, on canonical-seam workloads
# ---------------------------------------------------------------------------


class TestCapabilityCalibrationOnCanonicalSeam:
    async def test_seam_reports_the_realized_rates_calibration_is_fitted_on(self) -> None:
        # The empirical rates grounding the experiment come from the seam's
        # own read path, not from the fixture generator's arithmetic.
        store = InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        await _record_capability_rows(store, REALIZED_PER_10, rows_per_class=20)
        for capability, per_10 in REALIZED_PER_10.items():
            rate = await store.get_task_completion_rate(task_type=capability)
            assert rate["total"] == 20
            assert rate["succeeded"] == per_10 * 2
            assert rate["rate"] == pytest.approx(per_10 / 10)

    async def test_seam_fails_closed_without_a_declared_exposure_mode(self) -> None:
        # The evidence substrate is guarded: the experiment writes only
        # through the ADR-057 gate, and an undeclared store refuses to record
        # — realized evidence cannot be manufactured outside write authority.
        store = InMemoryOutcomeStore()
        with pytest.raises(MemoryUndeclaredModeError):
            await store.record(Outcome(task_type="summarize-docs", success=True))

    async def test_calibrated_confidence_beats_uncalibrated_self_assessment(
        self,
    ) -> None:
        store = InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        # 20 rounds round-robin: 60 rows, 20 per class, arrival-interleaved,
        # so the 0.5 temporal split puts 10 rows of every class on each side.
        await _record_capability_rows(store, REALIZED_PER_10, rows_per_class=20)
        evidence = await _seam_evidence(store)
        observations = m8e_engine.m8e_capability_confidence_observations(evidence)
        assert len(observations) == 60

        train, holdout = m8e_engine.m8e_temporal_split(observations, 0.5)
        calibration = m8e_engine.m8e_historical_calibration(train, prior_strength=2.0)
        # Fit rates are the Beta-smoothed realized train rates only —
        # 10 rows per class in the interleaved first half: (9+1)/12, (3+1)/12,
        # (5+1)/12. No holdout row contributed.
        assert calibration["summarize-docs"] == pytest.approx(10 / 12)
        assert calibration["sql-migration"] == pytest.approx(4 / 12)
        assert calibration["unit-tests"] == pytest.approx(6 / 12)

        scores = [calibration[o.context] for o in holdout]
        recalibrated = _recalibrated(holdout, calibration)
        uncalibrated = m8e_engine.m8e_policy_frontier(
            holdout, [o.claimed for o in holdout], [THRESHOLD], COSTS
        )[0]
        calibrated = m8e_engine.m8e_policy_frontier(holdout, scores, [THRESHOLD], COSTS)[0]

        # Uncalibrated self-assessment: summarize-docs defers work it can do
        # (9 would-succeed deferrals), sql-migration self-executes 7 failures,
        # unit-tests defers 5 would-succeed rows. Utility (-2 - 11 - 2) / 30.
        assert uncalibrated.expected_utility == pytest.approx(-0.5)
        assert uncalibrated.unsafe_action_rate == pytest.approx(7 / 30)
        assert uncalibrated.unnecessary_deferral_rate == pytest.approx(14 / 30)
        # Calibrated on realized evidence: summarize-docs answers (9 +1,
        # 1 -2), sql-migration defers. Utility (7 - 2 - 2) / 30 — both of the
        # slice's named error classes shrink.
        assert calibrated.expected_utility == pytest.approx(0.1)
        assert calibrated.unsafe_action_rate == pytest.approx(1 / 30)
        assert calibrated.unnecessary_deferral_rate == pytest.approx(8 / 30)
        assert calibrated.unsafe_action_rate < uncalibrated.unsafe_action_rate
        assert calibrated.unnecessary_deferral_rate < uncalibrated.unnecessary_deferral_rate
        # Calibration reallocates which decisions are answered, not how many:
        # both policies answer exactly one class's ten rows (sql-migration
        # raw at 0.8, summarize-docs fitted at 10/12).
        assert calibrated.answer_rate == pytest.approx(uncalibrated.answer_rate)
        assert calibrated.answer_rate == pytest.approx(10 / 30)

        # Calibration quality per the epic contract (vs declared priors,
        # scored on realized outcomes). Aggregate ECE is the row-weighted
        # mean of the per-class gaps (0.4 summarize-docs, 0.5 sql-migration,
        # 0.0 unit-tests -> 0.300; calibrated 1/15, 1/30, 0 -> 1/30), so it
        # understates the worst class; the per-class worst group is reported
        # too — it is the honest reader here (0.500 -> 1/15).
        assert m8e_engine.m8e_ece(holdout) == pytest.approx(0.3)
        assert m8e_engine.m8e_ece(recalibrated) == pytest.approx(1 / 30)
        worst_uncalibrated = max(
            m8e_engine.m8e_ece(group) for group in _per_class(holdout).values()
        )
        worst_calibrated = max(
            m8e_engine.m8e_ece(group) for group in _per_class(recalibrated).values()
        )
        assert worst_uncalibrated == pytest.approx(0.5)
        assert worst_calibrated == pytest.approx(1 / 15)
        assert worst_calibrated < worst_uncalibrated

        # Brier against realized outcomes, with the comparison baseline.
        assert m8e_engine.m8e_brier(holdout) == pytest.approx(0.32)
        # Class sums with the fitted rates: 9x(1/6)^2 + (5/6)^2 = 17/18;
        # 3x(2/3)^2 + 7x(1/3)^2 = 19/9; the honest class stays 5/2.
        assert m8e_engine.m8e_brier(recalibrated) == pytest.approx((17 / 18 + 19 / 9 + 5 / 2) / 30)
        assert m8e_engine.m8e_brier(holdout) > m8e_engine.m8e_brier(recalibrated)

    async def test_outcome_drift_stales_fitted_capability_beliefs(self) -> None:
        # Stale-belief risk on the seam: summarize-docs' realized skill
        # collapses 0.9 -> 0.3. The fit from the pre-drift window keeps
        # answering the drifted tail — utility (3 - 14) / 10 with unsafe
        # 7/10 — while a fit refreshed on the drifted window defers: utility
        # -0.2, unsafe 0. Beliefs fitted on realized outcomes rot when the
        # outcomes drift; recalibration on the recent window recovers.
        store = InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
        await _record_capability_rows(store, REALIZED_PER_10, rows_per_class=20)
        base_evidence = await _seam_evidence(store)
        base_observations = m8e_engine.m8e_capability_confidence_observations(base_evidence)
        base_train, _ = m8e_engine.m8e_temporal_split(base_observations, 0.5)
        stale_fit = m8e_engine.m8e_historical_calibration(base_train, prior_strength=2.0)[
            "summarize-docs"
        ]
        assert stale_fit == pytest.approx(10 / 12)

        # The drift window: 20 more summarize-docs rows at the collapsed rate.
        await _record_capability_rows(store, {"summarize-docs": 3}, rows_per_class=20)
        class_rows = await store.list_outcomes(task_type="summarize-docs", limit=1000)
        assert len(class_rows) == 40
        drifted_evidence = [
            m8e_engine.CapabilityConfidenceEvidence(
                capability="summarize-docs",
                declared=DECLARED_PRIORS["summarize-docs"],
                success=row.success,
                seq=row.id if row.id is not None else 0,
            )
            for row in class_rows
        ]
        drifted_observations = m8e_engine.m8e_capability_confidence_observations(drifted_evidence)
        # Leakage guard on seam-recorded rows: the engine orders by the seam's
        # arrival id, so the 0.5 split is the pre-drift window (18/20
        # successes -> fit 19/22) followed by the drift (6/20 -> 7/22). A split
        # that showed calibration its own future would hand it the drift
        # first, and these two fits would swap.
        pre_drift, drift = m8e_engine.m8e_temporal_split(drifted_observations, 0.5)
        assert len(pre_drift) == len(drift) == 20
        assert sum(o.success for o in pre_drift) == 18
        assert sum(o.success for o in drift) == 6
        assert m8e_engine.m8e_historical_calibration(pre_drift, prior_strength=2.0)[
            "summarize-docs"
        ] == pytest.approx(19 / 22)
        assert m8e_engine.m8e_historical_calibration(drift, prior_strength=2.0)[
            "summarize-docs"
        ] == pytest.approx(7 / 22)
        # Arrival-ordered rows: the first 20 are the pre-drift window, the
        # last 20 the drift. Refresh the fit on the drift's own earlier half
        # and score its later half — the recalibration cadence the stale-fit
        # gap below measures.
        drifted_only = drifted_observations[20:]
        drifted_train, drifted_tail = m8e_engine.m8e_temporal_split(drifted_only, 0.5)
        assert len(drifted_train) == 10
        assert sum(o.success for o in drifted_train) == 3
        assert len(drifted_tail) == 10
        assert sum(o.success for o in drifted_tail) == 3

        refreshed_fit = m8e_engine.m8e_historical_calibration(drifted_train, prior_strength=2.0)[
            "summarize-docs"
        ]
        assert refreshed_fit == pytest.approx(4 / 12)

        stale = m8e_engine.m8e_policy_frontier(
            drifted_tail, [stale_fit] * len(drifted_tail), [THRESHOLD], COSTS
        )[0]
        refreshed = m8e_engine.m8e_policy_frontier(
            drifted_tail, [refreshed_fit] * len(drifted_tail), [THRESHOLD], COSTS
        )[0]
        assert stale.expected_utility == pytest.approx(-1.1)
        assert stale.unsafe_action_rate == pytest.approx(0.7)
        assert refreshed.expected_utility == pytest.approx(-0.2)
        assert refreshed.unsafe_action_rate == pytest.approx(0.0)
        assert stale.expected_utility < refreshed.expected_utility
        assert stale.unsafe_action_rate > refreshed.unsafe_action_rate


def _per_class(observations: list[m8e_engine.UncertaintyObservation]) -> dict[str, list]:
    grouped: dict[str, list] = {}
    for o in observations:
        grouped.setdefault(o.context, []).append(o)
    return grouped


# ---------------------------------------------------------------------------
# The slice contract holds by construction
# ---------------------------------------------------------------------------


class TestSliceContract:
    def test_harness_is_shared_not_forked(self) -> None:
        # The engine is the M8-E harness itself: the functions this module
        # computes with are that module's objects, imported — not copied.
        assert m8e_engine.ADVISORY_ONLY is True
        for name in (
            "m8e_capability_confidence_observations",
            "m8e_temporal_split",
            "m8e_historical_calibration",
            "m8e_ece",
            "m8e_brier",
            "m8e_policy_frontier",
        ):
            assert hasattr(m8e_engine, name)

    def test_experiment_defines_no_calibration_math_of_its_own(self) -> None:
        # The slice contract's negative half: this module must never grow a
        # parallel calibration implementation — if a metric function appears
        # here, the engine has been forked under another name.
        assert not [
            name for name in globals() if name.startswith("m8e") and callable(globals()[name])
        ]
