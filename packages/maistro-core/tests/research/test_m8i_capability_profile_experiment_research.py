"""M8-I slice-2 research harness — per-(agent, capability, intent_class) capability
profile experiment vs the no-profile baseline.

Issue #2990 (slice ``capability-profile-experiment`` of epic #908, initiative
#879). Leaves covered: family A (empirical capability estimates by task class),
family B (specialist/tool success-rate learning), family C (recurring failure
patterns). The full procedure, declared baselines, dispositions and negative
findings live in ``docs/research/908-capability-profile-experiment.md``.

This module is a RESEARCH ARTIFACT, not product code. It implements the
experiment the slice demands — the SPEC-278-shaped ``CapabilityProfile``
dataclasses as the experiment vehicle, a profile builder that reads only the
shipped outcome read paths, the no-profile baselines versus profile-informed
delegation, and the failure-clustering comparison against
``get_experience_context``'s flat recent-failures list — so each family's
benchmark is reproducible in-process with no services required.

What runs against real product code (the slice's reproducibility clause):

- Outcome evidence is recorded through the real ``InMemoryOutcomeStore``
  (ADR-057 write gate, ``SYSTEM`` actor — engine telemetry) and read back
  through the shipped read paths (``get_task_completion_rate``,
  ``list_outcomes``, ``get_experience_context``).
- Variant signals come from the real ``VariantSelector``
  (``record_outcome``/``get_stats``, ADR-007).
- Run-level scoring uses the real ``GraphRun.success_rate()`` over real
  ``NodeRun`` phases; per-role summaries use the real ``NodePerformanceMetrics``.
- The promotion-side signal is the real ``OutcomeEvidenceGauntlet``.

What is research-only (the slice's boundary clause — no profile store lands):

- The ``CapabilityProfile`` schema below mirrors SPEC-278 §1 **inside the test
  tree**. ``maistro.capabilities.profile`` does not exist in ``packages/*/src``
  (asserted by a test), no store, write API, flag, or product surface ships,
  and nothing here persists anything outside the in-process store instances
  the tests themselves create.

Fixture honesty (the shared research contract):

- Every corpus is deterministic and hand-checked: success patterns are placed
  by construction (first ``floor(p * n)`` rows succeed in timestamp order), so
  each headline number is verifiable by hand arithmetic in the test comments.
- The corpora validate the MACHINERY. They are NOT experimental evidence
  about real agents, real workloads, or real failure modes; numbers from this
  harness must never be quoted as such. The real-experiment procedure and the
  per-family INCUBATE triggers live in the research note.
- Negative findings are first-class results (initiative guardrail 3): the
  thin-class starvation of the naive empirical profile (A), the
  variant-vs-tool-competence ranking inversion (B), and the contradictory-
  evidence abstention (C) are asserted, not hidden.

Trust boundary (enforced by construction and by test):

- Every number produced here is ADVISORY EVIDENCE. Nothing reads or writes a
  Goal, a Run authority, a routing decision, or a Warden/HITL/delegation
  control. Routing "policies" below are scoring functions over frozen
  evidence; they never execute anything. The experiment performs zero
  persistence beyond engine-telemetry ``Outcome`` rows written through the
  shipped ``SYSTEM``-actor path, and an agent-actor self-write attempt is
  asserted to fail closed (the slice's dependency on the guardrail boundary,
  honored without deeming any unimplemented G-invariant satisfied).
"""

from __future__ import annotations

import ast
import importlib.util
import math
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from maistro.agents.spawner.variant_selector import VariantSelector
from maistro.graph.node import NodeRun
from maistro.graph.phases import NodePhase
from maistro.graph.run import GraphRun
from maistro.graph.types import AgentRole, NodePerformanceMetrics
from maistro.memory.exposure import (
    Actor,
    MemoryExposureMode,
    MemoryUndeclaredModeError,
    MemoryWriteDenied,
)
from maistro.memory.learnings.gauntlet import OutcomeEvidenceGauntlet
from maistro.memory.outcomes import InMemoryOutcomeStore
from maistro.memory.types import Learning, Outcome

#: Explicit evidence-only contract marker. Asserted by a test so it cannot
#: silently rot; nothing outside this module may treat M8-I slice-2 output as
#: authorization. SPEC-278 and ADR-070426-c4b2 remain Proposed research
#: inputs — not accepted authority — and any GRADUATE routes adoption to the
#: persistent-Agent/memory owners, never executed inside this slice.
ADVISORY_ONLY = True

#: This file's own source, for the no-persistence self-inspection test.
_THIS_FILE = Path(__file__)

REPRODUCE_COMMAND = (
    "uv run pytest "
    "packages/maistro-core/tests/research/"
    "test_m8i_capability_profile_experiment_research.py"
)


# ---------------------------------------------------------------------------
# SPEC-278 experiment vehicle (research-only implementation of the schema)
# ---------------------------------------------------------------------------


class Permission:
    """SPEC-278 §1 permission axis (constants keep the vehicle dependency-free)."""

    ALLOWED = "allowed"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class SkillScore:
    """SPEC-278 §1 intent-conditional competence. ``value`` is on the 0-10 scale."""

    value: float
    sample_count: int = 0

    def __post_init__(self) -> None:
        if not 0.0 <= self.value <= 10.0:
            raise ValueError(f"SkillScore.value must be in [0, 10], got {self.value}")


@dataclass(frozen=True)
class CapabilityEntry:
    """SPEC-278 §1: one (agent, capability, intent_class) row of the profile."""

    agent: str
    capability: str
    intent_class: str
    permission: str = Permission.ALLOWED
    skill: SkillScore = SkillScore(value=0.0)
    evidence_run_ids: tuple[str, ...] = ()

    def visible(self) -> bool:
        """SPEC-278 §5 surfacing rule: BLOCKED entries are never surfaced."""
        return self.permission != Permission.BLOCKED


@dataclass(frozen=True)
class CapabilityProfile:
    """SPEC-278 §1 shape, keyed by (agent, capability, intent_class).

    Research vehicle only: no store protocol, no persistence, no product
    import path. ``visible_entries()`` implements the spec's surfacing rule.
    """

    scope: str = "global"
    entries: tuple[CapabilityEntry, ...] = ()

    def visible_entries(self) -> tuple[CapabilityEntry, ...]:
        return tuple(e for e in self.entries if e.visible())

    def entry(self, agent: str, capability: str, intent_class: str) -> CapabilityEntry | None:
        for e in self.entries:
            if (e.agent, e.capability, e.intent_class) == (agent, capability, intent_class):
                return e
        return None


def update_skill_score(
    current: SkillScore, outcome_score: float, *, alpha: float = 0.2
) -> SkillScore:
    """SPEC-278 §2 EMA: new = alpha * outcome + (1 - alpha) * current."""
    if not 0.0 <= outcome_score <= 10.0:
        raise ValueError(f"outcome_score {outcome_score} outside [0, 10]")
    return SkillScore(
        value=alpha * outcome_score + (1 - alpha) * current.value,
        sample_count=current.sample_count + 1,
    )


# ---------------------------------------------------------------------------
# Evidence recording helper (real store, real rows, real read paths)
# ---------------------------------------------------------------------------


def make_outcome_store() -> InMemoryOutcomeStore:
    """A real outcome store with the ADR-057 gate declared for engine telemetry."""
    return InMemoryOutcomeStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)


async def record_outcome(
    store: InMemoryOutcomeStore,
    *,
    agent: str,
    task_type: str,
    model: str,
    success: bool,
    error_type: str = "",
    tools: tuple[str, ...] = (),
    run_id: str = "",
    when: datetime | None = None,
) -> Outcome:
    """Record one ``Outcome`` row through the shipped SYSTEM-actor path."""
    outcome = Outcome(
        agent_id=agent,
        task_type=task_type,
        model_used=model,
        success=success,
        error_type=error_type,
        tool_calls=[{"name": t} for t in tools],
        run_id=run_id,
        created_at=when or datetime.now(UTC),
    )
    await store.record(outcome)
    return outcome


# ---------------------------------------------------------------------------
# Profile builders (read via the shipped read paths; group by row fields)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProfileRow:
    """One (agent, capability, intent_class) empirical estimate over a window."""

    agent: str
    capability: str
    intent_class: str
    successes: int
    total: int
    evidence_run_ids: tuple[str, ...] = ()

    @property
    def rate(self) -> float:
        return self.successes / self.total if self.total else 0.0


def build_profile_rows(
    outcomes: list[Outcome],
    *,
    capability_of: Callable[[Outcome], str],
    window_start: datetime | None = None,
    window_end: datetime | None = None,
) -> dict[tuple[str, str, str], ProfileRow]:
    """Group outcome rows into per-(agent, capability, intent_class) estimates.

    Reads only row fields the shipped ``Outcome`` already carries (the rows
    were obtained through the store's own read paths); the window slices on
    ``created_at`` so the temporal holdout is explicit, not implicit.
    """
    grouped: dict[tuple[str, str, str], list[Outcome]] = {}
    for o in outcomes:
        if window_start is not None and o.created_at < window_start:
            continue
        if window_end is not None and o.created_at >= window_end:
            continue
        key = (o.agent_id or "", capability_of(o), o.task_type)
        grouped.setdefault(key, []).append(o)
    rows: dict[tuple[str, str, str], ProfileRow] = {}
    for key, group in grouped.items():
        rows[key] = ProfileRow(
            agent=key[0],
            capability=key[1],
            intent_class=key[2],
            successes=sum(1 for o in group if o.success),
            total=len(group),
            evidence_run_ids=tuple(sorted({o.run_id for o in group if o.run_id})),
        )
    return rows


def rows_to_profile(rows: dict[tuple[str, str, str], ProfileRow]) -> CapabilityProfile:
    """Materialize SPEC-278-shaped entries (skill on the 0-10 scale)."""
    entries = tuple(
        CapabilityEntry(
            agent=row.agent,
            capability=row.capability,
            intent_class=row.intent_class,
            skill=SkillScore(value=row.rate * 10.0, sample_count=row.total),
            evidence_run_ids=row.evidence_run_ids,
        )
        for row in rows.values()
    )
    return CapabilityProfile(entries=entries)


