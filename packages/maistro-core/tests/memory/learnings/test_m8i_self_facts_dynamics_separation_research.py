"""M8-I research harness — self-fact decay/contradiction dynamics transfer and store-identity separation.

Issue #2991 (slice ``self-facts-dynamics-separation`` of epic #908, initiative
#879). Families under study: **F** (self-model decay and contradiction
handling) and **H** (separating self-model facts from Persona and Workspace
memory). The slice's two questions:

- **F:** are the shipped learnings lifecycle's confidence + decay parameters
  (`maistro.memory.learnings.lifecycle`, SPEC-283 — reinforcement, hourly
  decay with floor and retirement, contradiction records with unresolved-pair
  review, supersession, consolidation) transferable from institutional
  knowledge to self-fact-shaped records, or do self-facts need their own?
- **H:** does a persistent self-model earn its own store identity beside
  Persona / user model / learnings, or should its facts be modeled as a
  scope/kind inside the existing memory substrate (ADR-080 tiers) so
  ownership stays in one place?

This module is a RESEARCH ARTIFACT, not product code. Unlike the M8-C4
harness (which replicated canonical shapes because it imports no maistro
module), this experiment drives the shipped engine directly — every number
below is the actual behavior of `InMemoryLearningLifecycle` +
`InMemoryLearningStore` on self-fact-shaped fixtures, re-runnable against
`packages/maistro-core/src` with no services (the slice's reproducibility
contract).

What the numbers are and are not:

- Every confidence value is hand-checkable arithmetic over the shipped
  constants (`DEFAULT_CONFIDENCE = 0.5`, `REINFORCE_DELTA`/`CONTRADICT_DELTA
  = 0.05`, `decay_per_hour = 0.01`, `decay_floor = 0.1`) under a deterministic
  injected clock. They validate that the *machinery* transfers; they are NOT
  evidence about how real agent self-facts would behave, because no real
  self-fact corpus exists at this head.
- The verdict the fixtures CAN carry is structural: the engine transfers
  without a second dynamics engine, and the parameters are constructor
  arguments (`decay_per_hour`, `decay_floor`, `retire_below`), so a
  self-fact-shaped caller can choose its own without forking anything.
- The separation pins (families H) are executed against the shipped stores —
  Persona, user model, and the one scope rule compiled twice
  (`maistro.persistence.learning_scope`: `matches_learning_scope` in Python,
  `learning_scope_predicate` in SQL) — proving a self-fact as a scope/kind
  inside the existing substrate needs zero new filter or dynamics code.

The experiment record, ownership comparison, decision, and terminal
disposition live in ``docs/research/908-self-facts-dynamics-separation.md``.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from maistro.memory.exposure import (
    Actor,
    MemoryExposureMode,
    MemoryUndeclaredModeError,
    MemoryWriteDenied,
)
from maistro.memory.learnings.lifecycle import (
    DEFAULT_CONFIDENCE,
    EvidenceLink,
    InMemoryLearningLifecycle,
    LearningEvidenceKind,
)
from maistro.memory.learnings.store import InMemoryLearningStore
from maistro.memory.types import EpisodicMemory, Learning, MemoryScope, MemoryTier
from maistro.memory.user_model import (
    CrossUserPromotionError,
    InMemoryUserModelStore,
    promote_evidence,
)
from maistro.persistence.learning_scope import (
    learning_scope_predicate,
    matches_learning_scope,
)
from maistro.personas.model import Persona
from maistro.personas.store import InMemoryPersonaStore, WorkspacePersonaAlreadyExists
from maistro.security.sentinel.audit import InMemoryAuditLog

# The assertions below pin shipped-engine behavior observed through
# self-fact-shaped fixtures: they are the transfer evidence slice #2991
# reports, not new contract surface.
pytestmark = pytest.mark.contract("behavioral")

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
ORG_A = "org-a"
ORG_B = "org-b"
AGENT = "agent-1"

#: Shipped institutional-knowledge parameters, named once so the hand
#: arithmetic in the comments stays checkable against the constants.
INSTITUTIONAL_DECAY_PER_HOUR = 0.01
INSTITUTIONAL_FLOOR = 0.1


@dataclass
class _Clock:
    """Deterministic clock for the decay arithmetic (same pattern as the
    SPEC-283 suite)."""

    now: datetime = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now = self.now + timedelta(**kwargs)
        return self.now


def self_fact(
    text: str,
    keys: list[str],
    *,
    tool: str,
    org: str = ORG_A,
    agent: str | None = AGENT,
) -> Learning:
    """A self-fact-shaped fixture: an agent-attributed claim about the agent itself.

    The shape IS the ownership decision's row shape (decision recorded in the
    research note): a `Learning` row that always carries ``agent_id`` (never
    the shared pool), ``scope=AGENT``, and a self-model ``category``
    discriminator. It rides the shipped substrate unchanged.
    """
    if not agent:
        raise ValueError(
            "a self-fact is agent-attributed by construction; the shared pool is not a self-fact"
        )
    return Learning(
        category="self-model",
        tool_name=tool,
        trigger_keys=keys,
        learning=text,
        org_id=org,
        agent_id=agent,
        scope=MemoryScope.AGENT,
    )


@dataclass
class Harness:
    """The shipped engine, driven as-is — no subclass, no wrapper."""

    lifecycle: InMemoryLearningLifecycle
    store: InMemoryLearningStore
    clock: _Clock

    async def observe(self, fact: Learning) -> int:
        return await self.lifecycle.observe(fact)

    def link(self, run: str) -> EvidenceLink:
        return EvidenceLink(run_id=run, node_run_id="node-1", attempt_id="attempt-1")


def harness(
    *,
    decay_per_hour: float = INSTITUTIONAL_DECAY_PER_HOUR,
    decay_floor: float = INSTITUTIONAL_FLOOR,
    retire_below: float | None = None,
) -> Harness:
    """The shipped institutional-knowledge parameters by default: the transfer
    experiment runs self-facts through exactly the dynamics institutional
    knowledge ships with, then asks whether the result is sane for self-facts."""
    store = InMemoryLearningStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
    clock = _Clock()
    lifecycle = InMemoryLearningLifecycle(
        store,
        decay_per_hour=decay_per_hour,
        decay_floor=decay_floor,
        retire_below=retire_below,
        clock=clock,
    )
    return Harness(lifecycle=lifecycle, store=store, clock=clock)


# ---------------------------------------------------------------------------
# Family F, arm A — decay transfer
# ---------------------------------------------------------------------------


async def test_self_fact_decay_uses_the_shipped_institutional_parameters() -> None:
    """A self-fact decays under the institutional parameters, linearly, to the floor.

    Hand arithmetic (decay_per_hour=0.01, floor=0.1): standing 0.5 at T0;
    +10h silence → 0.5 - 0.10 = 0.40; +40h total silence → 0.5 - 0.40 = 0.10,
    exactly the floor; a sweep at the same instant charges nothing.
    """
    h = harness()
    lid = await h.observe(
        self_fact("I complete bulk refactors without truncation", ["bulk"], tool="self-capability")
    )

    h.clock.advance(hours=10)
    sweep = await h.lifecycle.decay()
    assert (sweep.scanned, sweep.decayed) == (1, 1)
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.40, abs=1e-9)

    h.clock.advance(hours=30)
    sweep = await h.lifecycle.decay()
    assert sweep.decayed == 1
    standing = await h.lifecycle.standing(lid)
    # 0.5 - 0.01*40 = 0.10 → held at the floor, never below it.
    assert standing.confidence == pytest.approx(INSTITUTIONAL_FLOOR, abs=1e-9)

    # Repeated sweeps never double-charge the same silent hours.
    sweep = await h.lifecycle.decay()
    assert (sweep.scanned, sweep.decayed) == (1, 0)
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(
        INSTITUTIONAL_FLOOR, abs=1e-9
    )

    decayed = [
        e for e in await h.lifecycle.evidence_for(lid) if e.kind is LearningEvidenceKind.DECAYED
    ]
    assert len(decayed) == 2
    assert "silent for 10.00h" in decayed[0].note
    # Decay evidence carries no Run link: staleness is system-observed, not
    # Run-proven (CREATED/DECAYED/RETIRED are the kinds that may stand without one).
    assert not decayed[0].link.resolved()


async def test_decay_retirement_leaves_the_row_with_evidence_not_deletion() -> None:
    """Crossing retire_below retires the self-fact with evidence — never deletion.

    Hand arithmetic (retire_below=0.25): +30h silence → 0.5 - 0.30 = 0.20 ≤ 0.25
    → retired. The row stays in the store; the sweep stops charging a retired row.
    """
    h = harness(retire_below=0.25)
    lid = await h.observe(
        self_fact(
            "I prefer the PostgreSQL harness for durability work", ["pg"], tool="self-preference"
        )
    )

    h.clock.advance(hours=30)
    sweep = await h.lifecycle.decay()
    assert (sweep.scanned, sweep.decayed, sweep.retired) == (1, 1, 1)

    fact = await h.lifecycle.current(lid)
    assert fact.status == "retired"
    # Retirement is a status flip with an evidence trail, not a delete:
    # `list_all` keeps seeing every self-fact the agent ever held.
    assert [lr.id for lr in await h.store.list_all()] == [lid]
    kinds = [e.kind for e in await h.lifecycle.evidence_for(lid)]
    assert kinds[-1] is LearningEvidenceKind.RETIRED
    assert "decayed to 0.20" in (await h.lifecycle.evidence_for(lid))[-1].note

    # A retired self-fact is out of the decay set (and out of retrieval:
    # the query matches the row's trigger key, so only the status filter
    # can exclude it).
    h.clock.advance(hours=24)
    sweep = await h.lifecycle.decay()
    assert (sweep.scanned, sweep.decayed) == (0, 0)
    retrieval = await h.lifecycle.find_relevant("pg harness", org_id=ORG_A, agent_id=AGENT)
    assert retrieval.learnings == []


async def test_one_reinforcement_does_not_carry_a_self_fact_through_a_silent_day() -> None:
    """The stale-belief measurement: institutional decay floor-floors a reinforced
    self-fact after one further silent day.

    Hand arithmetic: observe 0.5 at T0; +24h sweep → 0.5 - 0.24 = 0.26;
    reinforce → 0.26 + 0.05 = 0.31 (clock restarts at the touch); +24h sweep
    → 0.31 - 0.24 = 0.07 → held at the 0.1 floor. One reinforcement per day
    does NOT sustain a self-fact across silent days under the institutional
    parameters — the concrete stale-belief finding recorded in the note.
    """
    h = harness()
    lid = await h.observe(
        self_fact("I am slower on bulk edits than targeted edits", ["bulk"], tool="self-capability")
    )

    h.clock.advance(hours=24)
    await h.lifecycle.decay()
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.26, abs=1e-9)

    await h.lifecycle.reinforce([lid], link=h.link("run-11"))
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.31, abs=1e-9)

    h.clock.advance(hours=24)
    await h.lifecycle.decay()
    standing = await h.lifecycle.standing(lid)
    assert standing.confidence == pytest.approx(INSTITUTIONAL_FLOOR, abs=1e-9)
    kinds = [e.kind for e in await h.lifecycle.evidence_for(lid)]
    assert kinds == [
        LearningEvidenceKind.CREATED,
        LearningEvidenceKind.DECAYED,
        LearningEvidenceKind.REINFORCED,
        LearningEvidenceKind.DECAYED,
    ]


async def test_reinforcement_restarts_the_decay_clock_and_never_double_charges() -> None:
    """A reinforced self-fact restarts its decay clock; sweeps never double-charge.

    Hand arithmetic: +5h sweep → 0.5 - 0.05 = 0.45; reinforce → 0.50 with the
    clock anchored at the touch; a sweep at the same instant charges 0; +5h
    later → 0.50 - 0.05 = 0.45.
    """
    h = harness()
    lid = await h.observe(
        self_fact(
            "I handle long context without dropping the tail", ["context"], tool="self-capability"
        )
    )

    h.clock.advance(hours=5)
    await h.lifecycle.decay()
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.45, abs=1e-9)

    await h.lifecycle.reinforce([lid], link=h.link("run-12"))
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.50, abs=1e-9)

    sweep = await h.lifecycle.decay()
    assert sweep.decayed == 0
    h.clock.advance(hours=5)
    await h.lifecycle.decay()
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(0.45, abs=1e-9)


# ---------------------------------------------------------------------------
# Family F, arm B — contradiction transfer
# ---------------------------------------------------------------------------


async def test_contradiction_lowers_both_sides_and_registers_one_unresolved_pair() -> None:
    """Two contradictory self-facts both lose confidence; no winner is picked.

    Hand arithmetic: both sides start at 0.5, contradiction subtracts the
    shipped weaken delta → 0.45 each. The pair is flagged for review and both
    sides stay active and retrievable while unresolved (ADR-080 part B).
    """
    h = harness()
    a = await h.observe(
        self_fact("I complete bulk refactors without truncation", ["bulk"], tool="self-capability")
    )
    b = await h.observe(
        self_fact(
            "I truncate bulk refactors beyond ~50k tokens",
            ["bulk"],
            tool="self-capability-observed",
        )
    )

    record = await h.lifecycle.record_contradiction(a, b, link=h.link("run-21"))
    assert not record.resolved
    assert (await h.lifecycle.standing(a)).confidence == pytest.approx(0.45, abs=1e-9)
    assert (await h.lifecycle.standing(b)).confidence == pytest.approx(0.45, abs=1e-9)

    conflicts = await h.lifecycle.find_conflicts(org_id=ORG_A)
    assert len(conflicts) == 1
    assert conflicts[0].involves(a) and conflicts[0].involves(b)

    # Both sides stay live: an unresolved pair removes neither self-fact.
    retrieval = await h.lifecycle.find_relevant("bulk", org_id=ORG_A, agent_id=AGENT)
    assert {lr.id for lr in retrieval.learnings} == {a, b}
    assert len(retrieval.conflicts) == 1
    for side in (a, b):
        contradicted = [
            e
            for e in await h.lifecycle.evidence_for(side)
            if e.kind is LearningEvidenceKind.CONTRADICTED
        ]
        assert len(contradicted) == 1
        assert contradicted[0].related_learning_id in (a, b)


async def test_reregistering_the_same_contradiction_appends_evidence_not_records() -> None:
    """Re-registering the same unresolved pair lowers both sides again but never
    duplicates the review record.

    Hand arithmetic: 0.45 → 0.40 on both sides per re-registration.
    """
    h = harness()
    a = await h.observe(
        self_fact("I complete bulk refactors without truncation", ["bulk"], tool="self-capability")
    )
    b = await h.observe(
        self_fact(
            "I truncate bulk refactors beyond ~50k tokens",
            ["bulk"],
            tool="self-capability-observed",
        )
    )
    await h.lifecycle.record_contradiction(a, b, link=h.link("run-21"))

    second = await h.lifecycle.record_contradiction(a, b, link=h.link("run-22"))
    assert second.conflict_id == (await h.lifecycle.find_conflicts(org_id=ORG_A))[0].conflict_id
    assert len(await h.lifecycle.find_conflicts(org_id=ORG_A)) == 1
    assert (await h.lifecycle.standing(a)).confidence == pytest.approx(0.40, abs=1e-9)
    assert (await h.lifecycle.standing(b)).confidence == pytest.approx(0.40, abs=1e-9)
    assert (
        len(
            [
                e
                for e in await h.lifecycle.evidence_for(a)
                if e.kind is LearningEvidenceKind.CONTRADICTED
            ]
        )
        == 2
    )


async def test_a_self_fact_cannot_contradict_itself() -> None:
    h = harness()
    lid = await h.observe(
        self_fact("I ship migrations behind a dry run", ["migration"], tool="self-guardrail")
    )
    with pytest.raises(ValueError, match="cannot contradict itself"):
        await h.lifecycle.record_contradiction(lid, lid, link=h.link("run-23"))


async def test_review_resolution_is_required_and_superseding_a_side_clears_the_pair() -> None:
    """Resolution must record what the review decided; once one side is superseded
    the pair is no longer a conflict between *active* self-facts."""
    h = harness()
    a = await h.observe(
        self_fact("I complete bulk refactors without truncation", ["bulk"], tool="self-capability")
    )
    b = await h.observe(
        self_fact(
            "I truncate bulk refactors beyond ~50k tokens",
            ["bulk"],
            tool="self-capability-observed",
        )
    )
    record = await h.lifecycle.record_contradiction(a, b, link=h.link("run-21"))

    with pytest.raises(ValueError, match="must say what the review decided"):
        await h.lifecycle.resolve_conflict(record.conflict_id, resolution="   ")

    resolved = await h.lifecycle.resolve_conflict(
        record.conflict_id, resolution="observed tail-drop at 60k; A is false beyond that"
    )
    assert resolved.resolved

    # Supersede side A with the corrected claim; the pair drops out of the
    # default (active-pairs) conflict read.
    replacement = self_fact(
        "I truncate bulk refactors beyond ~60k tokens", ["bulk"], tool="self-capability"
    )
    old, new = await h.lifecycle.supersede(a, replacement, link=h.link("run-24"))
    assert old.status == "superseded" and new.status == "active"
    assert await h.lifecycle.find_conflicts(org_id=ORG_A) == []


# ---------------------------------------------------------------------------
# Family F, arm C — supersession and consolidation transfer
# ---------------------------------------------------------------------------


async def test_supersession_keeps_the_old_self_fact_and_links_both_rows() -> None:
    """Superseding a self-fact retires the old statement from retrieval but keeps
    the row, with SUPERSEDED evidence cross-linking old and new."""
    h = harness()
    old_id = await h.observe(
        self_fact("I deploy on Fridays without a freeze", ["deploy"], tool="self-guardrail")
    )

    old, new = await h.lifecycle.supersede(
        old_id,
        self_fact(
            "I no longer deploy on Fridays; a freeze has held since November",
            ["deploy"],
            tool="self-guardrail",
        ),
        link=h.link("run-31"),
    )
    assert old.status == "superseded" and new.status == "active"
    # Supersession flips status without touching the old row's standing: the
    # ledger keeps the confidence the old statement died with.
    assert (await h.lifecycle.standing(old_id)).confidence == pytest.approx(
        DEFAULT_CONFIDENCE, abs=1e-9
    )
    assert (await h.lifecycle.standing(new.id)).confidence == pytest.approx(
        DEFAULT_CONFIDENCE, abs=1e-9
    )

    everything = await h.store.list_all()
    assert {lr.id for lr in everything} == {old_id, new.id}
    old_ev = [
        e
        for e in await h.lifecycle.evidence_for(old_id)
        if e.kind is LearningEvidenceKind.SUPERSEDED
    ]
    new_ev = [
        e
        for e in await h.lifecycle.evidence_for(new.id)
        if e.kind is LearningEvidenceKind.SUPERSEDED
    ]
    assert old_ev[0].related_learning_id == new.id
    assert new_ev[0].related_learning_id == old_id


async def test_consolidation_derives_one_self_fact_and_retains_the_sources() -> None:
    """Consolidating self-facts stores one derived row inheriting the strongest
    standing, marks the sources `consolidated` (retained), and ties the record
    to the exact source ids.

    Hand arithmetic: source A reinforced once → 0.55; derived standing = max(0.55, 0.5) = 0.55.
    """
    h = harness()
    a = await h.observe(
        self_fact(
            "I retry once on tool timeout before escalating", ["timeout"], tool="self-behavior"
        )
    )
    b = await h.observe(
        self_fact(
            "I escalate a failing tool call after one retry",
            ["timeout"],
            tool="self-behavior-noted",
        )
    )
    await h.lifecycle.reinforce([a], link=h.link("run-41"))
    assert (await h.lifecycle.standing(a)).confidence == pytest.approx(0.55, abs=1e-9)

    merged = self_fact(
        "On tool timeout I retry once, then escalate", ["timeout"], tool="self-behavior-derived"
    )
    derived, record = await h.lifecycle.consolidate([a, b], merged, link=h.link("run-42"))

    assert record.source_ids == (a, b)
    assert record.derived_id == derived.id
    assert (await h.lifecycle.standing(derived.id)).confidence == pytest.approx(0.55, abs=1e-9)
    assert (await h.lifecycle.current(a)).status == "consolidated"
    assert (await h.lifecycle.current(b)).status == "consolidated"
    # Sources are retained, not erased — the audit chain stays answerable.
    assert {lr.id for lr in await h.store.list_all()} == {a, b, derived.id}
    for source in (a, b):
        kinds = [e.kind for e in await h.lifecycle.evidence_for(source)]
        assert kinds[-1] is LearningEvidenceKind.CONSOLIDATED


# ---------------------------------------------------------------------------
# Family H — separation pins
# ---------------------------------------------------------------------------


async def test_self_facts_are_not_a_second_persona() -> None:
    """Pin 1: one Persona per Workspace still holds, and a full self-fact dynamics
    run leaves the Persona untouched (self-facts never become taste/style)."""
    personas = InMemoryPersonaStore()
    persona = await personas.create(Persona(id="p-1", workspace_id="ws-1", name="Workspace taste"))
    with pytest.raises(WorkspacePersonaAlreadyExists):
        await personas.create(Persona(id="p-2", workspace_id="ws-1", name="A second persona"))

    snapshot = persona.model_copy(deep=True)
    h = harness()
    a = await h.observe(
        self_fact("I favor concise changelog entries", ["changelog"], tool="self-style")
    )
    await h.lifecycle.reinforce([a], link=h.link("run-51"))
    h.clock.advance(hours=10)
    await h.lifecycle.decay()

    still = await personas.get_for_workspace("ws-1")
    assert still == snapshot
    assert still.taste == {} and still.style == {}
    # And no persona row exists anywhere else for the workspace.
    assert (await personas.get("p-2")) is None


async def test_self_facts_are_not_user_model_facts() -> None:
    """Pin 2: the cross-user promotion refusal is untouched, and a full self-fact
    dynamics run creates zero user-model facts for anyone."""
    um_store = InMemoryUserModelStore()
    audit = InMemoryAuditLog()
    memory = EpisodicMemory(
        tier=MemoryTier.OPINION,
        content="prefers mirrorless cameras",
        user_id="alice",
        agent_id=AGENT,
        scope=MemoryScope.AGENT,
        project_id="proj-a",
        run_id="run-1",
    )
    with pytest.raises(CrossUserPromotionError):
        await promote_evidence(memory, acting_user_id="bob", store=um_store, audit_log=audit)
    denied = await audit.get_entries(user_id="bob")
    assert [e.verdict for e in denied] == ["denied"]
    assert await um_store.list_for_user("alice") == []

    # A full self-fact run (observe, reinforce, contradict, decay) touches
    # neither user's model.
    h = harness()
    a = await h.observe(self_fact("I write tests before the fix", ["tests"], tool="self-habit"))
    b = await h.observe(
        self_fact("I write the fix before tests", ["tests"], tool="self-habit-observed")
    )
    await h.lifecycle.reinforce([a], link=h.link("run-52"))
    await h.lifecycle.record_contradiction(a, b, link=h.link("run-53"))
    h.clock.advance(hours=8)
    await h.lifecycle.decay()

    assert await um_store.list_for_user("alice") == []
    assert await um_store.list_for_user("bob") == []


async def test_self_facts_stay_inside_their_org_and_agent_through_the_shipped_scope_rule() -> None:
    """Pin 3: a self-fact is agent-attributed, so the shipped learning scope rule
    (zero new filter code) keeps it inside its org and out of every other
    agent's reads — including the blank-org read, which must not act as a
    wildcard."""
    h = harness()
    lid = await h.observe(
        self_fact("I keep scratch tables out of shared schemas", ["scratch"], tool="self-hygiene")
    )
    # A second agent's self-fact, same org.
    other = self_fact(
        "I pair-review every migration", ["migration"], tool="self-hygiene", agent="agent-2"
    )
    await h.observe(other)

    own = await h.lifecycle.find_relevant("scratch", org_id=ORG_A, agent_id=AGENT)
    assert [lr.id for lr in own.learnings] == [lid]

    # Another agent's scoped read does not see agent-1's self-fact.
    assert (
        await h.lifecycle.find_relevant("scratch", org_id=ORG_A, agent_id="agent-2")
    ).learnings == []
    # Another org sees nothing — the org is the security boundary, exact even when blank.
    assert (
        await h.lifecycle.find_relevant("scratch", org_id=ORG_B, agent_id=AGENT)
    ).learnings == []
    assert (await h.lifecycle.find_relevant("scratch", org_id="", agent_id=AGENT)).learnings == []


async def test_promoted_self_facts_surface_only_to_their_own_agent() -> None:
    """The system-prompt surfacing path (`get_promoted`, the read
    `ContextBuilder.build` calls with the requesting agent's identity) is
    agent-attributed: a promoted self-fact reaches its own agent's context and
    no other agent's — by the shipped rule, with zero new surfacing code."""
    h = harness()
    lid = await h.observe(
        self_fact("I summarize long PRs before reviewing them", ["review"], tool="self-workflow")
    )
    promoted = await h.store.promote_learning(lid, org_id=ORG_A, validated_by="gauntlet-7")
    assert promoted is not None and promoted.status == "promoted"

    own = await h.store.get_promoted(org_id=ORG_A, agent_id=AGENT)
    assert [lr.id for lr in own] == [lid]
    assert await h.store.get_promoted(org_id=ORG_A, agent_id="agent-2") == []
    assert await h.store.get_promoted(org_id=ORG_B, agent_id=AGENT) == []
    assert await h.store.get_promoted(org_id="", agent_id=AGENT) == []


async def test_self_fact_writes_fail_closed_without_declared_write_authority() -> None:
    """Governance-fit evidence: a self-fact write rides the shipped ADR-057 /
    SPEC-249 gate exactly like any learning — undeclared mode refuses
    everything, SYSTEM_MANAGED denies an agent-actor self-write, and neither
    leaves partial state."""
    undeclared = InMemoryLearningStore()
    with pytest.raises(MemoryUndeclaredModeError):
        await undeclared.store(
            self_fact("I answer in the user's language", ["language"], tool="self-style")
        )

    system_managed = InMemoryLearningStore(exposure_mode=MemoryExposureMode.SYSTEM_MANAGED)
    with pytest.raises(MemoryWriteDenied) as denied:
        await system_managed.store(
            self_fact("I answer in the user's language", ["language"], tool="self-style"),
            actor=Actor.AGENT,
        )
    # `MemoryWriteDenied` is a frozen dataclass exception: the reason lives in
    # its fields, not in str() — assert the decision's inputs, not its rendering.
    assert denied.value.scope == "InMemoryLearningStore"
    assert denied.value.actor is Actor.AGENT
    assert denied.value.mode is MemoryExposureMode.SYSTEM_MANAGED
    assert undeclared._learnings == []
    assert system_managed._learnings == []


async def test_one_scope_rule_serves_self_facts_in_both_spellings() -> None:
    """Ownership evidence: the chosen shape keeps scope filtering as the one rule
    compiled twice. The same self-fact fixture matrix is read through the
    Python spelling (`matches_learning_scope`) and the SQL spelling
    (`learning_scope_predicate`); both must agree with each other and with the
    expected visibility on every cell — no third compilation for self-facts."""
    rows = [
        self_fact("fact: org-a agent-1", ["k1"], tool="self-probe", org=ORG_A, agent="agent-1"),
        self_fact("fact: org-a agent-2", ["k2"], tool="self-probe", org=ORG_A, agent="agent-2"),
        self_fact("fact: org-b agent-1", ["k3"], tool="self-probe", org=ORG_B, agent="agent-1"),
    ]
    conn = sqlite3.connect(":memory:")
    conn.execute(
        "CREATE TABLE self_facts (org_id TEXT, team_id TEXT, user_id TEXT, agent_id TEXT, content TEXT)"
    )
    for lr in rows:
        conn.execute(
            "INSERT INTO self_facts VALUES (?, ?, ?, ?, ?)",
            (lr.org_id, lr.team_id, lr.user_id, lr.agent_id, lr.learning),
        )

    reads: list[dict[str, Any]] = [
        {"org_id": ORG_A, "team_id": None, "user_id": None, "agent_id": "agent-1"},
        {"org_id": ORG_A, "team_id": None, "user_id": None, "agent_id": "agent-2"},
        {"org_id": ORG_A, "team_id": None, "user_id": None, "agent_id": None},
        {"org_id": ORG_B, "team_id": None, "user_id": None, "agent_id": "agent-1"},
        {"org_id": "", "team_id": None, "user_id": None, "agent_id": "agent-1"},
        {"org_id": ORG_A, "team_id": "team-9", "user_id": None, "agent_id": "agent-1"},
    ]
    expected = [
        {"fact: org-a agent-1"},
        {"fact: org-a agent-2"},
        {"fact: org-a agent-1", "fact: org-a agent-2"},
        {"fact: org-b agent-1"},
        set(),  # blank org binds exactly — never a wildcard
        set(),  # a team-bound read matches nothing in this matrix
    ]
    for read, want in zip(reads, expected, strict=True):
        py = {lr.learning for lr in rows if matches_learning_scope(lr, **read)}
        placeholders = iter(["?"] * 8)
        sql, params = learning_scope_predicate(placeholders=placeholders, **read)
        got = {
            r[0]
            for r in conn.execute(f"SELECT content FROM self_facts WHERE {sql}", params).fetchall()
        }
        assert py == got == want, f"scope spellings disagree for {read}: py={py}, sql={got}"


async def test_the_experiment_uses_only_the_shipped_dynamics_engine() -> None:
    """Structural pin for AC1's 'no second dynamics engine': every engine the
    experiment constructs IS the shipped lifecycle class — not a subclass, not
    a wrapper, not a fork."""
    h = harness()
    assert type(h.lifecycle) is InMemoryLearningLifecycle
    assert type(h.store) is InMemoryLearningStore
    lid = await h.observe(
        self_fact("I check the diff before committing", ["diff"], tool="self-habit")
    )
    assert (await h.lifecycle.standing(lid)).confidence == pytest.approx(
        DEFAULT_CONFIDENCE, abs=1e-9
    )
