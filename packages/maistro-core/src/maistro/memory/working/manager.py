"""WorkingMemoryManager: one working graph per active Workspace.

ADR-082226-5104 §5: "Granularity is one working graph per active Workspace,
not per Run ... Working graphs are lazy and evictable: hydrate on demand, keep
hot while active, evict on idle TTL or memory pressure. 10,000 workspaces with
40 active means roughly 40 live graphs, not 10,000."

The manager is where that policy lives. It owns the per-Workspace projections,
the lazy hydrate-from-authoritative path, the idle-TTL eviction sweep, and the
failure bookkeeping that keeps Ladybug-style backend failures visible: a
projection that cannot be constructed is not retried silently forever, and a
hydration that fails is logged at error level and answered with ``False`` —
never with a claim that hot recall is active.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Protocol

from maistro.memory.scopes import MemoryAccess
from maistro.memory.working.indexed import WorkspaceWorkingMemoryProjection
from maistro.memory.working.protocol import DEFAULT_EMBEDDING_MODEL

if TYPE_CHECKING:
    from collections.abc import Iterator

    from maistro.memory.working.extraction import EntityExtractor
    from maistro.memory.working.protocol import (
        WorkingMemory,
    )
    from maistro.protocols.embeddings import EmbeddingClient
    from maistro.protocols.memory import EpisodicStore
    from maistro.types.memory import EpisodicMemory

logger = logging.getLogger(__name__)

#: How many durable memories one hydration pass materialises. The working
#: graph is a *hot projection*, not a copy of the durable store (ADR-082226-5104
#: open question 2 leaves the selection policy to measurement); this bounds the
#: blast radius of that question until the benchmark answers it.
DEFAULT_HYDRATION_LIMIT = 500

#: Seconds a projection may sit untouched before the idle sweep evicts it.
DEFAULT_IDLE_TTL_SECONDS = 900.0


class Clock(Protocol):
    """The one method of :mod:`time` the manager needs (tests fake this)."""

    def monotonic(self) -> float: ...


class WorkingMemoryError(RuntimeError):
    """A hydration from the authoritative store failed.

    Raised, not logged-and-ignored: the caller asked for the working graph to
    be brought up to date with durable truth, and "it could not be" is an
    answer the caller needs, not noise. Degrading to durable-path retrieval is
    the manager's decision at its own call sites — with a log line.
    """


class WorkingMemoryManager:
    """Owns the active Workspaces' working graphs and their lifecycle.

    One manager per runtime; the container binds it to the configured
    ``workspace_id`` ("One instance is one Workspace"), and tests may drive
    several Workspaces through one manager to prove isolation.
    """

    def __init__(
        self,
        *,
        workspace_id: str,
        episodic_store: EpisodicStore,
        embedding_client: EmbeddingClient | None = None,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
        entity_extractor: EntityExtractor | None = None,
        hydration_limit: int = DEFAULT_HYDRATION_LIMIT,
        idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS,
        clock: Clock | None = None,
    ) -> None:
        self._default_workspace_id = workspace_id
        self._episodic_store = episodic_store
        self._embedding_client = embedding_client
        self._embedding_model = embedding_model
        self._entity_extractor = entity_extractor
        self._hydration_limit = hydration_limit
        self._idle_ttl_seconds = idle_ttl_seconds
        self._clock = clock or time

        self._projections: dict[tuple[str, str], WorkspaceWorkingMemoryProjection] = {}
        # (workspace_id, agent_id) -> monotonic timestamp of last use, for the
        # idle sweep.
        self._last_used: dict[tuple[str, str], float] = {}
        # (workspace_id, agent_id) -> reason the projection is not serving.
        # Non-empty is the observable "hot recall is degraded" state; it is
        # set loudly and cleared only by a successful (re)construction.
        self._degraded: dict[tuple[str, str], str] = {}
        self._evictions = 0

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------

    @property
    def workspace_id(self) -> str:
        """The Workspace this manager was wired for (the container's)."""
        return self._default_workspace_id

    @property
    def evictions(self) -> int:
        return self._evictions

    @property
    def active_workspace_ids(self) -> list[str]:
        """Workspace ids with at least one live agent projection (distinct)."""
        return sorted({wid for wid, _agent in self._projections})

    def degraded_reason(self, workspace_id: str | None = None, *, agent_id: str = "") -> str:
        """Why the named (Workspace, agent) projection is not serving ('' = healthy)."""
        return self._degraded.get(self._key(workspace_id, agent_id), "")

    @staticmethod
    def _label(key: tuple[str, str]) -> str:
        wid, agent = key
        return f"{wid}/{agent}"

    def _key(self, workspace_id: str | None, agent_id: str | None) -> tuple[str, str]:
        """The projection key: one projection per (Workspace, owning agent).

        W1 #3231 (§4.4): the working projection is a *derived artifact* of
        episodic memory, so it carries the same owner + scope as the rows it
        indexes. Keying by agent makes that structural — an agent's projection
        is hydrated from a read that agent is authorized for, and can hold
        nothing else. A blank agent id is not a key: callers must name the
        owner, so the key raises rather than defaulting to a shared projection
        every agent would read from.
        """
        agent = (agent_id or "").strip()
        if not agent:
            raise WorkingMemoryError(
                "working-memory projections are keyed by owning agent; a blank "
                "agent_id cannot address one"
            )
        return (self._resolve(workspace_id), agent)

    def projection(
        self, workspace_id: str | None = None, *, agent_id: str
    ) -> WorkspaceWorkingMemoryProjection:
        """Get or lazily construct the named (Workspace, agent)'s projection.

        Construction failure is *the* Ladybug-backend failure mode (a library
        that cannot open its database, for instance). It is logged at error
        level with the reason, recorded in :meth:`degraded_reason`, and raised
        — callers that cannot have a working graph must know, not guess.

        Every access is also the amortized idle-TTL sweep point (ADR-082226-5104
        §5: "hydrate on demand, keep hot while active, evict on idle TTL").
        The named projection is touched *before* the sweep, so the graph being
        served can never evict itself mid-retrieval; only genuinely idle ones
        are dropped, and dropping one is logged with the lifetime counters so
        eviction is observable, not silent.
        """
        key = self._key(workspace_id, agent_id)
        self._last_used[key] = self._clock.monotonic()
        evicted = self.evict_idle()
        if evicted:
            logger.info(
                "working-memory: idle sweep evicted %s (lifetime evictions: %d, active: %s)",
                evicted,
                self.evictions,
                self.active_workspace_ids,
            )
        existing = self._projections.get(key)
        if existing is not None:
            return existing
        label = self._label(key)
        try:
            projection = WorkspaceWorkingMemoryProjection(
                workspace_id=key[0],
                embedding_client=self._embedding_client,
                embedding_model=self._embedding_model,
                entity_extractor=self._entity_extractor,
            )
        except Exception as error:
            reason = f"working-memory backend init failed for '{label}': {error}"
            self._degraded[key] = reason
            logger.error("%s", reason)
            raise WorkingMemoryError(reason) from error
        self._projections[key] = projection
        self._degraded.pop(key, None)
        return projection

    # ------------------------------------------------------------------
    # Hydration
    # ------------------------------------------------------------------

    async def ensure_hydrated(
        self,
        *,
        access: MemoryAccess | None = None,
        force: bool = False,
        memories: list[EpisodicMemory] | None = None,
    ) -> bool:
        """Lazily hydrate the owning agent's projection from durable truth.

        The projection is keyed by ``access.agent_id`` (§4.4) and hydrated by
        the *owner-wide* read — ``list_owned(agent_id)`` — so the hot index
        holds exactly the agent's own memory (its global rows plus every
        project's) and nothing else. That is the derived-artifact rule: a
        projection carries its owner, and per-read scope is still applied on
        top by ``recall`` through ``matches_scope``. There is no unscoped
        hydration: an absent or unresolved ``access`` is refused — recorded
        in :meth:`degraded_reason`, ``False`` returned, never a widened read —
        and the caller takes its durable fallback. Pre-W1 this read carried no
        access context and loaded every row in the Workspace; that was the
        fail-open hydration the ownership model retires.

        Idempotent: :meth:`WorkingMemory.hydrate` recognises records whose
        durable (content, weight) has not moved, so calling this on every
        retrieval costs one ``list_owned`` read and no re-indexing.

        Because the store's reads filter deleted records, the snapshot path
        cannot carry the explicit tombstones ``hydrate`` consumes; the
        snapshot is therefore reconciled by ID after hydration — projection
        records absent from the durable read are dropped, so consolidations
        that delete or absorb a memory stop leaving it searchable here.

        Returns True when the projection is serving, False when hydration
        could not run — with the failure logged at error/warning level and
        recorded in :meth:`degraded_reason`. It does not raise for *source*
        read failures, because a retrieval caller wants its fallback path,
        not an exception; pass ``memories`` explicitly when the caller wants
        raw ``WorkingMemoryError`` semantics instead.
        """
        if access is None or not access.resolved:
            # No owner to hydrate for. Not an exception — the same category
            # as a source failure: the hot path is unavailable, the reason
            # is on record, and the caller's durable fallback answers.
            reason = (
                "working-memory hydration requires a resolved access context; "
                "an unscoped hydration read is refused, not widened"
            )
            logger.warning("%s", reason)
            if access is not None and (access.agent_id or "").strip():
                self._degraded[self._key(None, access.agent_id)] = reason
            return False
        key = self._key(None, access.agent_id)
        label = self._label(key)
        projection = self._open_projection(access.agent_id)
        if projection is None:
            return False
        if force:
            # Suspicion of in-place corruption: discard the derived state and
            # re-derive it. Costs one full re-index; guarantees the projection
            # is rebuilt from durable truth rather than trusted.
            await projection.reset()
        loaded = await self._hydration_records(access, memories, projection, key, label)
        if loaded is None:
            return False
        records, stale = loaded
        await projection.hydrate(records)
        await self._drop_stale(projection, stale, label)
        return True

    def _open_projection(self, agent_id: str) -> WorkspaceWorkingMemoryProjection | None:
        """Return the owner's projection, or None when construction failed."""
        try:
            return self.projection(agent_id=agent_id)
        except WorkingMemoryError:
            return None

    async def _hydration_records(
        self,
        access: MemoryAccess,
        memories: list[EpisodicMemory] | None,
        projection: WorkspaceWorkingMemoryProjection,
        key: tuple[str, str],
        label: str,
    ) -> tuple[list[EpisodicMemory], list[str] | None] | None:
        """Caller-supplied records, or the owner-wide durable snapshot."""
        if memories is not None:
            return memories, None
        try:
            # The owner's whole memory set: global rows plus every
            # project's. A read with a narrower project context still
            # gets the full owner set here — the per-read `recall` applies
            # `matches_scope` on top, so the index is warm for every
            # project the agent works in without ever widening a read.
            memories = await self._episodic_store.list_owned(
                access.agent_id,
                min_weight=0.0,
                limit=self._hydration_limit,
            )
        except Exception as error:
            reason = f"working-memory hydration read failed for '{label}': {error}"
            self._degraded[key] = reason
            logger.error("%s", reason)
            return None
        # The snapshot excludes deleted records, so hydrate() never sees
        # their tombstones; reconcile by ID instead (see docstring).
        durable_ids = {memory.memory_id for memory in memories}
        stale = [
            record.memory_id
            for record in projection.records()
            if record.memory_id not in durable_ids
        ]
        return memories, stale

    async def _drop_stale(
        self,
        projection: WorkspaceWorkingMemoryProjection,
        stale: list[str] | None,
        label: str,
    ) -> None:
        """Drop projection records the durable snapshot no longer holds."""
        if not stale:
            return
        for memory_id in stale:
            await projection.delete(memory_id)
        logger.info(
            "working-memory[%s]: reconciled %d record(s) missing from durable snapshot",
            label,
            len(stale),
        )

    # ------------------------------------------------------------------
    # Eviction / rebuild
    # ------------------------------------------------------------------

    def evict(self, workspace_id: str | None = None, *, agent_id: str) -> bool:
        """Drop the named (Workspace, agent)'s projection. Durable state is untouched."""
        key = self._key(workspace_id, agent_id)
        if key not in self._projections:
            return False
        del self._projections[key]
        self._last_used.pop(key, None)
        self._evictions += 1
        logger.info("working-memory[%s]: projection evicted", self._label(key))
        return True

    def evict_idle(self, *, now: float | None = None) -> list[str]:
        """Evict projections idle beyond the TTL. Returns the evicted labels."""
        moment = self._clock.monotonic() if now is None else now
        idle = [
            key
            for key, used in self._last_used.items()
            if moment - used > self._idle_ttl_seconds and key in self._projections
        ]
        for key in idle:
            self._projections.pop(key, None)
            self._last_used.pop(key, None)
            self._evictions += 1
        return [self._label(key) for key in idle]

    async def rebuild(self, *, access: MemoryAccess) -> bool:
        """Discard the owning agent's projection and rehydrate from the store.

        The corruption path (ADR-082226-5104 §6): "if a projection is
        corrupted, throw it away and rebuild it." No durable write happens
        anywhere on this path, so a rebuild cannot lose or change authoritative
        state — that is the property the conformance tests pin.
        """
        self.evict(agent_id=access.agent_id)
        return await self.ensure_hydrated(access=access, force=True)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _resolve(self, workspace_id: str | None) -> str:
        return workspace_id if workspace_id else self._default_workspace_id

    def __iter__(self) -> Iterator[WorkingMemory]:
        return iter(self._projections.values())