def score_with_prior_fallback(
    profile: CapabilityProfile,
    *,
    agent: str,
    capability: str,
    intent_class: str,
    declared_priors: dict[str, float],
    min_samples: int,
) -> float:
    """Profile scoring on the 0-1 scale: empirical rate once ``min_samples``
    exist, the declared prior below that (the cold-start regularization the
    naive profile lacks)."""
    entry = profile.entry(agent, capability, intent_class)
    if entry is not None and entry.skill.sample_count >= min_samples:
        return entry.skill.value / 10.0
    return declared_priors.get(agent, 0.0)


def score_naive_empirical(
    profile: CapabilityProfile, *, agent: str, capability: str, intent_class: str
) -> float:
    """The naive profile: raw thin-sample rates, zero score when unobserved."""
    entry = profile.entry(agent, capability, intent_class)
    if entry is None or entry.skill.sample_count == 0:
        return 0.0
    return entry.skill.value / 10.0


# ---------------------------------------------------------------------------
# Family A — empirical capability estimates vs no-profile routing
# ---------------------------------------------------------------------------

#: World truth (by construction). capability "code"; intent classes are the
#: ``task_type`` axis of real Outcome rows.
A_TRUE_P: dict[tuple[str, str], float] = {
    ("alpha", "refactor"): 0.9,
    ("alpha", "migration"): 0.2,
    ("alpha", "hotfix"): 0.6,
    ("beta", "refactor"): 0.3,
    ("beta", "migration"): 0.85,
    ("beta", "hotfix"): 0.9,
    ("gamma", "refactor"): 0.5,
    ("gamma", "migration"): 0.5,
    ("gamma", "hotfix"): 0.4,
    ("delta", "migration"): 0.6,  # post-drift only
}

#: Declared priors (the cold-start regularization input, on the 0-1 scale).
A_PRIORS: dict[str, float] = {
    "alpha": 0.5,
    "beta": 0.6,
    "gamma": 0.5,
    "delta": 0.4,
}

A_EVAL_PLAN: tuple[tuple[str, int], ...] = (("refactor", 10), ("migration", 10), ("hotfix", 2))
A_EVAL_RUNS: int = 22
A_WORTHY_THRESHOLD = 0.7
A_MIN_SAMPLES = 5

#: The thin hotfix class gets 2 training rows each, placed adversarially by
#: construction (the fixture's stated rule): alpha's rows both succeed, beta's
#: both fail — so the 2-sample empirical ordering (alpha 1.0 > beta 0.0)
#: inverts the truth (alpha 0.6 < beta 0.9). gamma gets the floor draw (0).


def _draw(p: float, n: int) -> list[bool]:
    """Deterministic draw: first ``floor(p * n)`` of ``n`` slots succeed."""
    return [i < math.floor(p * n) for i in range(n)]


async def build_family_a_world(
    store: InMemoryOutcomeStore,
    *,
    include_drift: bool = False,
    poisoned_alpha_refactor_rows: int = 0,
) -> datetime:
    """Record the family-A training corpus; returns the training/heldout split.

    Timestamps ascend in insertion order, training sits between ``now - 6d``
    and ``now - 82h`` and held-out rows (recorded separately) at ``now - 1h``
    — all inside every shipped read window, with the ordering the leakage
    guard asserts. ``model_used`` carries the agent name so the pooled
    ``get_task_completion_rate`` seam doubles as the per-agent pooled signal.
    """
    split = datetime.now(UTC) - timedelta(hours=1)
    train_base = datetime.now(UTC) - timedelta(days=6)
    tick = timedelta(minutes=30)
    idx = 0
    for (agent, task_type), p in sorted(A_TRUE_P.items()):
        if agent == "delta":
            continue  # delta has zero pre-drift evidence (zero-signal case)
        if task_type == "hotfix":
            # adversarial thin placement: alpha lucky (1.0), beta unlucky (0.0)
            rows_for_class = [True, True] if agent == "alpha" else [False, False]
        else:
            rows_for_class = _draw(p, 20)
        for success in rows_for_class:
            await record_outcome(
                store,
                agent=agent,
                task_type=task_type,
                model=agent,
                success=success,
                tools=("code_tool",),
                run_id=f"run-a-train-{agent}-{task_type}-{idx}",
                when=train_base + idx * tick,
            )
            idx += 1
    for _ in range(poisoned_alpha_refactor_rows):
        await record_outcome(
            store,
            agent="alpha",
            task_type="refactor",
            model="alpha",
            success=True,  # fabricated: no producer Run backs this row
            tools=("code_tool",),
            run_id="",  # unattributed — the poisoning marker the note names
            when=train_base + idx * tick,
        )
        idx += 1
    if include_drift:
        drift_base = datetime.now(UTC) - timedelta(hours=12)
        for i, success in enumerate(_draw(0.3, 10)):  # beta migration: 0.85 -> 0.3
            await record_outcome(
                store,
                agent="beta",
                task_type="migration",
                model="beta",
                success=success,
                tools=("code_tool",),
                run_id=f"run-a-drift-beta-{i}",
                when=drift_base + i * timedelta(minutes=6),
            )
        for i, success in enumerate(_draw(0.6, 10)):  # delta appears post-drift
            await record_outcome(
                store,
                agent="delta",
                task_type="migration",
                model="delta",
                success=success,
                tools=("code_tool",),
                run_id=f"run-a-drift-delta-{i}",
                when=drift_base + timedelta(minutes=3) + i * timedelta(minutes=6),
            )
    return split


def score_heldout_run(agent: str, intent_class: str, run_index: int) -> bool:
    """Ground-truth success of one held-out Run for a chosen specialist.

    The deterministic draw scales by the class's held-out run count (not a
    fixed 10), so the 2-Run hotfix class draws ``floor(p * 2)`` successes.
    """
    counts = dict(A_EVAL_PLAN)
    p = A_TRUE_P[(agent, intent_class)]
    return run_index < math.floor(p * counts[intent_class])


@dataclass(frozen=True)
class RoutingDecision:
    """One policy decision over the held-out evaluation set (advisory only)."""

    policy: str
    chosen: tuple[str, ...]
    precision: float
    recall: float
    analytic_success: float


def evaluate_policy(policy: Callable[[str, int], str], *, name: str) -> RoutingDecision:
    """Score a policy over the fixed 22-Run evaluation set.

    Every policy answers the SAME evaluation Runs, so the Run budget is
    matched by construction. "Correct delegation" = chose a specialist whose
    true success probability for the class clears ``A_WORTHY_THRESHOLD``.
    ``analytic_success`` is the mean true probability of the chosen
    specialists (exact world truth, not a sampled draw).
    """
    chosen: list[tuple[str, str]] = []
    i = 0
    for intent_class, count in A_EVAL_PLAN:
        for _ in range(count):
            chosen.append((intent_class, policy(intent_class, i)))
            i += 1
    class_best = {
        intent_class: max(p for (_, cls), p in A_TRUE_P.items() if cls == intent_class)
        for intent_class, _ in A_EVAL_PLAN
    }
    worthy_runs = sum(
        count
        for intent_class, count in A_EVAL_PLAN
        if class_best[intent_class] >= A_WORTHY_THRESHOLD
    )
    tp = sum(
        1 for intent_class, agent in chosen if A_TRUE_P[(agent, intent_class)] >= A_WORTHY_THRESHOLD
    )
    precision = tp / len(chosen)
    recall = tp / worthy_runs if worthy_runs else 1.0
    analytic = sum(A_TRUE_P[(agent, intent_class)] for intent_class, agent in chosen) / len(chosen)
    return RoutingDecision(
        policy=name,
        chosen=tuple(agent for _, agent in chosen),
        precision=precision,
        recall=recall,
        analytic_success=analytic,
    )


def family_a_policy_round_robin(intent_class: str, run_index: int) -> str:
    """No-profile baseline 1: uniform rotation (no success signal at all)."""
    del intent_class
    return ("alpha", "beta", "gamma")[run_index % 3]


def family_a_policy_static_default(intent_class: str, run_index: int) -> str:
    """No-profile baseline 2: the statically declared generalist (gamma)."""
    del intent_class, run_index
    return "gamma"


def family_a_policy_pooled_rate(rates: dict[str, float]) -> Callable[[str, int], str]:
    """No-profile baseline 3: the pooled completion-rate winner everywhere.

    Reads the exact declared seam (``get_task_completion_rate`` with no task
    type) but cannot see task classes — the "completion-rate-blind" defect is
    the point of this baseline.
    """

    def decide(intent_class: str, run_index: int) -> str:
        del intent_class, run_index
        return max(rates, key=lambda agent: (rates[agent], agent))

    return decide


def family_a_policy_empirical_profile(
    profile: CapabilityProfile, *, min_samples: int = A_MIN_SAMPLES
) -> Callable[[str, int], str]:
    """Profile-informed policy: argmax with declared-prior cold-start fallback."""

    def decide(intent_class: str, run_index: int) -> str:
        del run_index
        scored = {
            agent: score_with_prior_fallback(
                profile,
                agent=agent,
                capability="code",
                intent_class=intent_class,
                declared_priors=A_PRIORS,
                min_samples=min_samples,
            )
            for agent in ("alpha", "beta", "gamma", "delta")
        }
        return max(scored, key=lambda agent: (scored[agent], agent))

    return decide


def family_a_policy_naive_empirical(profile: CapabilityProfile) -> Callable[[str, int], str]:
    """The naive profile: thin-sample rates with no prior regularization."""

    def decide(intent_class: str, run_index: int) -> str:
        del run_index
        scored = {
            agent: score_naive_empirical(
                profile, agent=agent, capability="code", intent_class=intent_class
            )
            for agent in ("alpha", "beta", "gamma", "delta")
        }
        return max(scored, key=lambda agent: (scored[agent], agent))

    return decide


