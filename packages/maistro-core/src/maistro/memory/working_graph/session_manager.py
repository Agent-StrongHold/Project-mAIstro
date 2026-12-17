"""Bounded pure-Python per-session working-set manager (ADR-121626-1bd9).

Amends ADR-082226-5104 §5 by separating two working-memory scopes:

1. Per-Workspace read-only projection (:class:`WorkspaceWorkingMemoryManager`)
   for shared Workspace context.
2. Per-Session read/write ephemeral working set (:class:`SessionWorkingSetManager`)
   keyed by ``(workspace_id, session_id)``, holding hot-turn episodes and
   session-local graph state in pure-Python RAM with zero cross-session
   durable write contention and consolidating idempotently into the durable
   :class:`~maistro.protocols.memory.EpisodicStore` on close, eviction,
   periodic turn checkpoint, or graceful pod shutdown.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import inspect
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from maistro.memory.episodic.consolidation import (
    SIMILARITY_MERGE_THRESHOLD,
    ContradictionFlag,
    ContradictionFn,
    MergeProposal,
    SimilarityFn,
    apply_contradiction,
    apply_merge,
    consolidate,
)
from maistro.memory.episodic.store import InMemoryEpisodicStore
from maistro.memory.exposure import Actor, MemoryExposureMode
from maistro.memory.working_graph.backend import (
    BackendFactory,
    WorkingGraphBackend,
    create_backend,
)
from maistro.memory.working_graph.types import (
    WorkingGraphEdge,
    WorkingGraphNode,
    WorkingMemoryError,
)
from maistro.protocols.memory import EpisodicStore
from maistro.types.memory import EpisodicMemory

logger = logging.getLogger(__name__)

SessionKey = tuple[str, str]
RehydrateFn = Callable[[str, str], Awaitable[Sequence[EpisodicMemory]]]

DEFAULT_MAX_ACTIVE_SESSIONS = 256
DEFAULT_IDLE_TTL_SECONDS = 900.0
DEFAULT_MAX_TOTAL_BYTES = 256 * 1024 * 1024
DEFAULT_MAX_SESSION_BYTES = 4 * 1024 * 1024
DEFAULT_CHECKPOINT_EVERY_N_TURNS = 10

_BASE_SESSION_BYTES = 256
_BASE_EPISODE_BYTES = 256
_BASE_NODE_BYTES = 192
_BASE_EDGE_BYTES = 128
_STRIPPABLE = ".,;:!?()[]{}\"'"
_SCOPE_CACHE_MULTIPLIER = 16


class SessionMemoryLimitError(WorkingMemoryError):
    """A session or pod working-set byte bound would be exceeded."""


@runtime_checkable
class _BatchEpisodicStore(Protocol):
    async def store_batch(
        self,
        memories: Sequence[EpisodicMemory],
        *,
        actor: Actor = Actor.SYSTEM,
    ) -> list[str]: ...


@dataclass(frozen=True)
class RehydrateScope:
    """Durable scope parameters used to lazily rehydrate an evicted session."""

    org_id: str | None = None
    team_id: str | None = None
    user_id: str | None = None
    agent_id: str | None = None
    project_id: str | None = None
    min_weight: float = 0.0
    limit: int = 200


@dataclass(frozen=True)
class SessionWorkingSetStats:
    """Point-in-time metrics snapshot for :class:`SessionWorkingSetManager`."""

    active_sessions: int
    total_estimated_bytes: int
    evictions_lru: int
    evictions_idle: int
    evictions_ram: int
    consolidations_completed: int
    consolidations_failed: int
    rehydrations_completed: int = 0


@dataclass
class _LockSlot:
    lock: asyncio.Lock
    users: int = 0


def _embedded_factory(workspace_id: str) -> WorkingGraphBackend:
    return create_backend("embedded", workspace_id)


def _validate_key(workspace_id: str, session_id: str) -> SessionKey:
    if not workspace_id.strip():
        raise WorkingMemoryError("workspace_id must be a non-empty string")
    if not session_id.strip():
        raise WorkingMemoryError("session_id must be a non-empty string")
    return (workspace_id, session_id)


def _tokens(text: str) -> set[str]:
    return {stripped for token in text.lower().split() if (stripped := token.strip(_STRIPPABLE))}


def _default_similarity(a: EpisodicMemory, b: EpisodicMemory) -> float:
    """Token Jaccard similarity restricted to matching scope/owner axes."""
    if (
        a.org_id,
        a.team_id,
        a.user_id,
        a.agent_id,
        a.scope,
        a.project_id,
    ) != (
        b.org_id,
        b.team_id,
        b.user_id,
        b.agent_id,
        b.scope,
        b.project_id,
    ):
        return 0.0
    ta = _tokens(a.content)
    tb = _tokens(b.content)
    if not ta and not tb:
        return 1.0 if a.content == b.content else 0.0
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _default_contradiction(_a: EpisodicMemory, _b: EpisodicMemory) -> bool:
    return False


def _estimate_value_bytes(value: Any, *, depth: int = 0) -> int:
    if depth > 4:
        return 32
    if value is None or isinstance(value, (bool, int, float)):
        return 16
    if isinstance(value, str):
        return 32 + len(value.encode("utf-8"))
    if isinstance(value, bytes):
        return 32 + len(value)
    if isinstance(value, Mapping):
        total = 64
        for k, v in value.items():
            total += _estimate_value_bytes(k, depth=depth + 1)
            total += _estimate_value_bytes(v, depth=depth + 1)
        return total
    if isinstance(value, (list, tuple, set, frozenset)):
        total = 48
        for item in value:
            total += _estimate_value_bytes(item, depth=depth + 1)
        return total
    return 64


def estimate_episode_bytes(memory: EpisodicMemory) -> int:
    """Fast deterministic RAM estimate for one working-set episode."""
    return (
        _BASE_EPISODE_BYTES
        + len(memory.memory_id.encode("utf-8"))
        + len(memory.content.encode("utf-8"))
        + len(memory.source.encode("utf-8"))
        + len(memory.org_id.encode("utf-8"))
        + len(memory.team_id.encode("utf-8"))
        + len((memory.agent_id or "").encode("utf-8"))
        + len((memory.user_id or "").encode("utf-8"))
        + len(memory.project_id.encode("utf-8"))
        + _estimate_value_bytes(memory.context)
    )


def estimate_node_bytes(node: WorkingGraphNode) -> int:
    """Fast deterministic RAM estimate for one working-graph node."""
    return (
        _BASE_NODE_BYTES
        + len(node.node_id.encode("utf-8"))
        + len(node.label.encode("utf-8"))
        + len(node.content.encode("utf-8"))
        + len(node.workspace_id.encode("utf-8"))
        + _estimate_value_bytes(node.metadata)
    )


def estimate_edge_bytes(edge: WorkingGraphEdge) -> int:
    """Fast deterministic RAM estimate for one working-graph edge."""
    return (
        _BASE_EDGE_BYTES
        + len(edge.edge_id.encode("utf-8"))
        + len(edge.src_node_id.encode("utf-8"))
        + len(edge.dst_node_id.encode("utf-8"))
        + len(edge.workspace_id.encode("utf-8"))
    )


def _belongs_to_session(memory: EpisodicMemory, session_id: str) -> bool:
    tagged = memory.context.get("session_id")
    if isinstance(tagged, str) and tagged:
        return tagged == session_id
    return True


def _pair_key(id_a: str, id_b: str) -> tuple[str, str]:
    return (id_a, id_b) if id_a <= id_b else (id_b, id_a)


def _apply_merges(merges: Sequence[MergeProposal], by_id: dict[str, EpisodicMemory]) -> None:
    """Record each merge's surviving and absorbed records in ``by_id``."""
    for proposal in merges:
        primary, absorbed = apply_merge(proposal)
        by_id[primary.memory_id] = primary
        for item in absorbed:
            by_id[item.memory_id] = item


