"""Short-TTL per-pod cache for Postgres session resolution on the auth hot path."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

from services.conductor_persistence import session_token_hash
from services.event_fanout import UserInvalidationEvent, register_deliver_observer

logger = logging.getLogger("hive.session_principal_cache")


def _cache_ttl_seconds() -> float:
    raw = os.getenv("CONDUCTOR_SESSION_CACHE_TTL_S", "8").strip()
    try:
        parsed = float(raw)
    except ValueError:
        parsed = 8.0
    return max(0.0, min(parsed, 60.0))


def _max_entries() -> int:
    raw = os.getenv("CONDUCTOR_SESSION_CACHE_MAX_ENTRIES", "4096").strip()
    try:
        parsed = int(raw)
    except ValueError:
        parsed = 4096
    return max(64, min(parsed, 65536))


@dataclass(slots=True)
class CachedPrincipal:
    principal: dict[str, Any]
    session: dict[str, Any]
    user_payload: dict[str, Any]
    user_active: bool
    cached_at: float
    read_id: int = 0


@dataclass(frozen=True, slots=True)
class ReadStamp:
    """What a request knew when it began resolving a session.

    ``epoch`` counts the evictions and flushes the cache had seen by then, and
    ``started_at`` is the time before any lookup or database read. A request
    hands the stamp back with its ``put``; the cache stores nothing if an
    eviction has happened in between, because the request may be holding what
    that eviction was meant to remove.
    """

    epoch: int
    started_at: float


class SessionPrincipalCache:
    """Bounded TTL cache keyed by ``token_hash`` with user-scoped eviction.

    An entry's age counts from the moment the request that read it from the
    database began, so it is never counted younger than its data. Serving or
    refreshing an entry never makes it younger, so every session is read from
    the database again at least once per TTL however busy it is. A TTL of zero
    turns the cache off.

    An eviction (of a session, of a user, or a flush) that lands while a request
    is between its lookup and its ``put`` is not lost: the request carries a
    :class:`ReadStamp` and the cache refuses the write when the stamp is out of
    date, so a principal read before a revocation is never stored after it.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._entries: OrderedDict[str, CachedPrincipal] = OrderedDict()
        self._user_index: dict[str, set[str]] = {}
        self._ttl = _cache_ttl_seconds()
        self._max_entries = _max_entries()
        self._epoch = 0
        self._reads = 0

    def begin_read(self) -> ReadStamp:
        """Stamp a request that is about to look a session up and maybe read it."""
        with self._lock:
            return ReadStamp(self._epoch, time.monotonic())

    def configure_ttl(self, ttl_seconds: float) -> None:
        """Set the TTL (0 to 60 seconds). Zero turns the cache off and empties it."""
        with self._lock:
            self._ttl = max(0.0, min(float(ttl_seconds), 60.0))
            if self._ttl <= 0:
                self._epoch += 1
                self._entries.clear()
                self._user_index.clear()

    def get(self, session_id: str) -> CachedPrincipal | None:
        if not session_id:
            return None
        key = session_token_hash(session_id)
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self._ttl <= 0 or (now - entry.cached_at) > self._ttl:
                self._remove_locked(key)
                return None
            self._entries.move_to_end(key)
            return entry

    def put(
        self,
        session_id: str,
        *,
        principal: dict[str, Any],
        session: dict[str, Any],
        user_payload: dict[str, Any],
        user_active: bool,
        user_id: str,
        stamp: ReadStamp | None = None,
        served: CachedPrincipal | None = None,
    ) -> None:
        """Store one resolved session.

        ``stamp`` is the :meth:`begin_read` stamp taken before the request first
        looked the session up. If any eviction or flush has happened since,
        nothing is stored. Without a stamp the write is not guarded.

        ``served`` is the entry this request was served from the cache, or
        ``None`` when the session and user were just read from the database.
        A write-back only refreshes the contents of that same entry and keeps
        its age; if it is no longer the entry stored (expired, evicted, or
        replaced by a newer database read), nothing is stored.
        """
        if not session_id:
            return
        key = session_token_hash(session_id)
        now = time.monotonic()
        with self._lock:
            if self._ttl <= 0:
                self._remove_locked(key)
                return
            if stamp is not None and stamp.epoch != self._epoch:
                return
            age = self._age_of_write_locked(key, now, stamp, served)
            if age is None:
                return
            cached_at, read_id = age
            if key in self._entries:
                self._remove_locked(key)
            while len(self._entries) >= self._max_entries:
                oldest_key, _ = self._entries.popitem(last=False)
                self._drop_from_user_index(oldest_key)
            self._entries[key] = CachedPrincipal(
                principal=principal,
                session=session,
                user_payload=dict(user_payload),
                user_active=user_active,
                cached_at=cached_at,
                read_id=read_id,
            )
            self._user_index.setdefault(user_id, set()).add(key)

    def _age_of_write_locked(
        self,
        key: str,
        now: float,
        stamp: ReadStamp | None,
        served: CachedPrincipal | None,
    ) -> tuple[float, int] | None:
        """Where a write comes from: ``(cached_at, read_id)``, or ``None`` to store nothing."""
        if served is None:
            self._reads += 1
            return (stamp.started_at if stamp is not None else now), self._reads
        existing = self._entries.get(key)
        if existing is not None and (now - existing.cached_at) > self._ttl:
            self._remove_locked(key)
            return None
        if existing is None or existing.read_id != served.read_id:
            return None
        return existing.cached_at, existing.read_id

    def evict_session(self, session_id: str) -> None:
        if not session_id:
            return
        key = session_token_hash(session_id)
        with self._lock:
            self._epoch += 1
            self._remove_locked(key)

    def evict_user(self, user_id: str) -> None:
        if not user_id:
            return
        with self._lock:
            self._epoch += 1
            keys = list(self._user_index.get(user_id, ()))
            for key in keys:
                self._remove_locked(key)

    def flush(self) -> None:
        with self._lock:
            self._epoch += 1
            self._entries.clear()
            self._user_index.clear()
        logger.info("session_principal_cache flushed")

    def _drop_from_user_index(self, token_hash: str) -> None:
        for user_id, keys in list(self._user_index.items()):
            keys.discard(token_hash)
            if not keys:
                self._user_index.pop(user_id, None)

    def _remove_locked(self, token_hash: str) -> None:
        self._entries.pop(token_hash, None)
        self._drop_from_user_index(token_hash)


_CACHE = SessionPrincipalCache()


def get_session_principal_cache() -> SessionPrincipalCache:
    return _CACHE


def _on_invalidation_event(event: UserInvalidationEvent) -> None:
    if event.event_type == "session.invalidated" or event.event_type == "permissions.changed":
        _CACHE.evict_user(event.user_id)


def wire_session_principal_cache() -> None:
    """Register LISTEN reconnect flush (deliver observer is registered at import)."""
    from services.event_fanout import register_listen_reconnect_observer

    register_listen_reconnect_observer(lambda: _CACHE.flush())


register_deliver_observer(_on_invalidation_event)