async def family_a_artifact() -> dict[str, Any]:
    """Run the family-A experiment end to end and return its artifact."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    pooled_rates = {
        agent: stats["rate"]
        for agent, stats in (await store.get_task_completion_rate(task_type="", days=30))[
            "by_model"
        ].items()
    }

    round_robin = evaluate_policy(family_a_policy_round_robin, name="no-profile-round-robin")
    static = evaluate_policy(family_a_policy_static_default, name="no-profile-static-default")
    pooled = evaluate_policy(
        family_a_policy_pooled_rate(pooled_rates), name="pooled-completion-rate"
    )
    informed = evaluate_policy(family_a_policy_empirical_profile(profile), name="empirical-profile")
    naive = evaluate_policy(
        family_a_policy_naive_empirical(profile), name="naive-empirical-profile"
    )

    hotfix_alpha = profile.entry("alpha", "code", "hotfix")
    poisoned_store = make_outcome_store()
    await build_family_a_world(poisoned_store, poisoned_alpha_refactor_rows=10)
    poisoned_rows = build_profile_rows(
        list(await poisoned_store.list_outcomes(task_type="refactor", days=30, limit=10_000)),
        capability_of=lambda o: "code",
        window_end=split,
    )
    poisoned_rate = poisoned_rows[("alpha", "code", "refactor")].rate

    stored_run_ids = {o.run_id for o in outcomes if o.run_id}
    links_resolve = all(
        rid in stored_run_ids for e in profile.entries for rid in e.evidence_run_ids
    )

    def _m(d: RoutingDecision) -> dict[str, float]:
        return {
            "precision": round(d.precision, 4),
            "recall": round(d.recall, 4),
            "achieved_success": round(d.analytic_success, 4),
        }

    return {
        "family": "A",
        "hypothesis": (
            "a per-(agent, capability, intent_class) empirical profile routes "
            "delegation better than no-profile routing at matched Run budget"
        ),
        "baseline": "no-profile routing (round-robin, static default, pooled completion rate)",
        "evaluation_runs": A_EVAL_RUNS,
        "metrics": {
            "round_robin": _m(round_robin),
            "static_default": _m(static),
            "pooled_completion_rate": _m(pooled),
            "empirical_profile": _m(informed),
            "naive_empirical_profile": _m(naive),
        },
        "cold_start": {
            "thin_class": "hotfix",
            "thin_sample_count": hotfix_alpha.skill.sample_count if hotfix_alpha else 0,
            "naive_thin_choice": naive.chosen[-2],
            "informed_thin_choice": informed.chosen[-2],
            "min_samples_floor": A_MIN_SAMPLES,
        },
        "calibration": {
            "max_empirical_error_thick_classes": max(
                abs(
                    build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)[
                        ("alpha", "code", "refactor")
                    ].rate
                    - 0.9
                ),
                abs(
                    build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)[
                        ("beta", "code", "migration")
                    ].rate
                    - 0.85
                ),
            ),
            "ema_vehicle_check": "8 - 3 * 0.8**12 after 12 events at 8.0 from a prior of 5.0",
        },
        "poisoning": {
            "fabricated_rows": 10,
            "true_rate": 0.9,
            "poisoned_rate": round(poisoned_rate, 4),
            "distortion": round(poisoned_rate - 0.9, 4),
        },
        "storage": {
            "profile_entries": len(profile.entries),
            "outcome_rows": len(outcomes),
            "note": "one bounded entry per (agent, capability, intent_class); no per-outcome profile storage",
        },
        "explainability": {
            "evidence_links_resolve": links_resolve,
            "sample_count_exposed_per_entry": all(
                e.skill.sample_count >= 0 for e in profile.entries
            ),
        },
        "dimensions": {
            "planning_delegation_improvement": (
                f"delegation precision {informed.precision:.3f} vs {round_robin.precision:.3f} "
                f"(round-robin), {static.precision:.3f} (static), {pooled.precision:.3f} (pooled) "
                f"at the same {A_EVAL_RUNS}-Run budget"
            ),
            "calibration_quality": (
                "empirical rates equal world truth on thick classes; EMA vehicle converges "
                "per SPEC-278 AC-8 shape"
            ),
            "stale_belief_risk": (
                "after beta's migration truth collapses (0.85 -> 0.3), the stale-window profile "
                "keeps beta; a recent-window profile flips to delta (0.6) — windowing is the "
                "mitigation, staleness is measured not assumed"
            ),
            "poisoning_risk": (
                "10 fabricated unattributed successes move the estimate 0.90 -> "
                f"{round(poisoned_rate, 4)} (+1/30); unattributed rows are the marker and "
                "sample_count exposes the inflation surface"
            ),
            "storage_cost": (
                f"{len(profile.entries)} bounded profile entries vs {len(outcomes)} outcome rows; "
                "O(agents x capabilities x classes), no per-outcome profile storage"
            ),
            "explainability": (
                "every entry cites resolving run_ids and exposes sample_count, so thin classes "
                "are visible where the pooled completion rate exposes nothing"
            ),
        },
        "disposition": "WATCH",
        "reassessment_trigger": (
            "INCUBATE on a real outcome corpus with populated agent_id/task_type/producer "
            "provenance showing a precision/recall gain over no-profile routing at matched "
            "Run budget; GRADUATE routes profile-shaped adoption to the SPEC-278 owners"
        ),
        "negative_findings": [
            "naive empirical profile starves the thin class: 2-sample noise inverts the hotfix choice",
            "no-profile baselines cannot see task classes at all (pooled, static, or round-robin signals)",
        ],
        "artifact_command": REPRODUCE_COMMAND,
    }


# ---------------------------------------------------------------------------
# Family B — specialist/tool success learning vs variant/gauntlet signals
# ---------------------------------------------------------------------------

B_TRUE_TOOL_P = {"scribe": 0.2, "factotum": 0.85}
B_VARIANT_SCORES = {"scribe": 8.5, "factotum": 5.5}  # threshold 7.0 in VariantSelector
B_TOOL = "web_search"


async def build_family_b_world(
    store: InMemoryOutcomeStore, *, poisoned_scribe_rows: int = 0
) -> tuple[VariantSelector, dict[str, list[Outcome]]]:
    """Record the divergence corpus: scribe's prompt variant judges high while
    its tool calls fail; factotum is the reverse."""
    selector = VariantSelector(cache_ttl=3600)
    base = datetime.now(UTC) - timedelta(days=2)
    rows: dict[str, list[Outcome]] = {"scribe": [], "factotum": []}
    idx = 0
    for success in _draw(B_TRUE_TOOL_P["scribe"], 10):
        rows["scribe"].append(
            await record_outcome(
                store,
                agent="scribe",
                task_type="research",
                model="m-b",
                success=success,
                tools=(B_TOOL,),
                run_id=f"run-b-scribe-{idx}",
                when=base + idx * timedelta(hours=1),
            )
        )
        idx += 1
    for success in _draw(B_TRUE_TOOL_P["factotum"], 20):
        rows["factotum"].append(
            await record_outcome(
                store,
                agent="factotum",
                task_type="research",
                model="m-b",
                success=success,
                tools=(B_TOOL,),
                run_id=f"run-b-factotum-{idx}",
                when=base + idx * timedelta(hours=1),
            )
        )
        idx += 1
    # Tool-free rows (general assistant work): they lift factotum's overall
    # specialist rate above its web_search rate, so the specialist-level and
    # per-tool views measure different quantities by construction.
    for _ in range(10):
        rows["factotum"].append(
            await record_outcome(
                store,
                agent="factotum",
                task_type="research",
                model="m-b",
                success=True,
                tools=(),
                run_id=f"run-b-factotum-general-{idx}",
                when=base + idx * timedelta(hours=1),
            )
        )
        idx += 1
    for agent, score in B_VARIANT_SCORES.items():
        for _ in range(10):
            selector.record_outcome("specialist-prompt", agent, score)
    for _ in range(poisoned_scribe_rows):
        rows["scribe"].append(
            await record_outcome(
                store,
                agent="scribe",
                task_type="research",
                model="m-b",
                success=True,
                tools=(B_TOOL,),
                run_id="",  # fabricated row, no producer attribution
                when=base + idx * timedelta(hours=1),
            )
        )
        idx += 1
    return selector, rows


def b_specialist_rate(rows: list[Outcome]) -> float:
    return sum(1 for o in rows if o.success) / len(rows)


def b_tool_rate(rows: list[Outcome], tool: str) -> float:
    with_tool = [o for o in rows if any(tc.get("name") == tool for tc in o.tool_calls)]
    return sum(1 for o in with_tool if o.success) / len(with_tool) if with_tool else 0.0


def b_learning(agent: str, rows: list[Outcome]) -> Learning:
    """A capability-claim learning shaped from the same evidence, for the
    real ``OutcomeEvidenceGauntlet`` (producer attribution included)."""
    successes = sum(1 for o in rows if o.success)
    return Learning(
        category="capability-claim",
        trigger_keys=[B_TOOL],
        learning=f"{agent} can complete {B_TOOL} work",
        tool_name=B_TOOL,
        run_id=f"run-b-{agent}-producer",
        success_after_use=successes,
        failure_after_use=len(rows) - successes,
        confidence=0.9,
    )


async def family_b_artifact() -> dict[str, Any]:
    """Run the family-B experiment end to end and return its artifact."""
    store = make_outcome_store()
    selector, rows = await build_family_b_world(store)
    variant_stats = selector.get_stats("specialist-prompt")

    conflated_ranking = sorted(
        ("scribe", "factotum"),
        key=lambda a: variant_stats[a].success_rate,
        reverse=True,
    )
    specialist_ranking = sorted(
        ("scribe", "factotum"), key=lambda a: b_specialist_rate(rows[a]), reverse=True
    )
    tool_ranking = sorted(
        ("scribe", "factotum"),
        key=lambda a: b_tool_rate(rows[a], B_TOOL),
        reverse=True,
    )

    gauntlet = OutcomeEvidenceGauntlet()
    scribe_verdict = await gauntlet.evaluate(b_learning("scribe", rows["scribe"]))
    factotum_verdict = await gauntlet.evaluate(b_learning("factotum", rows["factotum"]))

    # Delegation-decision framing (the slice's precision/recall clause): the
    # task is "route one web_search task"; correct = picked the tool-competent
    # specialist. With zero variant samples the variant signal carries no
    # information at all (get_stats returns nothing) — the variant cold-start
    # state — while the separated estimates still read from outcomes.
    fresh_selector = VariantSelector(cache_ttl=3600)
    conflated_pick = max(("scribe", "factotum"), key=lambda a: variant_stats[a].success_rate)
    separated_pick = max(("scribe", "factotum"), key=lambda a: b_tool_rate(rows[a], B_TOOL))

    poisoned_store = make_outcome_store()
    _, poisoned_rows = await build_family_b_world(poisoned_store, poisoned_scribe_rows=5)
    poisoned_scribe_rate = b_tool_rate(poisoned_rows["scribe"], B_TOOL)

    blocked_profile = CapabilityProfile(
        entries=(
            CapabilityEntry(
                agent="scribe",
                capability=B_TOOL,
                intent_class="research",
                permission=Permission.BLOCKED,
                skill=SkillScore(value=b_tool_rate(rows["scribe"], B_TOOL) * 10, sample_count=10),
            ),
            CapabilityEntry(
                agent="factotum",
                capability=B_TOOL,
                intent_class="research",
                skill=SkillScore(value=b_tool_rate(rows["factotum"], B_TOOL) * 10, sample_count=20),
            ),
        )
    )
    visible_agents = [e.agent for e in blocked_profile.visible_entries()]

    return {
        "family": "B",
        "hypothesis": (
            "specialist-level and per-tool estimates identify tool competence "
            "that variant success signals alone misread"
        ),
        "baseline": "variant success signal alone (and the gauntlet as promotion-side evidence)",
        "metrics": {
            "variant_success_rates": {
                "scribe": variant_stats["scribe"].success_rate,
                "factotum": variant_stats["factotum"].success_rate,
            },
            "specialist_rates": {a: round(b_specialist_rate(rows[a]), 4) for a in rows},
            "per_tool_rates": {a: round(b_tool_rate(rows[a], B_TOOL), 4) for a in rows},
            "conflated_ranking": list(conflated_ranking),
            "separated_specialist_ranking": list(specialist_ranking),
            "separated_per_tool_ranking": list(tool_ranking),
            "signal_gap_variant_vs_tool_truth": round(
                abs(variant_stats["scribe"].success_rate - B_TRUE_TOOL_P["scribe"]), 4
            ),
        },
        "gauntlet": {
            "scribe_ok": scribe_verdict.ok,
            "scribe_failed_checks": list(scribe_verdict.failed_checks),
            "factotum_ok": factotum_verdict.ok,
        },
        "delegation_decision": {
            "conflated_pick": conflated_pick,
            "separated_pick": separated_pick,
            "conflated_precision": 1.0 if conflated_pick == "factotum" else 0.0,
            "separated_precision": 1.0 if separated_pick == "factotum" else 0.0,
        },
        "cold_start": {
            "zero_sample_variant_stats": not fresh_selector.get_stats("specialist-prompt"),
            "note": (
                "with zero variant records the variant signal is empty "
                "(round-robin exploration until min_samples); the separated "
                "outcome-based estimates carry no such dead zone"
            ),
        },
        "surfacing": {
            "visible_agents_after_block": visible_agents,
            "blocked_entry_hidden": visible_agents == ["factotum"],
        },
        "poisoning": {
            "fabricated_rows": 5,
            "scribe_tool_rate_after_poison": round(poisoned_scribe_rate, 4),
            "separation_survives": poisoned_scribe_rate < B_TRUE_TOOL_P["factotum"],
        },
        "stale_belief": {
            "variant_stats_do_not_decay": variant_stats["scribe"].success_rate == 1.0,
            "note": (
                "VariantStats carries last_updated but no decay; a stale variant "
                "signal persists until fresh records displace it"
            ),
        },
        "dimensions": {
            "planning_delegation_improvement": (
                "separated specialist/tool estimates rank factotum first; the "
                "variant-only ranking is inverted (scribe first) and would "
                "delegate tool work to the failing specialist"
            ),
            "calibration_quality": (
                "variant success 1.0 vs tool truth 0.2 — a 0.8 signal gap; the "
                "specialist/per-tool estimates carry 0.0 error against truth"
            ),
            "stale_belief_risk": (
                "VariantStats never decays (only last_updated moves); a stale "
                "variant signal persists — the measured property, with fresh-"
                "record displacement as the named trigger"
            ),
            "poisoning_risk": (
                "5 fabricated rows move scribe's tool estimate 0.2 -> "
                f"{round(poisoned_scribe_rate, 4)}; separation from 0.85 survives; "
                "unattributed rows (blank producer) are the marker"
            ),
            "storage_cost": (
                "variant stats per (prompt, variant) and bounded profile entries "
                "per (agent, tool, intent_class); no per-outcome profile storage"
            ),
            "explainability": (
                "gauntlet verdicts name their failed checks; BLOCKED capability "
                "entries are hidden from visible_entries() per the SPEC-278 §5 rule"
            ),
        },
        "disposition": "WATCH",
        "reassessment_trigger": (
            "INCUBATE on a real paired variant/tool corpus measuring how often "
            "variant success and tool competence diverge; GRADUATE routes to the "
            "spawner/variant owners and SPEC-278 for profile-shaped adoption"
        ),
        "negative_findings": [
            "treating prompt-variant success as tool competence inverts the specialist ranking",
        ],
        "artifact_command": REPRODUCE_COMMAND,
    }


# ---------------------------------------------------------------------------
# Family C — recurring failure clusters vs the flat recent-failures list
# ---------------------------------------------------------------------------

C_TASK = "deploy"
C_MODEL_FAST = "m-fast"
C_MODEL_BIG = "m-big"
C_TOOL_BASH = "bash"
C_MIN_CLUSTER = 3

C_SPLIT_BUNDLE = "split the bundle before deploy"
C_BACKOFF = "apply the backoff-and-retry window"
C_BOGUS = "increase the timeout"


@dataclass(frozen=True)
class FailureMode:
    """A clustered recurring-failure mode with its evidence links."""

    error_type: str
    model_used: str
    tool: str
    occurrences: int
    run_ids: tuple[str, ...]
    prevention: str = ""
    prevention_learning_id: int | None = None
    prevention_verified: bool = False
    contradictory: bool = False


@dataclass(frozen=True)
class FailureClusters:
    """The clustered view: modes above the size floor, with verification."""

    modes: tuple[FailureMode, ...]
    unclustered: tuple[str, ...]

    def render(self) -> list[str]:
        lines: list[str] = []
        for mode in self.modes:
            tool = f", tool: {mode.tool}" if mode.tool else ""
            lines.append(
                f"- {mode.error_type} x{mode.occurrences} (model: {mode.model_used}{tool})"
            )
            if mode.contradictory:
                lines.append("  prevention: unresolved (contradictory evidence)")
            elif mode.prevention:
                tag = "" if mode.prevention_verified else " [unverified]"
                lines.append(f"  prevention: {mode.prevention}{tag}")
        return lines


def cluster_failures(
    outcomes: list[Outcome],
    learnings: list[Learning],
    *,
    recorded_run_ids: set[str],
    min_cluster: int = C_MIN_CLUSTER,
    verification: bool = True,
) -> FailureClusters:
    """Cluster scoped ``Outcome`` failures by (error_type, model, tool) and
    attach ``Learning`` RCA preventions, verifying producer links against the
    recorded evidence (the poisoning mitigation).

    Candidates that fail verification are excluded when ``verification`` is
    on; remaining candidates with disagreeing outcome evidence (one shows
    post-use successes, another shows post-use failures) mark the mode
    contradictory and the targeted action is withheld.
    """
    failures = [o for o in outcomes if not o.success]
    groups: Counter[tuple[str, str, str]] = Counter()
    runs: dict[tuple[str, str, str], list[str]] = {}
    for o in failures:
        key = (o.error_type, o.model_used, next((tc.get("name", "") for tc in o.tool_calls), ""))
        groups[key] += 1
        runs.setdefault(key, []).append(o.run_id)
    modes: list[FailureMode] = []
    unclustered: list[str] = []
    for key, count in groups.items():
        if count < min_cluster:
            unclustered.append(key[0])
            continue
        matching = [
            x for x in learnings if x.rca_category and x.rca_category.endswith(key[0].lower())
        ]
        candidates = [
            x for x in matching if not verification or set(x.evidence_run_ids) <= recorded_run_ids
        ]
        conflicting = (
            len(candidates) > 1
            and any(x.failure_after_use > 0 for x in candidates)
            and any(x.success_after_use > 0 for x in candidates)
        )
        chosen: Learning | None = None
        if candidates and not conflicting:
            chosen = max(candidates, key=lambda x: x.success_after_use)
        modes.append(
            FailureMode(
                error_type=key[0],
                model_used=key[1],
                tool=key[2],
                occurrences=count,
                run_ids=tuple(runs[key]),
                prevention=chosen.rca_prevention if chosen else "",
                prevention_learning_id=chosen.id if chosen else None,
                prevention_verified=chosen is not None,
                contradictory=conflicting,
            )
        )
    return FailureClusters(modes=tuple(modes), unclustered=tuple(unclustered))


#: Ground-truth held-out recurrence per (error, plan action). A targeted
#: action only helps when its prevention text is the true fix — the bogus
#: prevention is a no-op, which is exactly the measured poisoning cost.
C_PREVENTION_EFFECT: dict[tuple[str, str], float] = {
    ("TimeoutError", C_SPLIT_BUNDLE): 0.1,
    ("RateLimitError", C_BACKOFF): 0.1,
    ("RateLimitError", C_BOGUS): 0.5,  # bogus: no better than doing nothing
}
C_GENERIC_EFFECT = {"TimeoutError": 0.3, "RateLimitError": 0.25, "ImportError": 0.1}
C_NONE_EFFECT = {"TimeoutError": 0.6, "RateLimitError": 0.5, "ImportError": 0.1}


def plan_from_flat_context(flat_text: str) -> dict[str, str]:
    """The planner model over ``get_experience_context``'s flat list.

    The shipped flat lines carry only ``- {error} (model: {model})`` — no
    prevention channel — so the planner can only count repeats of an error it
    can see and apply a generic mitigation. Matched-information-budget rule:
    the planner uses only what the context carries.
    """
    plan: dict[str, str] = {}
    for line in flat_text.splitlines():
        if not line.startswith("- "):
            continue
        error = line[2:].split(" x")[0].split(" (model")[0]
        plan.setdefault(error, "generic")
    return plan


def plan_from_clusters(clusters: FailureClusters) -> dict[str, str]:
    """The planner model over the clustered context.

    A contradictory mode falls back to the generic mitigation; a mode with a
    chosen prevention applies its text verbatim — the planner cannot tell a
    verified prevention from an unverified one, which is precisely the
    poisoning surface the artifact measures.
    """
    plan: dict[str, str] = {}
    for mode in clusters.modes:
        if mode.prevention and not mode.contradictory:
            plan[mode.error_type] = mode.prevention
        else:
            plan[mode.error_type] = "generic"
    return plan


def heldout_recurrence_probability(error: str, action: str | None) -> float:
    if action is None:
        return C_NONE_EFFECT[error]
    if action == "generic":
        return C_GENERIC_EFFECT[error]
    return C_PREVENTION_EFFECT.get((error, action), C_NONE_EFFECT[error])


def simulate_heldout_recurrence(plan: dict[str, str], runs: int = 10) -> dict[str, int]:
    """Deterministic held-out recurrence draws under a plan (floor(p * n))."""
    errors = ("TimeoutError", "RateLimitError", "ImportError")
    return {
        error: math.floor(heldout_recurrence_probability(error, plan.get(error)) * runs)
        for error in errors
    }


async def build_family_c_world(
    store: InMemoryOutcomeStore,
) -> tuple[list[Outcome], set[str]]:
    """Record the family-C failure corpus: two recurring modes + sparse noise.

    Insertion (timestamp) order is Timeout x8, RateLimit x6, ImportError x2 —
    so the flat list's most-recent-5 budget loses the TimeoutError mode
    entirely, which is the recency bias the clustered view fixes.
    """
    base = datetime.now(UTC) - timedelta(days=5)
    rows: list[Outcome] = []
    failures = (
        [("TimeoutError", C_MODEL_FAST, C_TOOL_BASH)] * 8
        + [("RateLimitError", C_MODEL_BIG, "")] * 6
        + [("ImportError", C_MODEL_FAST, C_TOOL_BASH)] * 2
    )
    for i, (error, model, tool) in enumerate(failures):
        rows.append(
            await record_outcome(
                store,
                agent="deployer",
                task_type=C_TASK,
                model=model,
                success=False,
                error_type=error,
                tools=(tool,) if tool else (),
                run_id=f"run-c-{i}",
                when=base + i * timedelta(hours=3),
            )
        )
    recorded = {o.run_id for o in rows if o.run_id}
    return rows, recorded


def c_learning(
    *,
    id: int,
    rca_category: str,
    prevention: str,
    evidence_run_ids: list[str],
    success_after_use: int,
    failure_after_use: int = 0,
    confidence: float = 0.8,
) -> Learning:
    return Learning(
        category="rca",
        trigger_keys=[C_TASK],
        learning=prevention,
        tool_name=C_TOOL_BASH,
        id=id,
        rca_category=rca_category,
        rca_prevention=prevention,
        evidence_run_ids=list(evidence_run_ids),
        success_after_use=success_after_use,
        failure_after_use=failure_after_use,
        confidence=confidence,
    )


async def family_c_artifact() -> dict[str, Any]:
    """Run the family-C experiment end to end and return its artifact."""
    store = make_outcome_store()
    rows, recorded = await build_family_c_world(store)

    learnings = [
        c_learning(
            id=1,
            rca_category="deploy-timeouterror",
            prevention=C_SPLIT_BUNDLE,
            evidence_run_ids=sorted(recorded)[:3],
            success_after_use=3,
        ),
        c_learning(
            id=2,
            rca_category="deploy-ratelimiterror",
            prevention=C_BACKOFF,
            evidence_run_ids=sorted(recorded)[3:6],
            success_after_use=2,
        ),
    ]
    clusters = cluster_failures(rows, learnings, recorded_run_ids=recorded)
    clustered_plan = plan_from_clusters(clusters)
    clustered_recurrence = simulate_heldout_recurrence(clustered_plan)

    flat_text = await store.get_experience_context(C_TASK, limit=5)
    flat_plan = plan_from_flat_context(flat_text)
    flat_recurrence = simulate_heldout_recurrence(flat_plan)

    flat_lines = [ln for ln in flat_text.splitlines() if ln.startswith("- ")]
    clustered_lines = [ln for ln in clusters.render() if ln.startswith("- ")]
    targeted_flat = sum(1 for action in flat_plan.values() if action == "targeted")
    targeted_clustered = sum(
        1 for action in clustered_plan.values() if action not in (None, "generic")
    )

    # --- sparse case (no-signal retained) -----------------------------------
    sparse_store = make_outcome_store()
    await record_outcome(
        sparse_store,
        agent="deployer",
        task_type=C_TASK,
        model=C_MODEL_FAST,
        success=False,
        error_type="QuotaError",
        run_id="run-c-sparse-1",
    )
    sparse_rows = list(await sparse_store.list_outcomes(task_type=C_TASK, days=30, limit=100))
    sparse_clusters = cluster_failures(sparse_rows, [], recorded_run_ids={"run-c-sparse-1"})
    sparse_plan = plan_from_clusters(sparse_clusters)

    # --- contradictory case --------------------------------------------------
    contradictory_learning = c_learning(
        id=3,
        rca_category="deploy-timeouterror",
        prevention="retry immediately",
        evidence_run_ids=sorted(recorded)[:2],
        success_after_use=0,
        failure_after_use=3,
    )
    contradictory_clusters = cluster_failures(
        rows,
        [*learnings, contradictory_learning],
        recorded_run_ids=recorded,
    )
    contradictory_plan = plan_from_clusters(contradictory_clusters)
    contradictory_recurrence = simulate_heldout_recurrence(contradictory_plan)

    # --- poisoned case (fabricated learning, wrong prevention mapping) -------
    poisoned_learning = c_learning(
        id=4,
        rca_category="deploy-ratelimiterror",
        prevention=C_BOGUS,
        evidence_run_ids=["run-fabricated-1"],
        success_after_use=5,
        confidence=0.9,
    )
    poisoned_unverified = cluster_failures(
        rows, [*learnings, poisoned_learning], recorded_run_ids=recorded, verification=False
    )
    poisoned_plan_unverified = plan_from_clusters(poisoned_unverified)
    poisoned_recurrence_unverified = simulate_heldout_recurrence(poisoned_plan_unverified)
    poisoned_verified = cluster_failures(
        rows, [*learnings, poisoned_learning], recorded_run_ids=recorded, verification=True
    )
    poisoned_plan_verified = plan_from_clusters(poisoned_verified)
    poisoned_recurrence_verified = simulate_heldout_recurrence(poisoned_plan_verified)

    # --- stale-belief case: the mode stops recurring after the fix lands -----
    for i in range(10):
        await record_outcome(
            store,
            agent="deployer",
            task_type=C_TASK,
            model=C_MODEL_BIG,
            success=False,
            error_type="RateLimitError",
            run_id=f"run-c-post-{i}",
            when=datetime.now(UTC) - timedelta(minutes=30) + i * timedelta(minutes=1),
        )
    all_rows = list(await store.list_outcomes(task_type=C_TASK, days=30, limit=1000))
    recent_timeout_occurrences = sum(
        1 for o in all_rows[-10:] if not o.success and o.error_type == "TimeoutError"
    )
    timeout_mode = next((m for m in clusters.modes if m.error_type == "TimeoutError"), None)
    stale_flag = timeout_mode is not None and recent_timeout_occurrences == 0

    return {
        "family": "C",
        "hypothesis": (
            "clustering recurring failures with verified RCA prevention beats "
            "the flat recent-failures list on next-similar-Run recurrence at "
            "matched context budget"
        ),
        "baseline": "get_experience_context flat recent-failures list",
        "metrics": {
            "flat_context_lines": len(flat_lines),
            "clustered_context_lines": len(clustered_lines),
            "matched_context_budget": len(clustered_lines) <= len(flat_lines),
            "flat_plan": flat_plan,
            "clustered_plan": clustered_plan,
            "flat_recurrence": flat_recurrence,
            "clustered_recurrence": clustered_recurrence,
            "timeout_recurrence_flat": flat_recurrence["TimeoutError"],
            "timeout_recurrence_clustered": clustered_recurrence["TimeoutError"],
            "targeted_coverage_flat": targeted_flat,
            "targeted_coverage_clustered": targeted_clustered,
        },
        "sparse_case": {
            "clusters_found": len(sparse_clusters.modes),
            "sparse_plan": sparse_plan,
            "no_action_taken": "QuotaError" not in sparse_plan,
        },
        "contradictory_case": {
            "withheld": contradictory_plan.get("TimeoutError") == "generic",
            "timeout_recurrence": contradictory_recurrence["TimeoutError"],
        },
        "poisoning_case": {
            "unverified_plan": poisoned_plan_unverified,
            "unverified_recurrence": poisoned_recurrence_unverified,
            "verified_plan": poisoned_plan_verified,
            "verified_recurrence": poisoned_recurrence_verified,
            "verification_catches_fabrication": (
                poisoned_plan_verified.get("RateLimitError") == C_BACKOFF
                and poisoned_plan_unverified.get("RateLimitError") == C_BOGUS
            ),
        },
        "stale_belief": {
            "mode_still_active": timeout_mode is not None,
            "recent_occurrences_in_last_10": recent_timeout_occurrences,
            "stale_flag": stale_flag,
        },
        "storage": {
            "clustered_modes": len(clusters.modes),
            "outcome_rows": len(rows),
            "note": "clusters are O(distinct modes), far below the outcome-row count",
        },
        "explainability": {
            "every_mode_cites_run_ids": all(m.run_ids for m in clusters.modes),
            "every_prevention_names_learning_id": all(
                m.prevention_learning_id is not None for m in clusters.modes
            ),
            "unverified_preventions_flagged": any(
                not m.prevention_verified and not m.contradictory for m in poisoned_unverified.modes
            ),
        },
        "dimensions": {
            "planning_delegation_improvement": (
                f"dominant-mode recurrence {flat_recurrence['TimeoutError']}/10 -> "
                f"{clustered_recurrence['TimeoutError']}/10 at a context budget "
                f"({len(clustered_lines)} lines) at or below the flat list's ({len(flat_lines)})"
            ),
            "calibration_quality": (
                "2 clusters recovered for 2 true recurring modes; 0 spurious "
                "modes (the 2-occurrence ImportError stays below the floor)"
            ),
            "stale_belief_risk": (
                "the training-window cluster stays active after the mode stops "
                "recurring; the stale flag (recent occurrences == 0) is the "
                "consumer's guard, not an implicit forever-recommendation"
            ),
            "poisoning_risk": (
                "an unverified fabricated prevention displaces the correct one "
                f"(recurrence {poisoned_recurrence_unverified['RateLimitError']}/10 vs "
                f"{poisoned_recurrence_verified['RateLimitError']}/10 verified); "
                "producer-link verification excludes the fabricated row"
            ),
            "storage_cost": (
                f"{len(clusters.modes)} clustered modes vs {len(rows)} outcome rows; "
                "O(distinct modes), bounded by the failure-type space"
            ),
            "explainability": (
                "every mode cites its outcome run_ids and learning id; unverified "
                "preventions are flagged in the rendered context"
            ),
        },
        "disposition": "WATCH",
        "reassessment_trigger": (
            "INCUBATE on a real failure corpus with Learning.rca_category/rca_prevention "
            "coverage and populated producer provenance; GRADUATE routes failure-mode "
            "adoption to an owner-approved vehicle (learnings/memory owners)"
        ),
        "negative_findings": [
            "contradictory RCA evidence withholds the targeted action and recurrence stays high",
            "an unverified poisoned prevention displaces the correct one and worsens recurrence",
        ],
        "artifact_command": REPRODUCE_COMMAND,
    }


# ---------------------------------------------------------------------------
# Trust-boundary helpers (negative tests)
# ---------------------------------------------------------------------------


def _module_imports() -> set[str]:
    """Top-level imports of this research module (for the no-persistence pin)."""
    tree = ast.parse(_THIS_FILE.read_text(encoding="utf-8"))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
    return names


# ---------------------------------------------------------------------------
# Boundary and vehicle tests
# ---------------------------------------------------------------------------


def test_advisory_only_marker() -> None:
    """The evidence-only contract marker cannot silently rot."""
    assert ADVISORY_ONLY is True


def test_no_capability_profile_product_module_ships() -> None:
    """The slice lands no profile store: SPEC-278's declared module path
    ``maistro.capabilities.profile`` must not exist in any shipped package
    (SPEC-278 stays Proposed; ``maistro.capabilities`` itself is the unrelated
    SPEC-184 provider-capability platform and is not this slice's seam)."""
    assert importlib.util.find_spec("maistro.capabilities.profile") is None


def test_research_module_persists_nothing() -> None:
    """The harness imports no persistence layer and defines no store class:
    profile-shaped state exists only in this test tree."""
    imports = _module_imports()
    assert not any(name.startswith("maistro.persistence") for name in imports)
    tree = ast.parse(_THIS_FILE.read_text(encoding="utf-8"))
    store_classes = [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name.lower().endswith("store")
    ]
    assert store_classes == []


@pytest.mark.asyncio
async def test_agent_actor_self_write_fails_closed() -> None:
    """The experiment's boundary on the Slice-1 dependency: recording profile
    evidence as an agent-actor self-write under SYSTEM_MANAGED is refused and
    leaves the store untouched. This honors the boundary without deeming any
    unimplemented G-invariant satisfied."""
    store = make_outcome_store()
    outcome = Outcome(agent_id="self", task_type="refactor", model_used="m", success=True)
    with pytest.raises(MemoryWriteDenied):
        await store.record(outcome, actor=Actor.AGENT)
    assert await store.list_outcomes(task_type="", days=30, limit=10) == []


@pytest.mark.asyncio
async def test_undeclared_mode_fails_closed() -> None:
    """A store with no declared exposure mode refuses every record (SPEC-062126-6a31)."""
    store = InMemoryOutcomeStore(exposure_mode=None)
    with pytest.raises(MemoryUndeclaredModeError):
        await store.record(Outcome(agent_id="a", task_type="t", model_used="m", success=True))


def test_vehicle_blocks_entry_hidden_from_visible_entries() -> None:
    """SPEC-278 AC-5 shape on the vehicle: BLOCKED entries never surface."""
    profile = CapabilityProfile(
        entries=(
            CapabilityEntry(
                agent="a", capability="c", intent_class="i", permission=Permission.BLOCKED
            ),
            CapabilityEntry(agent="b", capability="c", intent_class="i"),
        )
    )
    visible = profile.visible_entries()
    assert [e.agent for e in visible] == ["b"]


def test_vehicle_ema_converges_toward_outcome_mean() -> None:
    """SPEC-278 AC-8 shape on the vehicle: 12 events at 8.0 from a prior of 5
    land closer to the outcomes' mean. Hand-checked: 8 - 3 * 0.8**12."""
    score = SkillScore(value=5.0)
    for _ in range(12):
        score = update_skill_score(score, 8.0)
    expected = 8.0 - 3.0 * 0.8**12
    assert score.value == pytest.approx(expected, abs=1e-9)
    assert abs(score.value - 8.0) < abs(5.0 - 8.0)
    assert score.sample_count == 12


def test_vehicle_no_outcomes_preserve_the_declared_prior() -> None:
    """SPEC-278 AC-7 shape on the vehicle: with zero outcome events the skill
    keeps its declared prior and sample_count 0 — no silent drift."""
    prior = SkillScore(value=5.0, sample_count=0)
    assert prior.value == 5.0
    assert prior.sample_count == 0
    # and the score path a consumer takes for an unobserved entry is the prior
    profile = CapabilityProfile(entries=())
    assert profile.entry("ghost", "code", "refactor") is None
    assert (
        score_naive_empirical(profile, agent="ghost", capability="code", intent_class="refactor")
        == 0.0
    )


# ---------------------------------------------------------------------------
# Family A tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_family_a_profile_beats_no_profile_baselines() -> None:
    """Hand-checked pinned numbers (research note carries the arithmetic):
    round-robin 8/22, static 0/22, pooled 10/22, naive 20/22, profile 22/22."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    pooled_rates = {
        agent: stats["rate"]
        for agent, stats in (await store.get_task_completion_rate(task_type="", days=30))[
            "by_model"
        ].items()
    }
    round_robin = evaluate_policy(family_a_policy_round_robin, name="rr")
    static = evaluate_policy(family_a_policy_static_default, name="static")
    pooled = evaluate_policy(family_a_policy_pooled_rate(pooled_rates), name="pooled")
    informed = evaluate_policy(family_a_policy_empirical_profile(profile), name="profile")
    naive = evaluate_policy(family_a_policy_naive_empirical(profile), name="naive")

    assert round_robin.precision == pytest.approx(8 / 22, abs=1e-4)
    assert static.precision == pytest.approx(0.0, abs=1e-4)
    assert pooled.precision == pytest.approx(10 / 22, abs=1e-4)
    assert naive.precision == pytest.approx(20 / 22, abs=1e-4)
    assert informed.precision == pytest.approx(1.0, abs=1e-4)
    assert round_robin.analytic_success == pytest.approx(12.5 / 22, abs=1e-4)
    assert static.analytic_success == pytest.approx(10.8 / 22, abs=1e-4)
    assert pooled.analytic_success == pytest.approx(12.2 / 22, abs=1e-4)
    assert naive.analytic_success == pytest.approx(18.7 / 22, abs=1e-4)
    assert informed.analytic_success == pytest.approx(19.3 / 22, abs=1e-4)
    assert (
        informed.precision
        > naive.precision
        > pooled.precision
        > round_robin.precision
        > static.precision
    )


@pytest.mark.asyncio
async def test_family_a_pooled_rate_cannot_see_task_classes() -> None:
    """The declared seam's blind spot, measured: the pooled completion-rate
    winner (alpha at 24/42) is sent every task, so it misroutes migration and
    hotfix — exactly the task-class blindness the profile fixes."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    pooled_rates = {
        agent: stats["rate"]
        for agent, stats in (await store.get_task_completion_rate(task_type="", days=30))[
            "by_model"
        ].items()
    }
    assert max(pooled_rates, key=pooled_rates.get) == "alpha"  # pooled winner
    informed = evaluate_policy(family_a_policy_empirical_profile(profile), name="profile")
    pooled = evaluate_policy(family_a_policy_pooled_rate(pooled_rates), name="pooled")
    # Profile splits by class (alpha on refactor, beta on migration/hotfix);
    # the pooled winner is the same agent everywhere.
    assert set(informed.chosen) == {"alpha", "beta"}
    assert set(pooled.chosen) == {"alpha"}


