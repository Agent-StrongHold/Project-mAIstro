"""In-memory episodic store (ADR-016).

W1 re-key (#3231, spec §4.2/§4.3): every read answers one resolved
:class:`~maistro.memory.scopes.MemoryAccess` — owner AND scope, never OR,
never widened. A caller with no access context gets ``[]``; an ownerless
record is invisible until :meth:`claim_unowned` assigns it an owner; a write
without an authoritative owner is refused at the door
(:class:`~maistro.types.memory.MemoryOwnerRequired`, AC-52). The volatile
store is the reference the durable twins are held to, so its rule *is* the
contract: ``matches_scope`` from :mod:`maistro.memory.scopes`, the same
function the durable stores compile into SQL.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from maistro.memory.episodic.ranking import rank
from maistro.memory.episodic.tiers import clamp_weight
from maistro.memory.episodic.tiers import reinforce as _reinforce
from maistro.memory.episodic.tiers import tick_decay as _tick_decay
from maistro.memory.exposure import Actor, MemoryExposureMode, require_write_authority
from maistro.memory.scopes import MemoryAccess, matches_scope
from maistro.observability.correlation import observed_provenance
from maistro.types.memory import (
    REINFORCE_DELTA,
    DecaySweep,
    EpisodicMemory,
    MemoryOwnerRequired,
    MemoryProvenance,
)


def _access_from_kwargs(
    access: MemoryAccess | None,
    legacy: dict[str, Any],
) -> MemoryAccess | None:
    """Build a :class:`MemoryAccess` from backward-compatible kwargs.

    The W1 API replaces ``agent_id``/``user_id``/``team_id``/``org_id``
    kwargs with a single ``access: MemoryAccess``. When callers supply the
    old kwargs and omit ``access``, this helper constructs the closest
    equivalent ``MemoryAccess``. Only ``agent_id`` and ``project_id`` map
    cleanly; ``user_id``, ``team_id``, and ``org_id`` have no equivalent in
    the ownership model and are silently ignored.

    Returns the original ``access`` when it is already provided, or when
    no legacy kwargs are present.
    """
    if access is not None or not legacy:
        return access
    agent_id = legacy.get("agent_id") or ""
    project_id = legacy.get("project_id") or None
    principal_id = agent_id or legacy.get("user_id") or ""
    return MemoryAccess(agent_id=agent_id, principal_id=principal_id, project_id=project_id)


def _selected(
    memory: EpisodicMemory,
    *,
    access: MemoryAccess | None,
    min_weight: float,
) -> bool:
    """Whether ``list_by_scope`` returns this memory.

    A named predicate rather than three clauses inside the comprehension: the
    scope rule is :func:`matches_scope` — the one spelling, shared with the
    durable stores — and ``min_weight`` is a ranking bound, not a scope: it
    can only narrow, never widen what the access context refused. An absent
    or unresolved ``access`` matches nothing: fail closed, never widened —
    the same answer ``access_predicate`` compiles to ``FALSE`` in SQL.
    """
    if memory.deleted or memory.weight < min_weight:
        return False
    return matches_scope(memory, access)


def _require_owner(memory: EpisodicMemory) -> str:
    """The record's authoritative owner, or a fail-closed refusal (AC-52)."""
    owner = (memory.agent_id or "").strip()
    if not owner:
        raise MemoryOwnerRequired(
            "an episodic memory must carry an authoritative agent owner "
            "(agent_id); a write without one is refused, not defaulted"
        )
    return owner