def _apply_contradictions(
    contradictions: Sequence[ContradictionFlag],
    by_id: dict[str, EpisodicMemory],
    *,
    already_flagged: set[tuple[str, str]],
) -> set[tuple[str, str]]:
    """Apply each contradiction once, against the records as merged so far.

    A pair flagged in an earlier pass, or earlier in this one, is skipped, as
    is a pair with a member a merge already absorbed. Returns the pairs this
    pass flagged.
    """
    new_flagged_pairs: set[tuple[str, str]] = set()
    for flag in contradictions:
        pair = _pair_key(flag.a.memory_id, flag.b.memory_id)
        if pair in already_flagged or pair in new_flagged_pairs:
            continue
        a_cur = by_id[flag.a.memory_id]
        b_cur = by_id[flag.b.memory_id]
        if a_cur.deleted or b_cur.deleted:
            continue
        updated_a, updated_b = apply_contradiction(dataclasses.replace(flag, a=a_cur, b=b_cur))
        by_id[updated_a.memory_id] = updated_a
        by_id[updated_b.memory_id] = updated_b
        new_flagged_pairs.add(pair)
    return new_flagged_pairs


def _store_accepts_actor(store: EpisodicStore) -> bool:
    try:
        params = inspect.signature(store.store).parameters
    except (TypeError, ValueError):
        return False
    return "actor" in params or any(
        p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


class SessionWorkingSet:
    """One session's isolated read/write working set (pure-Python graph + episodic store)."""

    def __init__(
        self,
        *,
        workspace_id: str,
        session_id: str,
        graph: WorkingGraphBackend,
        created_at: float,
    ) -> None:
        self.workspace_id = workspace_id
        self.session_id = session_id
        self.graph = graph
        self.episodic = InMemoryEpisodicStore(exposure_mode=MemoryExposureMode.AGENT_MANAGED)
        self.created_at = created_at
        self.last_activity_at = created_at
        self.turn_count = 0
        self.unflushed_turns = 0
        self.dirty = False
        self.rehydrated = False

        self._episodes_by_id: dict[str, EpisodicMemory] = {}
        self._episode_bytes: dict[str, int] = {}
        self._node_bytes: dict[str, int] = {}
        self._edge_bytes: dict[str, int] = {}
        self._estimated_bytes = _BASE_SESSION_BYTES
        self._flagged_pairs: set[tuple[str, str]] = set()
        self._pending_flush: tuple[list[EpisodicMemory], set[tuple[str, str]]] | None = None

    @property
    def key(self) -> SessionKey:
        return (self.workspace_id, self.session_id)

    @property
    def estimated_bytes(self) -> int:
        return self._estimated_bytes

    def episodes(self) -> list[EpisodicMemory]:
        """All episodes currently in this working set (including soft-deleted rows)."""
        return list(self._episodes_by_id.values())

    def _delta_for_episode(self, memory: EpisodicMemory) -> tuple[int, int]:
        new_size = estimate_episode_bytes(memory)
        old_size = self._episode_bytes.get(memory.memory_id, 0)
        return new_size, new_size - old_size

    def _delta_for_node(self, node: WorkingGraphNode) -> tuple[int, int]:
        new_size = estimate_node_bytes(node)
        old_size = self._node_bytes.get(node.node_id, 0)
        return new_size, new_size - old_size

    def _delta_for_edge(self, edge: WorkingGraphEdge) -> tuple[int, int]:
        new_size = estimate_edge_bytes(edge)
        old_size = self._edge_bytes.get(edge.edge_id, 0)
        return new_size, new_size - old_size

    async def put_episode(
        self,
        memory: EpisodicMemory,
        *,
        actor: Actor = Actor.AGENT,
        mark_dirty: bool = True,
    ) -> str:
        """Insert or replace one episode in this working set without duplicating IDs."""
        new_size, delta = self._delta_for_episode(memory)
        existing = self._episodes_by_id.get(memory.memory_id)
        if existing is None:
            await self.episodic.store(memory, actor=actor)
        else:
            # Replace in-place via store() validation while keeping single row per memory_id.
            await self.episodic.store(memory, actor=actor)
            self.episodic._memories = [
                m for m in self.episodic._memories if m.memory_id != memory.memory_id
            ]
            self.episodic._memories.append(memory)
        self._episodes_by_id[memory.memory_id] = memory
        self._episode_bytes[memory.memory_id] = new_size
        self._estimated_bytes += delta
        if mark_dirty:
            self.dirty = True
            self._pending_flush = None
        return memory.memory_id

    async def put_node(self, node: WorkingGraphNode) -> None:
        new_size, delta = self._delta_for_node(node)
        await self.graph.upsert_node(node)
        self._node_bytes[node.node_id] = new_size
        self._estimated_bytes += delta

    async def put_edge(self, edge: WorkingGraphEdge) -> None:
        new_size, delta = self._delta_for_edge(edge)
        await self.graph.upsert_edge(edge)
        self._edge_bytes[edge.edge_id] = new_size
        self._estimated_bytes += delta

    def apply_consolidated(
        self,
        consolidated: Sequence[EpisodicMemory],
        flagged_pairs: set[tuple[str, str]],
        *,
        prune_deleted_from_ram: bool = False,
    ) -> None:
        """Commit consolidated records into the in-memory working set after durable flush."""
        new_by_id: dict[str, EpisodicMemory] = {}
        new_sizes: dict[str, int] = {}
        for rec in consolidated:
            if prune_deleted_from_ram and rec.deleted:
                continue
            new_by_id[rec.memory_id] = rec
            new_sizes[rec.memory_id] = estimate_episode_bytes(rec)
        old_episode_total = sum(self._episode_bytes.values())
        new_episode_total = sum(new_sizes.values())
        self._episodes_by_id = new_by_id
        self._episode_bytes = new_sizes
        self.episodic._memories = list(new_by_id.values())
        self._estimated_bytes += new_episode_total - old_episode_total
        self._flagged_pairs.update(flagged_pairs)
        self._pending_flush = None
        self.dirty = False
        self.unflushed_turns = 0


def _validate_manager_limits(
    *,
    max_active_sessions: int,
    idle_ttl_seconds: float,
    max_total_bytes: int,
    max_session_bytes: int,
    checkpoint_every_n_turns: int,
) -> None:
    if max_active_sessions < 1:
        raise ValueError("max_active_sessions must be at least 1")
    if idle_ttl_seconds <= 0:
        raise ValueError("idle_ttl_seconds must be positive")
    if max_total_bytes < _BASE_SESSION_BYTES:
        raise ValueError(f"max_total_bytes must be at least {_BASE_SESSION_BYTES}")
    if max_session_bytes < _BASE_SESSION_BYTES:
        raise ValueError(f"max_session_bytes must be at least {_BASE_SESSION_BYTES}")
    if checkpoint_every_n_turns < 0:
        raise ValueError("checkpoint_every_n_turns must be >= 0")


class SessionWorkingSetManager:
    """Bounded per-session read/write working-set manager with idempotent consolidation."""

    def __init__(
        self,
        *,
        durable_store: EpisodicStore | None = None,
        backend_factory: BackendFactory | None = None,
        max_active_sessions: int = DEFAULT_MAX_ACTIVE_SESSIONS,
        idle_ttl_seconds: float = DEFAULT_IDLE_TTL_SECONDS,
        max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
        max_session_bytes: int = DEFAULT_MAX_SESSION_BYTES,
        checkpoint_every_n_turns: int = DEFAULT_CHECKPOINT_EVERY_N_TURNS,
        similarity_fn: SimilarityFn | None = None,
        contradiction_fn: ContradictionFn | None = None,
        similarity_threshold: float = SIMILARITY_MERGE_THRESHOLD,
        rehydrate_fn: RehydrateFn | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        _validate_manager_limits(
            max_active_sessions=max_active_sessions,
            idle_ttl_seconds=idle_ttl_seconds,
            max_total_bytes=max_total_bytes,
            max_session_bytes=max_session_bytes,
            checkpoint_every_n_turns=checkpoint_every_n_turns,
        )

        self._durable_store = durable_store
        self._durable_accepts_actor = (
            _store_accepts_actor(durable_store) if durable_store is not None else False
        )
        self._backend_factory = backend_factory or _embedded_factory
        self._max_active_sessions = max_active_sessions
        self._idle_ttl_seconds = idle_ttl_seconds
        self._max_total_bytes = max_total_bytes
        self._max_session_bytes = max_session_bytes
        self._checkpoint_every_n_turns = checkpoint_every_n_turns
        self._similarity_fn: SimilarityFn = similarity_fn or _default_similarity
        self._contradiction_fn: ContradictionFn = contradiction_fn or _default_contradiction
        self._similarity_threshold = similarity_threshold
        self._rehydrate_fn = rehydrate_fn
        self._clock: Callable[[], float] = clock or time.monotonic

        self._sessions: OrderedDict[SessionKey, SessionWorkingSet] = OrderedDict()
        self._locks: dict[SessionKey, _LockSlot] = {}
        self._last_scopes: OrderedDict[SessionKey, RehydrateScope] = OrderedDict()

        self._evictions_lru = 0
        self._evictions_idle = 0
        self._evictions_ram = 0
        self._consolidations_completed = 0
        self._consolidations_failed = 0
        self._rehydrations_completed = 0

        self._reaper_task: asyncio.Task[None] | None = None

    # ------------------------------------------------------------------
    # Observability / introspection
    # ------------------------------------------------------------------

    @property
    def total_estimated_bytes(self) -> int:
        return sum(ws.estimated_bytes for ws in self._sessions.values())

    def stats(self) -> SessionWorkingSetStats:
        return SessionWorkingSetStats(
            active_sessions=len(self._sessions),
            total_estimated_bytes=self.total_estimated_bytes,
            evictions_lru=self._evictions_lru,
            evictions_idle=self._evictions_idle,
            evictions_ram=self._evictions_ram,
            consolidations_completed=self._consolidations_completed,
            consolidations_failed=self._consolidations_failed,
            rehydrations_completed=self._rehydrations_completed,
        )

    def active_keys(self) -> list[SessionKey]:
        return list(self._sessions.keys())

    def has_session(self, workspace_id: str, session_id: str) -> bool:
        return (workspace_id, session_id) in self._sessions

    # ------------------------------------------------------------------
    # Per-session lock management (refcounted, zero cross-session lock)
    # ------------------------------------------------------------------

    @contextlib.asynccontextmanager
    async def _session_lock(self, key: SessionKey) -> AsyncIterator[None]:
        slot = self._locks.get(key)
        if slot is None:
            slot = _LockSlot(lock=asyncio.Lock())
            self._locks[key] = slot
        slot.users += 1
        try:
            async with slot.lock:
                yield
        finally:
            slot.users -= 1
            if slot.users == 0 and key not in self._sessions and self._locks.get(key) is slot:
                del self._locks[key]

    def _is_key_locked(self, key: SessionKey) -> bool:
        slot = self._locks.get(key)
        return slot is not None and slot.lock.locked()

    def _remember_scope(self, key: SessionKey, scope: RehydrateScope) -> None:
        self._last_scopes[key] = scope
        self._last_scopes.move_to_end(key)
        max_scopes = self._max_active_sessions * _SCOPE_CACHE_MULTIPLIER
        while len(self._last_scopes) > max_scopes:
            self._last_scopes.popitem(last=False)

    def _scope_from_memory(self, memory: EpisodicMemory) -> RehydrateScope:
        return RehydrateScope(
            org_id=memory.org_id or None,
            team_id=memory.team_id or None,
            user_id=memory.user_id,
            agent_id=memory.agent_id,
            project_id=memory.project_id or None,
        )

    # ------------------------------------------------------------------
    # Lifecycle & accessors
    # ------------------------------------------------------------------

    async def get_or_create(
        self,
        workspace_id: str,
        session_id: str,
        *,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> SessionWorkingSet:
        """Return the active working set for ``(workspace_id, session_id)``, creating lazily."""
        key = _validate_key(workspace_id, session_id)
        if rehydrate_scope is not None:
            self._remember_scope(key, rehydrate_scope)

        while True:
            blocked_victim: SessionKey | None = None
            async with self._session_lock(key):
                existing = self._sessions.get(key)
                if existing is not None:
                    self._touch(existing)
                    return existing
                blocked_victim = await self._ensure_capacity_locked(
                    exclude=key,
                    need_slot=True,
                    need_bytes=_BASE_SESSION_BYTES,
                )
                if blocked_victim is None:
                    return await self._create_session_locked(
                        key,
                        rehydrate_scope=rehydrate_scope,
                    )
            # Release our own lock before waiting on a busy victim to avoid lock-order deadlock.
            await self._evict_victim_unlocked(blocked_victim, reason="lru")

    async def record_episode(
        self,
        workspace_id: str,
        session_id: str,
        memory: EpisodicMemory,
        *,
        actor: Actor = Actor.AGENT,
        count_turn: bool = True,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> str:
        """Record an episode into the session's isolated working set."""
        key = _validate_key(workspace_id, session_id)
        inferred_scope = rehydrate_scope or self._scope_from_memory(memory)
        self._remember_scope(key, inferred_scope)

        effective_cap = min(self._max_session_bytes, self._max_total_bytes)
        if estimate_episode_bytes(memory) + _BASE_SESSION_BYTES > effective_cap:
            raise SessionMemoryLimitError(
                f"episode {memory.memory_id!r} exceeds working-set byte bound ({effective_cap})"
            )

        while True:
            async with self._session_lock(key):
                ws, blocked_victim, blocked_reason = await self._resolve_session_for_episode_locked(
                    key,
                    memory,
                    rehydrate_scope=inferred_scope,
                )
                if ws is not None:
                    memory_id, blocked_victim = await self._admit_episode_locked(
                        ws,
                        memory,
                        actor=actor,
                        count_turn=count_turn,
                    )
                    if memory_id is not None:
                        return memory_id
                    blocked_reason = "ram"

            assert blocked_victim is not None
            await self._evict_victim_unlocked(blocked_victim, reason=blocked_reason)

    async def _resolve_session_for_episode_locked(
        self,
        key: SessionKey,
        memory: EpisodicMemory,
        *,
        rehydrate_scope: RehydrateScope,
    ) -> tuple[SessionWorkingSet | None, SessionKey | None, str]:
        ws = self._sessions.get(key)
        if ws is not None:
            return ws, None, "ram"
        blocked_victim = await self._ensure_capacity_locked(
            exclude=key,
            need_slot=True,
            need_bytes=_BASE_SESSION_BYTES + estimate_episode_bytes(memory),
        )
        if blocked_victim is not None:
            reason = "lru" if len(self._sessions) >= self._max_active_sessions else "ram"
            return None, blocked_victim, reason
        created = await self._create_session_locked(key, rehydrate_scope=rehydrate_scope)
        return created, None, "ram"

    async def _admit_episode_locked(
        self,
        ws: SessionWorkingSet,
        memory: EpisodicMemory,
        *,
        actor: Actor,
        count_turn: bool,
    ) -> tuple[str | None, SessionKey | None]:
        delta = await self._enforce_session_cap_for_episode_locked(ws, memory)
        if delta > 0:
            blocked_victim = await self._ensure_capacity_locked(
                exclude=ws.key,
                need_slot=False,
                need_bytes=delta,
            )
            if blocked_victim is not None:
                return None, blocked_victim
            if self.total_estimated_bytes + delta > self._max_total_bytes:
                raise SessionMemoryLimitError(
                    f"pod working-set RAM cap exceeded "
                    f"({self.total_estimated_bytes + delta} > {self._max_total_bytes})"
                )
        memory_id = await ws.put_episode(memory, actor=actor, mark_dirty=True)
        self._touch(ws)
        if count_turn:
            ws.turn_count += 1
            ws.unflushed_turns += 1
            if (
                self._checkpoint_every_n_turns > 0
                and ws.unflushed_turns >= self._checkpoint_every_n_turns
            ):
                await self._consolidate_and_flush_locked(ws)
        return memory_id, None

    async def _enforce_session_cap_for_episode_locked(
        self,
        ws: SessionWorkingSet,
        memory: EpisodicMemory,
    ) -> int:
        _, delta = ws._delta_for_episode(memory)
        if delta <= 0 or ws.estimated_bytes + delta <= self._max_session_bytes:
            return delta
        if ws.dirty:
            await self._consolidate_and_flush_locked(ws, prune_deleted_from_ram=True)
        _, delta = ws._delta_for_episode(memory)
        if delta > 0 and ws.estimated_bytes + delta > self._max_session_bytes:
            raise SessionMemoryLimitError(
                f"session {ws.key!r} would exceed max_session_bytes "
                f"({ws.estimated_bytes + delta} > {self._max_session_bytes})"
            )
        return delta

    async def retrieve_episodes(
        self,
        workspace_id: str,
        session_id: str,
        query: str,
        *,
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str | None = None,
        limit: int = 5,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> list[EpisodicMemory]:
        """Rank relevant live episodes from this session's working set."""
        key = _validate_key(workspace_id, session_id)
        ws = await self.get_or_create(workspace_id, session_id, rehydrate_scope=rehydrate_scope)
        async with self._session_lock(key):
            current = self._sessions.get(key) or ws
            self._touch(current)
            return await current.episodic.retrieve(
                query,
                agent_id=agent_id,
                user_id=user_id,
                team_id=team_id,
                org_id=org_id,
                limit=limit,
            )

    async def list_episodes(
        self,
        workspace_id: str,
        session_id: str,
        *,
        agent_id: str | None = None,
        user_id: str | None = None,
        team_id: str | None = None,
        org_id: str | None = None,
        project_id: str | None = None,
        min_weight: float = 0.0,
        limit: int = 50,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> list[EpisodicMemory]:
        """List scope-filtered live episodes from this session's working set."""
        key = _validate_key(workspace_id, session_id)
        ws = await self.get_or_create(workspace_id, session_id, rehydrate_scope=rehydrate_scope)
        async with self._session_lock(key):
            current = self._sessions.get(key) or ws
            self._touch(current)
            return await current.episodic.list_by_scope(
                agent_id=agent_id,
                user_id=user_id,
                team_id=team_id,
                org_id=org_id,
                project_id=project_id,
                min_weight=min_weight,
                limit=limit,
            )

    async def upsert_node(
        self,
        workspace_id: str,
        session_id: str,
        node: WorkingGraphNode,
        *,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> None:
        """Upsert a session-local working-graph node under byte bounds."""
        key = _validate_key(workspace_id, session_id)

        def _delta(ws: SessionWorkingSet) -> int:
            return ws._delta_for_node(node)[1]

        async def _put(ws: SessionWorkingSet) -> None:
            await ws.put_node(node)

        await self._upsert_bounded(
            key,
            label=f"node {node.node_id!r}",
            item_bytes=estimate_node_bytes(node),
            delta_for=_delta,
            put=_put,
            rehydrate_scope=rehydrate_scope,
        )

    async def upsert_edge(
        self,
        workspace_id: str,
        session_id: str,
        edge: WorkingGraphEdge,
        *,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> None:
        """Upsert a session-local working-graph edge under byte bounds."""
        key = _validate_key(workspace_id, session_id)

        def _delta(ws: SessionWorkingSet) -> int:
            return ws._delta_for_edge(edge)[1]

        async def _put(ws: SessionWorkingSet) -> None:
            await ws.put_edge(edge)

        await self._upsert_bounded(
            key,
            label=f"edge {edge.edge_id!r}",
            item_bytes=estimate_edge_bytes(edge),
            delta_for=_delta,
            put=_put,
            rehydrate_scope=rehydrate_scope,
        )

    async def _upsert_bounded(
        self,
        key: SessionKey,
        *,
        label: str,
        item_bytes: int,
        delta_for: Callable[[SessionWorkingSet], int],
        put: Callable[[SessionWorkingSet], Awaitable[None]],
        rehydrate_scope: RehydrateScope | None,
    ) -> None:
        """Write one graph item into ``key``'s working set, evicting for room.

        Shared by ``upsert_node`` and ``upsert_edge``: each attempt runs under
        the session lock, and an attempt that needs another session's memory
        releases the lock, evicts that session, and tries again.
        """
        effective_cap = min(self._max_session_bytes, self._max_total_bytes)
        if item_bytes + _BASE_SESSION_BYTES > effective_cap:
            raise SessionMemoryLimitError(
                f"{label} exceeds working-set byte bound ({effective_cap})"
            )

        while True:
            async with self._session_lock(key):
                blocked_victim = await self._try_upsert_locked(
                    key,
                    item_bytes=item_bytes,
                    delta_for=delta_for,
                    put=put,
                    rehydrate_scope=rehydrate_scope,
                )
            if blocked_victim is None:
                return
            await self._evict_victim_unlocked(blocked_victim, reason="ram")

    async def _try_upsert_locked(
        self,
        key: SessionKey,
        *,
        item_bytes: int,
        delta_for: Callable[[SessionWorkingSet], int],
        put: Callable[[SessionWorkingSet], Awaitable[None]],
        rehydrate_scope: RehydrateScope | None,
    ) -> SessionKey | None:
        """One attempt under the session lock.

        Returns ``None`` once the item is written, or the session that must be
        evicted (outside this lock) before the write can fit.
        """
        ws = self._sessions.get(key)
        if ws is None:
            blocked_victim = await self._ensure_capacity_locked(
                exclude=key,
                need_slot=True,
                need_bytes=_BASE_SESSION_BYTES + item_bytes,
            )
            if blocked_victim is not None:
                return blocked_victim
            ws = await self._create_session_locked(key, rehydrate_scope=rehydrate_scope)
        delta = delta_for(ws)
        if delta > 0:
            blocked_victim = await self._reserve_growth_locked(key, ws, delta)
            if blocked_victim is not None:
                return blocked_victim
        await put(ws)
        self._touch(ws)
        return None

    async def _reserve_growth_locked(
        self, key: SessionKey, ws: SessionWorkingSet, delta: int
    ) -> SessionKey | None:
        """Make room for ``delta`` more bytes in ``ws``, or refuse.

        Raises when the session or the pod would exceed its cap even after
        eviction; returns the session to evict when one stands in the way.
        """
        if ws.estimated_bytes + delta > self._max_session_bytes:
            raise SessionMemoryLimitError(
                f"session {key!r} would exceed max_session_bytes "
                f"({ws.estimated_bytes + delta} > {self._max_session_bytes})"
            )
        blocked_victim = await self._ensure_capacity_locked(
            exclude=key, need_slot=False, need_bytes=delta
        )
        if blocked_victim is None and self.total_estimated_bytes + delta > self._max_total_bytes:
            raise SessionMemoryLimitError(
                f"pod working-set RAM cap exceeded "
                f"({self.total_estimated_bytes + delta} > {self._max_total_bytes})"
            )
        return blocked_victim

    async def search_graph(
        self,
        workspace_id: str,
        session_id: str,
        query: str,
        *,
        limit: int = 8,
        rehydrate_scope: RehydrateScope | None = None,
    ) -> list[WorkingGraphNode]:
        """Search this session's isolated working graph."""
        key = _validate_key(workspace_id, session_id)
        ws = await self.get_or_create(workspace_id, session_id, rehydrate_scope=rehydrate_scope)
        async with self._session_lock(key):
            current = self._sessions.get(key) or ws
            self._touch(current)
            return await current.graph.search(query, limit=limit)

    # ------------------------------------------------------------------
    # Consolidation, eviction, idle reaper & graceful shutdown
    # ------------------------------------------------------------------

    async def checkpoint_session(self, workspace_id: str, session_id: str) -> list[EpisodicMemory]:
        """Consolidate and flush a session's dirty episodes without evicting it."""
        key = _validate_key(workspace_id, session_id)
        async with self._session_lock(key):
            ws = self._sessions.get(key)
            if ws is None:
                return []
            if not ws.dirty and ws._pending_flush is None:
                return ws.episodes()
            return await self._consolidate_and_flush_locked(ws)

    async def close_session(self, workspace_id: str, session_id: str) -> list[EpisodicMemory]:
        """Consolidate, flush to durable store, and evict one session. Idempotent."""
        key = _validate_key(workspace_id, session_id)
        async with self._session_lock(key):
            ws = self._sessions.get(key)
            if ws is None:
                return []
            consolidated: list[EpisodicMemory] = []
            if ws.dirty or ws._pending_flush is not None:
                consolidated = await self._consolidate_and_flush_locked(ws)
            else:
                consolidated = ws.episodes()
            self._sessions.pop(key, None)
            await ws.graph.close()
            return consolidated

    async def reap_idle(self, *, now: float | None = None) -> int:
        """Consolidate and evict all sessions idle for at least ``idle_ttl_seconds``."""
        moment = self._clock() if now is None else now
        candidates = [
            key
            for key, ws in list(self._sessions.items())
            if moment - ws.last_activity_at >= self._idle_ttl_seconds
        ]
        evicted = 0
        for key in candidates:
            async with self._session_lock(key):
                ws = self._sessions.get(key)
                if ws is None:
                    continue
                if moment - ws.last_activity_at < self._idle_ttl_seconds:
                    continue
                if ws.dirty or ws._pending_flush is not None:
                    await self._consolidate_and_flush_locked(ws)
                self._sessions.pop(key, None)
                await ws.graph.close()
                self._evictions_idle += 1
                evicted += 1
        return evicted

    def start_reaper(self, interval_seconds: float | None = None) -> None:
        """Start the background idle-TTL reaper task if not already running."""
        if self._reaper_task is not None and not self._reaper_task.done():
            return
        interval = (
            min(60.0, max(0.05, self._idle_ttl_seconds / 4.0))
            if interval_seconds is None
            else interval_seconds
        )
        if interval <= 0:
            raise ValueError("interval_seconds must be positive")
        self._reaper_task = asyncio.create_task(
            self._reaper_loop(interval),
            name="maistro-session-working-set-reaper",
        )

    async def stop_reaper(self) -> None:
        """Cancel and await the background idle-TTL reaper task."""
        task = self._reaper_task
        self._reaper_task = None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def _reaper_loop(self, interval_seconds: float) -> None:
        while True:
            await asyncio.sleep(interval_seconds)
            try:
                await self.reap_idle()
            except Exception:
                logger.exception("session working-set idle reaper sweep failed")

    async def close_all(self) -> int:
        """Graceful pod shutdown: stop reaper and flush/close every active working set."""
        await self.stop_reaper()
        keys = list(self._sessions.keys())
        closed = 0
        for key in keys:
            async with self._session_lock(key):
                ws = self._sessions.get(key)
                if ws is None:
                    continue
                try:
                    if ws.dirty or ws._pending_flush is not None:
                        await self._consolidate_and_flush_locked(ws)
                except Exception:
                    logger.exception(
                        "session working-set shutdown flush failed for workspace=%s session=%s",
                        key[0],
                        key[1],
                    )
                finally:
                    self._sessions.pop(key, None)
                    try:
                        await ws.graph.close()
                    except Exception:
                        logger.exception(
                            "session working-set graph close failed for workspace=%s session=%s",
                            key[0],
                            key[1],
                        )
                    closed += 1
        return closed

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _touch(self, ws: SessionWorkingSet) -> None:
        ws.last_activity_at = self._clock()
        if ws.key in self._sessions:
            self._sessions.move_to_end(ws.key)

    async def _create_session_locked(
        self,
        key: SessionKey,
        *,
        rehydrate_scope: RehydrateScope | None,
    ) -> SessionWorkingSet:
        workspace_id, session_id = key
        ws = SessionWorkingSet(
            workspace_id=workspace_id,
            session_id=session_id,
            graph=self._backend_factory(workspace_id),
            created_at=self._clock(),
        )
        await self._rehydrate_locked(ws, rehydrate_scope=rehydrate_scope)
        self._sessions[key] = ws
        return ws

    async def _rehydrate_locked(
        self,
        ws: SessionWorkingSet,
        *,
        rehydrate_scope: RehydrateScope | None,
    ) -> None:
        records = await self._fetch_rehydrate_records(ws, rehydrate_scope=rehydrate_scope)
        if not records:
            return
        hydrated = await self._load_rehydrated_records(ws, records)
        self._seed_rehydrated_contradictions(ws, hydrated)
        if hydrated:
            ws.rehydrated = True
            self._rehydrations_completed += 1

    async def _fetch_rehydrate_records(
        self,
        ws: SessionWorkingSet,
        *,
        rehydrate_scope: RehydrateScope | None,
    ) -> Sequence[EpisodicMemory]:
        if self._rehydrate_fn is not None:
            return await self._rehydrate_fn(ws.workspace_id, ws.session_id)
        if self._durable_store is None:
            return ()
        scope = rehydrate_scope or self._last_scopes.get(ws.key)
        if scope is None:
            return ()
        fetched = await self._durable_store.list_by_scope(
            agent_id=scope.agent_id,
            user_id=scope.user_id,
            team_id=scope.team_id,
            org_id=scope.org_id,
            project_id=scope.project_id,
            min_weight=scope.min_weight,
            limit=scope.limit,
        )
        return [m for m in fetched if _belongs_to_session(m, ws.session_id)]

    async def _load_rehydrated_records(
        self,
        ws: SessionWorkingSet,
        records: Sequence[EpisodicMemory],
    ) -> list[EpisodicMemory]:
        hydrated: list[EpisodicMemory] = []
        for rec in records:
            if rec.deleted:
                continue
            _, delta = ws._delta_for_episode(rec)
            if ws.estimated_bytes + delta > self._max_session_bytes:
                break
            if self.total_estimated_bytes + ws.estimated_bytes + delta > self._max_total_bytes:
                break
            copy = dataclasses.replace(rec, context=dict(rec.context))
            await ws.put_episode(copy, actor=Actor.SYSTEM, mark_dirty=False)
            hydrated.append(copy)
        return hydrated

    def _seed_rehydrated_contradictions(
        self,
        ws: SessionWorkingSet,
        hydrated: Sequence[EpisodicMemory],
    ) -> None:
        """Seed previously-flagged contradicting pairs so rehydrated records are not re-penalized."""
        flagged_live = [m for m in hydrated if m.flagged_for_review]
        for i, a in enumerate(flagged_live):
            for b in flagged_live[i + 1 :]:
                if self._contradiction_fn(a, b):
                    ws._flagged_pairs.add(_pair_key(a.memory_id, b.memory_id))

    async def _ensure_capacity_locked(
        self,
        *,
        exclude: SessionKey,
        need_slot: bool,
        need_bytes: int,
    ) -> SessionKey | None:
        """Evict oldest unlocked sessions until slot and byte budgets are satisfied.

        Returns a busy (locked) victim key if eviction still needs a session that
        another coroutine currently holds, so the caller can release its own lock
        before awaiting that victim (structural deadlock freedom).
        """
        while (need_slot and len(self._sessions) >= self._max_active_sessions) or (
            self.total_estimated_bytes + need_bytes > self._max_total_bytes
        ):
            reason = (
                "lru" if (need_slot and len(self._sessions) >= self._max_active_sessions) else "ram"
            )
            victim = self._pick_victim(exclude=exclude, allow_locked=False)
            if victim is None:
                busy = self._pick_victim(exclude=exclude, allow_locked=True)
                return busy
            await self._evict_victim_unlocked(victim, reason=reason)
        return None

    def _pick_victim(self, *, exclude: SessionKey, allow_locked: bool) -> SessionKey | None:
        for candidate in self._sessions:
            if candidate == exclude:
                continue
            if not allow_locked and self._is_key_locked(candidate):
                continue
            return candidate
        return None

    async def _evict_victim_unlocked(self, victim: SessionKey, *, reason: str) -> None:
        async with self._session_lock(victim):
            ws = self._sessions.get(victim)
            if ws is None:
                return
            if ws.dirty or ws._pending_flush is not None:
                await self._consolidate_and_flush_locked(ws)
            self._sessions.pop(victim, None)
            await ws.graph.close()
            if reason == "lru":
                self._evictions_lru += 1
            elif reason == "ram":
                self._evictions_ram += 1
            else:
                self._evictions_idle += 1

    def _prepare_consolidation(
        self, ws: SessionWorkingSet
    ) -> tuple[list[EpisodicMemory], set[tuple[str, str]]]:
        """Pure ADR-080 consolidation pass over live working-set episodes."""
        all_records = ws.episodes()
        live_records = [m for m in all_records if not m.deleted]
        by_id: dict[str, EpisodicMemory] = {m.memory_id: m for m in all_records}
        new_flagged_pairs: set[tuple[str, str]] = set()

        if len(live_records) >= 2:
            result = consolidate(
                live_records,
                similarity_fn=self._similarity_fn,
                contradiction_fn=self._contradiction_fn,
                similarity_threshold=self._similarity_threshold,
            )
            _apply_merges(result.merges, by_id)
            new_flagged_pairs = _apply_contradictions(
                result.contradictions, by_id, already_flagged=ws._flagged_pairs
            )

        return list(by_id.values()), new_flagged_pairs

    async def _consolidate_and_flush_locked(
        self,
        ws: SessionWorkingSet,
        *,
        prune_deleted_from_ram: bool = False,
    ) -> list[EpisodicMemory]:
        if ws._pending_flush is not None:
            consolidated, new_flagged_pairs = ws._pending_flush
        else:
            consolidated, new_flagged_pairs = self._prepare_consolidation(ws)
            ws._pending_flush = (consolidated, new_flagged_pairs)

        try:
            if self._durable_store is not None and consolidated:
                await self._write_durable(consolidated)
        except Exception:
            self._consolidations_failed += 1
            raise

        ws.apply_consolidated(
            consolidated,
            new_flagged_pairs,
            prune_deleted_from_ram=prune_deleted_from_ram,
        )
        self._consolidations_completed += 1
        return consolidated

    async def _write_durable(self, records: Sequence[EpisodicMemory]) -> None:
        assert self._durable_store is not None
        if isinstance(self._durable_store, _BatchEpisodicStore):
            await self._durable_store.store_batch(records, actor=Actor.SYSTEM)
            return
        for rec in records:
            if self._durable_accepts_actor:
                await self._durable_store.store(rec, actor=Actor.SYSTEM)  # type: ignore[call-arg]
            else:
                await self._durable_store.store(rec)


__all__ = [
    "DEFAULT_CHECKPOINT_EVERY_N_TURNS",
    "DEFAULT_IDLE_TTL_SECONDS",
    "DEFAULT_MAX_ACTIVE_SESSIONS",
    "DEFAULT_MAX_SESSION_BYTES",
    "DEFAULT_MAX_TOTAL_BYTES",
    "RehydrateFn",
    "RehydrateScope",
    "SessionKey",
    "SessionMemoryLimitError",
    "SessionWorkingSet",
    "SessionWorkingSetManager",
    "SessionWorkingSetStats",
    "estimate_edge_bytes",
    "estimate_episode_bytes",
    "estimate_node_bytes",
]