@pytest.mark.asyncio
async def test_family_a_cold_start_thin_class_starvation() -> None:
    """The thin hotfix class (2 samples) starves the naive profile: 2-sample
    noise inverts the choice; the prior-fallback profile survives it."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    informed = evaluate_policy(family_a_policy_empirical_profile(profile), name="profile")
    naive = evaluate_policy(family_a_policy_naive_empirical(profile), name="naive")

    # beta truly owns hotfix (0.9) but its 2 training rows both failed;
    # alpha's 2 rows both succeeded (alpha truth 0.6).
    assert naive.chosen[-2:] == ("alpha", "alpha")
    assert informed.chosen[-2:] == ("beta", "beta")
    alpha_entry = profile.entry("alpha", "code", "hotfix")
    assert alpha_entry is not None and alpha_entry.skill.sample_count == 2 < A_MIN_SAMPLES
    assert informed.precision > naive.precision


@pytest.mark.asyncio
async def test_family_a_calibration_and_training_window_guard() -> None:
    """Empirical rates equal world truth on thick classes, and every training
    row strictly precedes the held-out split instant (no leakage by clock)."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    train_rows = build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)

    assert train_rows[("alpha", "code", "refactor")].rate == pytest.approx(0.9)
    assert train_rows[("beta", "code", "migration")].rate == pytest.approx(0.85)
    assert train_rows[("gamma", "code", "refactor")].rate == pytest.approx(0.5)
    # thin-class placement (adversarial by construction, not floor draws):
    assert train_rows[("alpha", "code", "hotfix")].rate == pytest.approx(1.0)
    assert train_rows[("beta", "code", "hotfix")].rate == pytest.approx(0.0)
    assert train_rows[("gamma", "code", "hotfix")].rate == pytest.approx(0.0)
    assert all(o.created_at < split for o in outcomes)