class InMemoryEpisodicStore:
    """Episodic memory in this process's heap, for the lifetime of this process.

    Stated because it was not, and the absence cost something: until #710 the
    container wired this store whatever `database_url` said, so every tier,
    weight and reinforcement count in ADR-080 was lost at every restart and
    differed between replicas. The durable stores are
    `maistro.persistence.pg_episodic` and `maistro.persistence.sqlite_episodic`;
    this one is what a `memory://` deployment gets, deliberately.
    """

    def __init__(self, exposure_mode: MemoryExposureMode | None = None) -> None:
        self._memories: list[EpisodicMemory] = []
        self._exposure_mode = exposure_mode

    async def store(self, memory: EpisodicMemory, *, actor: Actor = Actor.AGENT) -> str:
        """Store a memory, naming the execution that produced it.

        The volatile store fills provenance too, for the reason
        `InMemoryLearningStore.store` states: it is the default backend in dev
        and test, so a store that skipped this would let every behavioural
        test pass while only the durable ones did the work. Assigned onto the
        object because this store keeps the caller's instance (#64).

        The write-authority gate is the first statement (ADR-057): an undeclared
        mode refuses every write, and an agent write under `SYSTEM_MANAGED` is
        denied before the list is touched. The ownership gate is the second
        (AC-52): no authoritative owner, no write — never a guessed one.
        """
        require_write_authority(self._exposure_mode, "write", actor, subject=type(self).__name__)
        _require_owner(memory)
        provenance = observed_provenance(
            run_id=memory.run_id,
            node_run_id=memory.node_run_id,
            attempt_id=memory.attempt_id,
        )
        memory.run_id = provenance.run_id
        memory.node_run_id = provenance.node_run_id
        memory.attempt_id = provenance.attempt_id
        self._memories.append(memory)
        return memory.memory_id

    async def retrieve(
        self,
        query: str,
        *,
        access: MemoryAccess | None = None,
        limit: int = 5,
        **legacy: Any,
    ) -> list[EpisodicMemory]:
        """Rank the memories inside `access` against `query`.

        Scope first (§4.2): `matches_scope` runs *before* `rank`, so semantic
        relevance cannot expand memory access (AC-28) — an unreachable memory
        never enters the ranking, however similar it is.

        Backward-compatible kwargs (old API): ``agent_id`` maps to
        ``MemoryAccess.agent_id``; ``user_id`` becomes ``principal_id`` when
        ``agent_id`` is absent; ``team_id`` and ``org_id`` have no equivalent
        in the ownership model and are silently ignored.
        """
        access = _access_from_kwargs(access, legacy)
        scoped = [m for m in self._memories if not m.deleted and matches_scope(m, access)]
        # One formula, in ranking.py. This used to score `overlap_count *
        # weight` -- a fourth spelling of ADR-080 part D that ranked
        # differently from the other three (#622).
        return rank(query, scoped, k=limit)

    async def reinforce(self, memory_id: str, delta: float = REINFORCE_DELTA) -> None:
        for i, mem in enumerate(self._memories):
            if mem.memory_id == memory_id:
                self._memories[i] = _reinforce(mem, delta)
                break

    async def apply_decay(self, *, now: datetime | None = None) -> DecaySweep:
        """Decay every live memory once (SPEC-080126-9e42).

        Entries already resting on their tier floor are still swept — the tick
        refreshes their timestamp — but they are reported as ``at_floor`` rather
        than ``decayed`` because their weight cannot move. That is the
        wisdom/regret floor promise being exercised, not a no-op.
        """
        now = now or datetime.now(UTC)
        sweep = DecaySweep()
        for i, mem in enumerate(self._memories):
            if mem.deleted:
                continue
            floor = clamp_weight(mem.tier, float("-inf"))
            decayed = _tick_decay(mem, now=now)
            self._memories[i] = decayed
            sweep = DecaySweep(
                scanned=sweep.scanned + 1,
                decayed=sweep.decayed + (1 if decayed.weight != mem.weight else 0),
                at_floor=sweep.at_floor + (1 if decayed.weight <= floor else 0),
            )
        return sweep

    async def list_by_scope(
        self,
        *,
        access: MemoryAccess | None = None,
        min_weight: float = 0.0,
        limit: int = 50,
        **legacy: Any,
    ) -> list[EpisodicMemory]:
        """The memories inside `access` at or above `min_weight`, heaviest first.

        An absent or unresolved ``access`` matches nothing — the same answer
        ``access_predicate`` compiles to ``FALSE`` in the durable stores. The
        owner-wide read a working-memory hydration needs is :meth:`list_owned`,
        not a widened ``list_by_scope``.

        Backward-compatible kwargs: ``agent_id`` maps to ``MemoryAccess.agent_id``.
        """
        access = _access_from_kwargs(access, legacy)
        matched = [
            mem for mem in self._memories if _selected(mem, access=access, min_weight=min_weight)
        ]
        # `memory_id` breaks the tie, because `limit` cuts through equal
        # weights constantly -- every new memory defaults to 0.3. A stable sort
        # on weight alone returns insertion order, which no durable store can
        # reproduce, so the three stores would answer differently and, past the
        # limit, with different memories (Codex, #710).
        matched.sort(key=lambda m: (-m.weight, m.memory_id))
        return matched[:limit]

    async def produced_by(self, run_id: str, *, org_id: str = "") -> list[EpisodicMemory]:
        """The memories this Run stored, newest first.

        The same contract as `LearningStore.produced_by` (#709): an empty
        `run_id` returns nothing rather than every unattributed memory, and the
        read is org-scoped so a Run's name never widens what a caller can see
        (#64).
        """
        if not run_id:
            return []
        return [
            m for m in self._memories if m.run_id == run_id and m.org_id == org_id and not m.deleted
        ][::-1]

    async def list_owned(
        self, agent_id: str, *, min_weight: float = 0.0, limit: int = 1000
    ) -> list[EpisodicMemory]:
        """Every live memory this agent owns, across all of its scopes.

        The owner-wide read (the retrieval-side twin of ``claim_unowned``) and
        the one legitimate way to read an agent's whole memory set. Authorized
        by naming the owner; a blank id returns nothing. Heaviest first, with
        the same stable tie-break as ``list_by_scope``.
        """
        owner = (agent_id or "").strip()
        if not owner:
            return []
        matched = [
            mem
            for mem in self._memories
            if not mem.deleted and (mem.agent_id or "") == owner and mem.weight >= min_weight
        ]
        matched.sort(key=lambda m: (-m.weight, m.memory_id))
        return matched[:limit]

    async def claim_unowned(
        self, agent_id: str, *, project_id: str | None = None, limit: int = 1000
    ) -> int:
        """Maintenance: give unowned records an authoritative owner.

        A maintenance path, not a read path: the caller is responsible for the
        authorization behind `agent_id` (this is the "an owner claims the
        orphaned rows" operation migration 084 leaves open for rows that had
        neither user nor agent). Blank agent ids are refused, not guessed.
        Returns how many records were claimed.

        Mutated in place, like every other write this store performs (it keeps
        the caller's instance, as `store` documents): a `dataclasses.replace`
        round-trip would re-run `__post_init__` and re-derive provenance from
        the carried legacy `user_id` field — resurrecting attribution a
        maintenance path had just removed.
        """
        owner = (agent_id or "").strip()
        if not owner:
            raise MemoryOwnerRequired("claiming unowned memories requires the claiming agent id")
        claimed = 0
        for mem in self._memories:
            if claimed >= limit:
                break
            if mem.agent_id:
                continue
            if project_id is not None and mem.project_id != project_id:
                continue
            mem.agent_id = owner
            claimed += 1
        return claimed

    async def delete_contributions(self, principal_id: str) -> int:
        """Remove one principal's attribution from every record citing them.

        The §4.5 data-subject path this slice can decide without the retention
        policy: `provenance.contributors` is what makes a contribution
        addressable, so removing the principal from it is "contributions gone,
        records intact" — team knowledge survives where policy retains it.
        Deleting or anonymizing the *content* of contributed records awaits the
        retention policy (spec §4.5 leaves it a property of the record) and is
        deliberately not guessed here. Blank principals are refused.
        Returns how many records were touched.
        """
        principal = (principal_id or "").strip()
        if not principal:
            raise ValueError("principal id must not be blank")
        touched = 0
        for mem in self._memories:
            if principal not in mem.provenance.contributors:
                continue
            mem.provenance = MemoryProvenance(
                contributors=[c for c in mem.provenance.contributors if c != principal],
                evidence_refs=list(mem.provenance.evidence_refs),
            )
            # Keep the derived view consistent with the new provenance —
            # in place, because `dataclasses.replace` would re-run
            # `__post_init__` and re-fill an emptied contributor list from
            # the carried legacy `user_id` field, undoing the removal.
            mem.user_id = mem.provenance.contributors[0] if mem.provenance.contributors else None
            touched += 1
        return touched