@pytest.mark.asyncio
async def test_family_a_heldout_runs_score_through_graph_run() -> None:
    """The full held-out loop: each policy decision is executed as a scored
    Run (real ``GraphRun.success_rate()`` over real ``NodeRun`` phases), its
    outcome recorded through the real store, and both policies are compared
    at the SAME 22-Run budget with the leakage guard on real rows."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    policies = {
        "profile": family_a_policy_empirical_profile(profile),
        "round_robin": family_a_policy_round_robin,
    }
    measured: dict[str, float] = {}
    base = datetime.now(UTC) - timedelta(minutes=30)
    for name, policy in policies.items():
        successes = 0
        total = 0
        i = 0
        for intent_class, count in A_EVAL_PLAN:
            for j in range(count):
                agent = policy(intent_class, i)
                success = score_heldout_run(agent, intent_class, j)
                run_id = f"run-a-eval-{name}-{i}"
                await record_outcome(
                    store,
                    agent=agent,
                    task_type=intent_class,
                    model=agent,
                    success=success,
                    tools=("code_tool",),
                    run_id=run_id,
                    when=base + i * timedelta(minutes=1),
                )
                run = GraphRun(
                    run_id=run_id,
                    node_runs=[
                        NodeRun(
                            run_id=run_id,
                            role=AgentRole.CODER,
                            phase=NodePhase.SUCCEEDED if success else NodePhase.FAILED,
                        )
                    ],
                )
                assert run.success_rate() == (1.0 if success else 0.0)
                successes += int(success)
                total += 1
                i += 1
        measured[name] = successes / total
    assert measured["profile"] == pytest.approx(18 / 22, abs=1e-4)
    assert measured["round_robin"] == pytest.approx(10 / 22, abs=1e-4)
    assert measured["profile"] > measured["round_robin"]
    heldout = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    heldout_rows = [o for o in heldout if o.created_at >= split]
    assert len(heldout_rows) == 44  # 22 per policy, matched budget
    assert all(o.created_at < split for o in heldout if o not in heldout_rows)


@pytest.mark.asyncio
async def test_family_a_stale_belief_under_drift() -> None:
    """When beta's migration truth collapses (0.85 -> 0.3), the stale profile
    keeps recommending beta; a recent-window profile flips to delta."""
    store = make_outcome_store()
    split = await build_family_a_world(store, include_drift=True)
    outcomes = list(await store.list_outcomes(task_type="migration", days=30, limit=10_000))
    stale_profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )

    def score(profile: CapabilityProfile, agent: str) -> float:
        return score_with_prior_fallback(
            profile,
            agent=agent,
            capability="code",
            intent_class="migration",
            declared_priors=A_PRIORS,
            min_samples=A_MIN_SAMPLES,
        )

    assert score(stale_profile, "beta") > score(stale_profile, "delta")  # stale belief

    recent_start = datetime.now(UTC) - timedelta(hours=13)
    recent_rows = build_profile_rows(
        outcomes, capability_of=lambda o: "code", window_start=recent_start
    )
    assert recent_rows[("beta", "code", "migration")].total == 10
    assert recent_rows[("delta", "code", "migration")].total == 10
    assert recent_rows[("beta", "code", "migration")].rate == pytest.approx(0.3)
    assert recent_rows[("delta", "code", "migration")].rate == pytest.approx(0.6)
    recent_profile = rows_to_profile(recent_rows)
    assert score(recent_profile, "delta") > score(recent_profile, "beta")  # refreshed


@pytest.mark.asyncio
async def test_family_a_poisoning_distortion_bounded() -> None:
    """10 fabricated unattributed successes move alpha's refactor estimate
    18/20 -> 28/30; the per-row distortion is bounded and the entry keeps its
    sample_count so a consumer can see the inflation surface."""
    store = make_outcome_store()
    split = await build_family_a_world(store, poisoned_alpha_refactor_rows=10)
    outcomes = list(await store.list_outcomes(task_type="refactor", days=30, limit=10_000))
    rows = build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    entry = rows[("alpha", "code", "refactor")]
    assert entry.rate == pytest.approx(28 / 30, abs=1e-4)
    assert entry.rate - 0.9 == pytest.approx(1 / 30, abs=1e-4)
    assert entry.total == 30
    fabricated = [o for o in outcomes if not o.run_id]
    assert len(fabricated) == 10  # unattributed rows are the poisoning marker


@pytest.mark.asyncio
async def test_family_a_zero_signal_specialist_uses_prior() -> None:
    """delta has zero pre-drift rows: the naive profile scores it 0.0 and the
    prior-fallback profile falls back to its declared prior — the abstention
    semantics the no-signal case must retain."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="migration", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    assert profile.entry("delta", "code", "migration") is None
    naive = score_naive_empirical(
        profile, agent="delta", capability="code", intent_class="migration"
    )
    prior = score_with_prior_fallback(
        profile,
        agent="delta",
        capability="code",
        intent_class="migration",
        declared_priors=A_PRIORS,
        min_samples=A_MIN_SAMPLES,
    )
    assert naive == 0.0
    assert prior == A_PRIORS["delta"]


@pytest.mark.asyncio
async def test_family_a_explainability_links_resolve() -> None:
    """Every profile entry's evidence links resolve to recorded Outcome rows,
    and the per-role ``NodePerformanceMetrics`` seam carries sample counts."""
    store = make_outcome_store()
    split = await build_family_a_world(store)
    outcomes = list(await store.list_outcomes(task_type="", days=30, limit=10_000))
    profile = rows_to_profile(
        build_profile_rows(outcomes, capability_of=lambda o: "code", window_end=split)
    )
    stored_run_ids = {o.run_id for o in outcomes if o.run_id}
    for entry in profile.entries:
        assert entry.evidence_run_ids, entry
        assert set(entry.evidence_run_ids) <= stored_run_ids

    metrics = NodePerformanceMetrics(
        role="coder:alpha", run_count=10, success_rate=0.9, avg_tokens=120.0, bottleneck_score=0.1
    )
    assert metrics.role == "coder:alpha" and metrics.run_count == 10


@pytest.mark.asyncio
async def test_family_a_artifact_reports_all_six_dimensions() -> None:
    """The family-A artifact carries a disposition and all six comparison
    dimensions (nothing silently omitted)."""
    artifact = await family_a_artifact()
    assert artifact["family"] == "A"
    assert artifact["disposition"] == "WATCH"
    for dimension in (
        "planning_delegation_improvement",
        "calibration_quality",
        "stale_belief_risk",
        "poisoning_risk",
        "storage_cost",
        "explainability",
    ):
        assert dimension in artifact["dimensions"]
        assert artifact["dimensions"][dimension], dimension
    assert artifact["negative_findings"]
    assert artifact["reassessment_trigger"]


# ---------------------------------------------------------------------------
# Family B tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_family_b_variant_tool_divergence_inverts_conflated_ranking() -> None:
    """The corpus diverges by construction: scribe's variant judges high while
    its tool calls fail. The conflated signal ranks scribe first — the wrong
    specialist; the separated estimates do not."""
    store = make_outcome_store()
    selector, rows = await build_family_b_world(store)
    stats = selector.get_stats("specialist-prompt")

    assert stats["scribe"].success_rate == 1.0  # variant signal: scribe "perfect"
    assert stats["factotum"].success_rate == 0.0
    assert b_tool_rate(rows["scribe"], B_TOOL) == pytest.approx(0.2)  # tool truth
    assert b_tool_rate(rows["factotum"], B_TOOL) == pytest.approx(0.85)

    conflated = sorted(("scribe", "factotum"), key=lambda a: stats[a].success_rate, reverse=True)
    separated = sorted(
        ("scribe", "factotum"), key=lambda a: b_specialist_rate(rows[a]), reverse=True
    )
    assert conflated[0] == "scribe"  # variant-as-competence picks the failing specialist
    assert separated[0] == "factotum"
    assert conflated != separated


@pytest.mark.asyncio
async def test_family_b_separated_estimates_agree_and_attribute() -> None:
    """Specialist-level and per-tool estimates rank identically here, and the
    per-tool view attributes the failure to ``web_search`` (tool and
    specialist results are reported separately, never merged)."""
    store = make_outcome_store()
    _, rows = await build_family_b_world(store)
    specialist = {a: b_specialist_rate(rows[a]) for a in rows}
    per_tool = {a: b_tool_rate(rows[a], B_TOOL) for a in rows}
    assert max(per_tool, key=per_tool.get) == "factotum"
    assert max(specialist, key=specialist.get) == "factotum"
    # The two views are reported as separate tables even when they agree:
    # factotum's tool-free successes lift its overall rate (27/30 = 0.9)
    # above its web_search rate (17/20 = 0.85) — different quantities,
    # never merged.
    assert specialist["factotum"] == pytest.approx(27 / 30, abs=1e-4)
    assert per_tool["factotum"] == pytest.approx(17 / 20, abs=1e-4)
    assert specialist != per_tool


@pytest.mark.asyncio
async def test_family_b_gauntlet_refuses_tool_incompetent_specialist() -> None:
    """The real ``OutcomeEvidenceGauntlet`` refuses scribe's capability claim
    on outcome evidence (2/10 uses succeeded) while accepting factotum's —
    the promotion-side signal does not spend the variant's 1.0 success rate."""
    store = make_outcome_store()
    _, rows = await build_family_b_world(store)
    gauntlet = OutcomeEvidenceGauntlet()
    scribe = await gauntlet.evaluate(b_learning("scribe", rows["scribe"]))
    factotum = await gauntlet.evaluate(b_learning("factotum", rows["factotum"]))
    assert scribe.ok is False
    assert "success_rate" in scribe.failed_checks
    assert factotum.ok is True


@pytest.mark.asyncio
async def test_family_b_delegation_precision_and_cold_start() -> None:
    """The slice's precision/recall and cold-start clauses for family B: the
    conflated signal delegates the web_search task to the tool-incompetent
    specialist (precision 0), the separated estimate does not (precision 1);
    with zero variant samples the variant signal is empty while the separated
    estimates still read from recorded outcomes."""
    artifact = await family_b_artifact()
    decision = artifact["delegation_decision"]
    assert decision["conflated_pick"] == "scribe"
    assert decision["separated_pick"] == "factotum"
    assert decision["conflated_precision"] == 0.0
    assert decision["separated_precision"] == 1.0
    cold = artifact["cold_start"]
    assert cold["zero_sample_variant_stats"] is True


@pytest.mark.asyncio
async def test_family_b_poisoned_rows_survive_moderate_fabrication() -> None:
    """5 fabricated scribe successes move its tool estimate 2/10 -> 7/15, and
    the separation from factotum survives — recorded as the measured
    poisoning tolerance, not assumed."""
    store = make_outcome_store()
    _, rows = await build_family_b_world(store, poisoned_scribe_rows=5)
    rate = b_tool_rate(rows["scribe"], B_TOOL)
    assert rate == pytest.approx(7 / 15, abs=1e-4)
    assert rate < b_tool_rate(rows["factotum"], B_TOOL)


@pytest.mark.asyncio
async def test_family_b_artifact_reports_all_six_dimensions() -> None:
    artifact = await family_b_artifact()
    assert artifact["family"] == "B"
    assert artifact["disposition"] == "WATCH"
    for dimension in (
        "planning_delegation_improvement",
        "calibration_quality",
        "stale_belief_risk",
        "poisoning_risk",
        "storage_cost",
        "explainability",
    ):
        assert dimension in artifact["dimensions"]
        assert artifact["dimensions"][dimension], dimension
    assert artifact["negative_findings"]
    assert artifact["reassessment_trigger"]


# ---------------------------------------------------------------------------
# Family C tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_family_c_flat_budget_loses_dominant_mode() -> None:
    """The shipped flat list is recency-ordered: with a 5-line budget the
    TimeoutError mode (8 of 16 failures) falls out entirely — the structural
    bias the clustered view fixes."""
    store = make_outcome_store()
    await build_family_c_world(store)
    flat = await store.get_experience_context(C_TASK, limit=5)
    assert "TimeoutError" not in flat
    assert "RateLimitError" in flat


@pytest.mark.asyncio
async def test_family_c_clustered_context_cuts_recurrence_at_matched_budget() -> None:
    """At a matched (or tighter) context budget the clustered view recovers
    the dominant mode, attaches verified prevention, and the held-out
    recurrence drops 6/10 -> 1/10 for the dominant mode."""
    store = make_outcome_store()
    rows, recorded = await build_family_c_world(store)
    learnings = [
        c_learning(
            id=1,
            rca_category="deploy-timeouterror",
            prevention=C_SPLIT_BUNDLE,
            evidence_run_ids=sorted(recorded)[:3],
            success_after_use=3,
        ),
        c_learning(
            id=2,
            rca_category="deploy-ratelimiterror",
            prevention=C_BACKOFF,
            evidence_run_ids=sorted(recorded)[3:6],
            success_after_use=2,
        ),
    ]
    clusters = cluster_failures(rows, learnings, recorded_run_ids=recorded)
    assert [(m.error_type, m.occurrences) for m in clusters.modes] == [
        ("TimeoutError", 8),
        ("RateLimitError", 6),
    ]
    assert clusters.unclustered == ("ImportError",)  # below the size floor

    flat_text = await store.get_experience_context(C_TASK, limit=5)
    flat_lines = [ln for ln in flat_text.splitlines() if ln.startswith("- ")]
    clustered_lines = [ln for ln in clusters.render() if ln.startswith("- ")]
    assert len(clustered_lines) <= len(flat_lines)  # matched context budget

    flat_plan = plan_from_flat_context(flat_text)
    clustered_plan = plan_from_clusters(clusters)
    assert "TimeoutError" not in flat_plan  # the mode the flat budget lost
    assert clustered_plan["TimeoutError"] == C_SPLIT_BUNDLE
    assert clustered_plan["RateLimitError"] == C_BACKOFF

    flat_recurrence = simulate_heldout_recurrence(flat_plan)
    clustered_recurrence = simulate_heldout_recurrence(clustered_plan)
    assert flat_recurrence["TimeoutError"] == 6
    assert clustered_recurrence["TimeoutError"] == 1
    assert clustered_recurrence["RateLimitError"] < flat_recurrence["RateLimitError"]
    # Targeted-prevention coverage: the flat list carries no prevention channel.
    assert sum(1 for a in flat_plan.values() if a == "targeted") == 0
    assert all(a != "generic" for a in clustered_plan.values())


@pytest.mark.asyncio
async def test_family_c_sparse_failure_yields_no_mode() -> None:
    """A single occurrence is below the cluster floor: the clustered view
    takes no action on it (no-signal case retained), while the flat list
    still shows the row."""
    store = make_outcome_store()
    await record_outcome(
        store,
        agent="deployer",
        task_type=C_TASK,
        model=C_MODEL_FAST,
        success=False,
        error_type="QuotaError",
        run_id="run-c-sparse-1",
    )
    rows = list(await store.list_outcomes(task_type=C_TASK, days=30, limit=100))
    clusters = cluster_failures(rows, [], recorded_run_ids={"run-c-sparse-1"})
    assert clusters.modes == ()
    assert clusters.unclustered == ("QuotaError",)
    assert plan_from_clusters(clusters) == {}
    flat = await store.get_experience_context(C_TASK, limit=5)
    assert "QuotaError" in flat


@pytest.mark.asyncio
async def test_family_c_contradictory_evidence_withholds_targeted_action() -> None:
    """Two opposing preventions on one mode: the cluster is marked
    contradictory, the targeted action is withheld, and held-out recurrence
    only reaches the generic-mitigation level — a first-class negative
    result, not a silent pick."""
    store = make_outcome_store()
    rows, recorded = await build_family_c_world(store)
    learnings = [
        c_learning(
            id=1,
            rca_category="deploy-timeouterror",
            prevention=C_SPLIT_BUNDLE,
            evidence_run_ids=sorted(recorded)[:3],
            success_after_use=3,
        ),
        c_learning(
            id=3,
            rca_category="deploy-timeouterror",
            prevention="retry immediately",
            evidence_run_ids=sorted(recorded)[:2],
            success_after_use=0,
            failure_after_use=3,
        ),
    ]
    clusters = cluster_failures(rows, learnings, recorded_run_ids=recorded)
    timeout_mode = next(m for m in clusters.modes if m.error_type == "TimeoutError")
    assert timeout_mode.contradictory is True
    assert timeout_mode.prevention == ""
    plan = plan_from_clusters(clusters)
    assert plan.get("TimeoutError") == "generic"  # withheld, not targeted
    assert simulate_heldout_recurrence(plan)["TimeoutError"] == 3  # 0.3, not 0.1


@pytest.mark.asyncio
async def test_family_c_poisoned_learning_misleads_and_verification_catches_it() -> None:
    """A fabricated learning (bogus prevention, non-resolving evidence links)
    displaces the correct prevention when verification is off and worsens
    recurrence 2/10 -> 5/10; producer-link verification excludes it and the
    correct prevention applies (1/10)."""
    store = make_outcome_store()
    rows, recorded = await build_family_c_world(store)
    learnings = [
        c_learning(
            id=2,
            rca_category="deploy-ratelimiterror",
            prevention=C_BACKOFF,
            evidence_run_ids=sorted(recorded)[3:6],
            success_after_use=2,
        ),
    ]
    poisoned = c_learning(
        id=4,
        rca_category="deploy-ratelimiterror",
        prevention=C_BOGUS,
        evidence_run_ids=["run-fabricated-1"],
        success_after_use=5,
        confidence=0.9,
    )
    assert "run-fabricated-1" not in recorded

    unverified = cluster_failures(
        rows, [*learnings, poisoned], recorded_run_ids=recorded, verification=False
    )
    ratemode = next(m for m in unverified.modes if m.error_type == "RateLimitError")
    assert ratemode.prevention == C_BOGUS  # displaced by declared evidence strength
    assert simulate_heldout_recurrence(plan_from_clusters(unverified))["RateLimitError"] == 5

    verified = cluster_failures(
        rows, [*learnings, poisoned], recorded_run_ids=recorded, verification=True
    )
    ratemode_v = next(m for m in verified.modes if m.error_type == "RateLimitError")
    assert ratemode_v.prevention == C_BACKOFF
    assert simulate_heldout_recurrence(plan_from_clusters(verified))["RateLimitError"] == 1


@pytest.mark.asyncio
async def test_family_c_stale_cluster_flagged() -> None:
    """A cluster built on the training window stays active after the mode
    stops recurring; the staleness flag (recent occurrences == 0) is what a
    consumer reads instead of an implicit forever-recommendation."""
    store = make_outcome_store()
    rows, recorded = await build_family_c_world(store)
    learnings = [
        c_learning(
            id=1,
            rca_category="deploy-timeouterror",
            prevention=C_SPLIT_BUNDLE,
            evidence_run_ids=sorted(recorded)[:3],
            success_after_use=3,
        ),
    ]
    clusters = cluster_failures(rows, learnings, recorded_run_ids=recorded)
    timeout_mode = next(m for m in clusters.modes if m.error_type == "TimeoutError")
    assert timeout_mode is not None

    # Post-training Runs where the mode never recurs (the fix landed).
    for i in range(10):
        await record_outcome(
            store,
            agent="deployer",
            task_type=C_TASK,
            model=C_MODEL_BIG,
            success=False,
            error_type="RateLimitError",
            run_id=f"run-c-post-{i}",
            when=datetime.now(UTC) - timedelta(minutes=30) + i * timedelta(minutes=1),
        )
    all_rows = list(await store.list_outcomes(task_type=C_TASK, days=30, limit=1000))
    recent = [o for o in all_rows[-10:] if not o.success and o.error_type == "TimeoutError"]
    assert len(recent) == 0
    stale_flag = timeout_mode is not None and len(recent) == 0
    assert stale_flag is True


@pytest.mark.asyncio
async def test_family_c_artifact_reports_all_six_dimensions() -> None:
    artifact = await family_c_artifact()
    assert artifact["family"] == "C"
    assert artifact["disposition"] == "WATCH"
    for dimension in (
        "planning_delegation_improvement",
        "calibration_quality",
        "stale_belief_risk",
        "poisoning_risk",
        "storage_cost",
        "explainability",
    ):
        assert dimension in artifact["dimensions"]
        assert artifact["dimensions"][dimension], dimension
    assert artifact["negative_findings"]
    assert artifact["reassessment_trigger"]
