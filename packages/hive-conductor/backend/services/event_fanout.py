"""Pluggable user-scoped invalidation event fanout for SSE push streams.

Supports three deployment tiers behind one ``EventFanout`` protocol:
- ``InProcessFanout``: zero-dependency local subscriber map (laptop / mini-PC).
- ``PostgresListenNotifyFanout``: dedicated ``asyncpg`` ``LISTEN`` connection +
  ``pg_notify`` over the shared pool (multi-pod Postgres deployments).
- ``RedisPubSubFanout``: optional high-scale pub/sub fast path when
  ``REDIS_URL`` is configured (clean ``ImportError`` fallback when ``redis``
  is not installed).

Events carry compact invalidation metadata ONLY (IDs, versions, tiny string
tags — never full document blobs) and are strictly isolated per ``user_id``.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

import asyncpg

try:
    import redis.asyncio as _redis_async  # type: ignore[import-not-found]
except ImportError:
    _redis_async = None

logger = logging.getLogger("hive.event_fanout")

UserEventType = Literal[
    "profile.updated",
    "session.invalidated",
    "permissions.changed",
]

VALID_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "profile.updated",
        "session.invalidated",
        "permissions.changed",
    }
)

DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE = 64
DEFAULT_PG_CHANNEL = "hive_user_events"
DEFAULT_REDIS_CHANNEL = "hive:user_events"

_PG_CHANNEL_RE = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")
_MAX_DETAIL_KEYS = 8
_MAX_DETAIL_KEY_LEN = 32
_MAX_DETAIL_VAL_LEN = 128


def _is_postgres_url(url: str | None) -> bool:
    if not url:
        return False
    return url.strip().lower().startswith(("postgresql://", "postgres://"))


def _sanitize_detail(detail: dict[str, str] | None) -> dict[str, str]:
    """Bound event detail to tiny string key/value tags (never document blobs)."""
    if not detail:
        return {}
    cleaned: dict[str, str] = {}
    for raw_key, raw_val in detail.items():
        if len(cleaned) >= _MAX_DETAIL_KEYS:
            break
        key = str(raw_key).strip()[:_MAX_DETAIL_KEY_LEN]
        if not key:
            continue
        cleaned[key] = str(raw_val)[:_MAX_DETAIL_VAL_LEN]
    return cleaned


@dataclass(frozen=True, slots=True)
class UserInvalidationEvent:
    """Compact user-scoped invalidation notice (IDs/versions only, never blobs)."""

    event_type: UserEventType
    user_id: str
    version: str = ""
    ts: float = field(default_factory=time.time)
    detail: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.event_type not in VALID_EVENT_TYPES:
            raise ValueError(f"Unsupported event_type: {self.event_type!r}")
        if not isinstance(self.user_id, str) or not self.user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        object.__setattr__(self, "user_id", self.user_id.strip())
        object.__setattr__(self, "version", str(self.version)[:64])
        object.__setattr__(self, "ts", float(self.ts))
        object.__setattr__(self, "detail", _sanitize_detail(self.detail))

    def to_wire_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "event_type": self.event_type,
            "user_id": self.user_id,
            "version": self.version,
            "ts": round(self.ts, 3),
        }
        if self.detail:
            payload["detail"] = dict(self.detail)
        return payload

    def to_wire_json(self) -> str:
        """Compact JSON for cross-pod pub/sub transports (PG NOTIFY / Redis)."""
        return json.dumps(self.to_wire_dict(), separators=(",", ":"), sort_keys=True)

    def to_client_json(self) -> str:
        """Compact JSON for SSE ``data:`` frames delivered to the owning user."""
        payload: dict[str, Any] = {
            "event_type": self.event_type,
            "version": self.version,
            "ts": round(self.ts, 3),
        }
        if self.detail:
            payload["detail"] = dict(self.detail)
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)

    @classmethod
    def from_wire_json(cls, raw: str | bytes) -> UserInvalidationEvent | None:
        """Safely decode a pub/sub payload, returning ``None`` if invalid."""
        # SECURITY-REVIEW: Untrusted pub/sub payload deserialization — strictly
        # validated against the fixed event_type allowlist and bounded string tags.
        try:
            text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
            parsed = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            return None
        if not isinstance(parsed, dict):
            return None
        event_type = parsed.get("event_type")
        user_id = parsed.get("user_id")
        if (
            event_type not in VALID_EVENT_TYPES
            or not isinstance(user_id, str)
            or not user_id.strip()
        ):
            return None
        raw_detail = parsed.get("detail")
        detail = raw_detail if isinstance(raw_detail, dict) else {}
        raw_ts = parsed.get("ts")
        try:
            ts = float(raw_ts) if raw_ts is not None else time.time()
        except (TypeError, ValueError):
            ts = time.time()
        return cls(
            event_type=event_type,  # type: ignore[arg-type]
            user_id=user_id,
            version=str(parsed.get("version") or ""),
            ts=ts,
            detail={str(k): str(v) for k, v in detail.items()},
        )


_deliver_observer_lock = threading.RLock()
_deliver_observers: list[Callable[[UserInvalidationEvent], None]] = []
_listen_reconnect_observer_lock = threading.RLock()
_listen_reconnect_observers: list[Callable[[], None]] = []


def register_deliver_observer(
    callback: Callable[[UserInvalidationEvent], None],
) -> None:
    """Register a hook invoked on every local invalidation delivery (SSE or not)."""
    with _deliver_observer_lock:
        if callback not in _deliver_observers:
            _deliver_observers.append(callback)


def register_listen_reconnect_observer(callback: Callable[[], None]) -> None:
    """Register a hook invoked after the PostgreSQL LISTEN connection reconnects."""
    with _listen_reconnect_observer_lock:
        if callback not in _listen_reconnect_observers:
            _listen_reconnect_observers.append(callback)


def _notify_deliver_observers(event: UserInvalidationEvent) -> None:
    with _deliver_observer_lock:
        observers = list(_deliver_observers)
    for callback in observers:
        try:
            callback(event)
        except Exception:
            logger.exception("event_fanout deliver observer failed")


def _notify_listen_reconnected() -> None:
    with _listen_reconnect_observer_lock:
        observers = list(_listen_reconnect_observers)
    for callback in observers:
        try:
            callback()
        except Exception:
            logger.exception("event_fanout listen reconnect observer failed")


def _enqueue_bounded(
    queue: asyncio.Queue[UserInvalidationEvent],
    event: UserInvalidationEvent,
) -> int:
    """Enqueue ``event`` onto a bounded queue, dropping the oldest item if full.

    Returns the number of dropped items (0 or 1). Slow consumers never cause
    unbounded pod memory growth and always retain the most recent invalidation.
    """
    dropped = 0
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
            dropped += 1
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
            dropped += 1
        with contextlib.suppress(asyncio.QueueFull):
            queue.put_nowait(event)
    return dropped


@dataclass(frozen=True, eq=False)
class _Subscription:
    queue: asyncio.Queue[UserInvalidationEvent]
    loop: asyncio.AbstractEventLoop


class _LocalSubscriberHub:
    """Thread-safe local fanout table keyed strictly by ``user_id``."""

    def __init__(self, *, max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE) -> None:
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be >= 1")
        self._max_queue_size = max_queue_size
        self._lock = threading.RLock()
        self._subscribers: dict[str, set[_Subscription]] = {}
        self._dropped_count = 0

    @property
    def max_queue_size(self) -> int:
        return self._max_queue_size

    @property
    def dropped_count(self) -> int:
        return self._dropped_count

    def subscriber_count(self, user_id: str | None = None) -> int:
        with self._lock:
            if user_id is not None:
                return len(self._subscribers.get(user_id, ()))
            return sum(len(subs) for subs in self._subscribers.values())

    def active_user_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    @asynccontextmanager
    async def subscribe(self, user_id: str) -> AsyncIterator[asyncio.Queue[UserInvalidationEvent]]:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("user_id must be a non-empty string")
        owner = user_id.strip()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[UserInvalidationEvent] = asyncio.Queue(maxsize=self._max_queue_size)
        sub = _Subscription(queue=queue, loop=loop)
        with self._lock:
            self._subscribers.setdefault(owner, set()).add(sub)
        try:
            yield queue
        finally:
            with self._lock:
                bucket = self._subscribers.get(owner)
                if bucket is not None:
                    bucket.discard(sub)
                    if not bucket:
                        self._subscribers.pop(owner, None)

    def _enqueue_and_track(
        self,
        queue: asyncio.Queue[UserInvalidationEvent],
        event: UserInvalidationEvent,
    ) -> None:
        dropped = _enqueue_bounded(queue, event)
        if dropped:
            self._dropped_count += dropped

    def deliver(self, event: UserInvalidationEvent) -> int:
        """Deliver ``event`` ONLY to local subscribers matching ``event.user_id``."""
        _notify_deliver_observers(event)
        with self._lock:
            targets = list(self._subscribers.get(event.user_id, ()))
        if not targets:
            return 0
        try:
            current_loop: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None

        delivered = 0
        for sub in targets:
            if current_loop is sub.loop:
                self._enqueue_and_track(sub.queue, event)
                delivered += 1
            elif sub.loop.is_running():
                try:
                    sub.loop.call_soon_threadsafe(self._enqueue_and_track, sub.queue, event)
                    delivered += 1
                except RuntimeError:
                    continue
        return delivered

    def clear(self) -> None:
        with self._lock:
            self._subscribers.clear()


@runtime_checkable
class EventFanout(Protocol):
    """Pluggable user-scoped invalidation fanout backend."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, event: UserInvalidationEvent) -> None: ...

    def subscribe(
        self, user_id: str
    ) -> AbstractAsyncContextManager[asyncio.Queue[UserInvalidationEvent]]: ...


class InProcessFanout:
    """Zero-dependency in-process fanout keyed by ``user_id`` (laptop / mini-PC default)."""

    def __init__(self, *, max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE) -> None:
        self._hub = _LocalSubscriberHub(max_queue_size=max_queue_size)
        self._started = False

    @property
    def backend_kind(self) -> str:
        return "in_process"

    @property
    def dropped_count(self) -> int:
        return self._hub.dropped_count

    def subscriber_count(self, user_id: str | None = None) -> int:
        return self._hub.subscriber_count(user_id)

    def active_user_count(self) -> int:
        return self._hub.active_user_count()

    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False
        self._hub.clear()

    async def publish(self, event: UserInvalidationEvent) -> None:
        self._hub.deliver(event)

    def publish_nowait(self, event: UserInvalidationEvent) -> None:
        """Non-blocking synchronous delivery for threadpool / sync route callers."""
        self._hub.deliver(event)

    def subscribe(
        self, user_id: str
    ) -> AbstractAsyncContextManager[asyncio.Queue[UserInvalidationEvent]]:
        return self._hub.subscribe(user_id)


class PostgresListenNotifyFanout:
    """Multi-pod SSE fanout over PostgreSQL ``LISTEN`` / ``pg_notify``."""

    def __init__(
        self,
        *,
        database_url: str | None = None,
        pool: Any | None = None,
        channel: str = DEFAULT_PG_CHANNEL,
        max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
        connect_fn: Callable[[str], Awaitable[Any]] | None = None,
        reconnect_delay_seconds: float = 1.0,
    ) -> None:
        if not _PG_CHANNEL_RE.fullmatch(channel):
            raise ValueError(f"Invalid PostgreSQL LISTEN channel name: {channel!r}")
        if not database_url and pool is None and connect_fn is None:
            raise ValueError(
                "PostgresListenNotifyFanout requires database_url, pool, or connect_fn"
            )
        self._database_url = database_url
        self._pool = pool
        self._channel = channel
        self._connect_fn = connect_fn
        self._reconnect_delay = max(0.05, reconnect_delay_seconds)
        self._hub = _LocalSubscriberHub(max_queue_size=max_queue_size)

        self._listener_conn: Any | None = None
        self._conn_from_pool = False
        self._running = False
        self._reconnect_task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def backend_kind(self) -> str:
        return "postgres"

    @property
    def channel(self) -> str:
        return self._channel

    @property
    def dropped_count(self) -> int:
        return self._hub.dropped_count

    def subscriber_count(self, user_id: str | None = None) -> int:
        return self._hub.subscriber_count(user_id)

    def active_user_count(self) -> int:
        return self._hub.active_user_count()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._loop = asyncio.get_running_loop()
        await self._connect_listener()

    async def _open_listener_connection(self) -> tuple[Any, bool]:
        if self._connect_fn is not None:
            conn = await self._connect_fn(self._database_url or "")
            return conn, False
        if self._database_url:
            conn = await asyncpg.connect(self._database_url)
            return conn, False
        if self._pool is not None:
            conn = await self._pool.acquire()
            return conn, True
        raise RuntimeError("No database_url or pool available for LISTEN connection")

    async def _connect_listener(self) -> None:
        conn, from_pool = await self._open_listener_connection()
        try:
            await conn.add_listener(self._channel, self._on_notification)
            await conn.execute(f"LISTEN {self._channel}")
            if hasattr(conn, "add_termination_listener"):
                conn.add_termination_listener(self._on_connection_terminated)
        except Exception:
            await self._close_connection(conn, from_pool=from_pool)
            raise
        self._listener_conn = conn
        self._conn_from_pool = from_pool

    async def _close_connection(self, conn: Any, *, from_pool: bool) -> None:
        with contextlib.suppress(Exception):
            await conn.remove_listener(self._channel, self._on_notification)
        with contextlib.suppress(Exception):
            await conn.execute(f"UNLISTEN {self._channel}")
        if from_pool and self._pool is not None:
            with contextlib.suppress(Exception):
                await self._pool.release(conn)
        else:
            with contextlib.suppress(Exception):
                await conn.close()

    def _on_connection_terminated(self, conn: Any) -> None:
        if conn is not self._listener_conn:
            return
        self._listener_conn = None
        self._conn_from_pool = False
        if not self._running:
            return
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._schedule_reconnect)

    def _schedule_reconnect(self) -> None:
        if not self._running:
            return
        if self._reconnect_task is not None and not self._reconnect_task.done():
            return
        self._reconnect_task = asyncio.create_task(self._reconnect_loop())

    async def _reconnect_loop(self) -> None:
        delay = self._reconnect_delay
        while self._running and self._listener_conn is None:
            try:
                await asyncio.sleep(delay)
                if not self._running:
                    return
                await self._connect_listener()
                logger.info("PostgreSQL LISTEN fanout reconnected on channel=%s", self._channel)
                _notify_listen_reconnected()
                return
            except asyncio.CancelledError:
                return
            except Exception as exc:
                logger.warning(
                    "PostgreSQL LISTEN reconnect failed on channel=%s (%s); retrying in %.1fs",
                    self._channel,
                    exc,
                    delay,
                )
                delay = min(delay * 2.0, 30.0)

    def _on_notification(
        self,
        _connection: Any,
        _pid: int,
        channel: str,
        payload: str,
    ) -> None:
        if channel != self._channel:
            return
        event = UserInvalidationEvent.from_wire_json(payload)
        if event is None:
            logger.debug("Ignored malformed PG notification on channel=%s", channel)
            return
        self._hub.deliver(event)

    async def publish(self, event: UserInvalidationEvent) -> None:
        payload = event.to_wire_json()
        if self._pool is not None:
            async with self._pool.acquire() as conn:
                await conn.execute("SELECT pg_notify($1, $2)", self._channel, payload)
        elif self._listener_conn is not None:
            await self._listener_conn.execute("SELECT pg_notify($1, $2)", self._channel, payload)
        else:
            self._hub.deliver(event)
            return
        # If the listener is temporarily disconnected while reconnecting, still
        # notify local subscribers so this pod does not drop its own mutations.
        if self._listener_conn is None:
            self._hub.deliver(event)

    async def stop(self) -> None:
        self._running = False
        task = self._reconnect_task
        self._reconnect_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        conn = self._listener_conn
        from_pool = self._conn_from_pool
        self._listener_conn = None
        self._conn_from_pool = False
        if conn is not None:
            await self._close_connection(conn, from_pool=from_pool)
        self._hub.clear()

    def subscribe(
        self, user_id: str
    ) -> AbstractAsyncContextManager[asyncio.Queue[UserInvalidationEvent]]:
        return self._hub.subscribe(user_id)


class RedisPubSubFanout:
    """Optional high-scale SSE fanout backed by Redis Pub/Sub (``REDIS_URL``)."""

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        channel: str = DEFAULT_REDIS_CHANNEL,
        max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
    ) -> None:
        if client is not None:
            self._client = client
            self._owns_client = False
        else:
            if not redis_url:
                raise ValueError("redis_url or client is required for RedisPubSubFanout")
            if _redis_async is None:
                raise ImportError(
                    "RedisPubSubFanout requires the optional 'redis' package "
                    "(install with `pip install redis`)."
                )
            self._client = _redis_async.from_url(redis_url, decode_responses=True)
            self._owns_client = True
        self._channel = channel
        self._hub = _LocalSubscriberHub(max_queue_size=max_queue_size)
        self._pubsub: Any | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._running = False

    @property
    def backend_kind(self) -> str:
        return "redis"

    @property
    def channel(self) -> str:
        return self._channel

    @property
    def dropped_count(self) -> int:
        return self._hub.dropped_count

    def subscriber_count(self, user_id: str | None = None) -> int:
        return self._hub.subscriber_count(user_id)

    def active_user_count(self) -> int:
        return self._hub.active_user_count()

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._pubsub = self._client.pubsub()
        await self._pubsub.subscribe(self._channel)
        self._reader_task = asyncio.create_task(self._read_loop())

    async def _read_loop(self) -> None:
        pubsub = self._pubsub
        if pubsub is None:
            return
        try:
            async for message in pubsub.listen():
                if not self._running:
                    break
                if not isinstance(message, dict) or message.get("type") != "message":
                    continue
                data = message.get("data")
                if not isinstance(data, (str, bytes)):
                    continue
                event = UserInvalidationEvent.from_wire_json(data)
                if event is not None:
                    self._hub.deliver(event)
        except asyncio.CancelledError:
            return
        except Exception as exc:
            if self._running:
                logger.warning("Redis pubsub reader stopped on channel=%s (%s)", self._channel, exc)

    async def publish(self, event: UserInvalidationEvent) -> None:
        await self._client.publish(self._channel, event.to_wire_json())

    async def stop(self) -> None:
        self._running = False
        task = self._reader_task
        self._reader_task = None
        if task is not None and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        pubsub = self._pubsub
        self._pubsub = None
        if pubsub is not None:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(self._channel)
            with contextlib.suppress(Exception):
                await pubsub.aclose()
        if self._owns_client and hasattr(self._client, "aclose"):
            with contextlib.suppress(Exception):
                await self._client.aclose()
        self._hub.clear()

    def subscribe(
        self, user_id: str
    ) -> AbstractAsyncContextManager[asyncio.Queue[UserInvalidationEvent]]:
        return self._hub.subscribe(user_id)


def create_event_fanout(
    *,
    database_url: str | None = None,
    pool: Any | None = None,
    redis_url: str | None = None,
    max_queue_size: int = DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE,
) -> EventFanout:
    """Select the event fanout backend matching the configured deployment tier."""
    if redis_url and redis_url.strip():
        if _redis_async is not None:
            return RedisPubSubFanout(
                redis_url=redis_url.strip(),
                max_queue_size=max_queue_size,
            )
        logger.warning(
            "REDIS_URL is configured but the optional 'redis' package is not installed; "
            "falling back to %s fanout",
            "PostgreSQL LISTEN/NOTIFY"
            if (_is_postgres_url(database_url) or pool is not None)
            else "in-process",
        )
    if _is_postgres_url(database_url) or pool is not None:
        return PostgresListenNotifyFanout(
            database_url=database_url,
            pool=pool,
            max_queue_size=max_queue_size,
        )
    return InProcessFanout(max_queue_size=max_queue_size)


_fanout_lock = threading.RLock()
_fanout: EventFanout | None = None
_bound_loop: asyncio.AbstractEventLoop | None = None
_background_tasks: set[asyncio.Task[None]] = set()


def get_event_fanout() -> EventFanout:
    """Return the active process-wide ``EventFanout`` (defaults to ``InProcessFanout``)."""
    global _fanout
    with _fanout_lock:
        if _fanout is None:
            _fanout = InProcessFanout()
        return _fanout


def set_event_fanout(fanout: EventFanout | None) -> EventFanout:
    """Install ``fanout`` as the active singleton (or reset to a fresh ``InProcessFanout``)."""
    global _fanout
    with _fanout_lock:
        _fanout = fanout if fanout is not None else InProcessFanout()
        return _fanout


def bind_event_fanout_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Bind the FastAPI event loop so sync threadpool routes can publish asynchronously."""
    global _bound_loop
    with _fanout_lock:
        _bound_loop = loop


def _log_publish_future(fut: Any, event_type: str) -> None:
    with contextlib.suppress(asyncio.CancelledError):
        exc = fut.exception()
        if exc is not None:
            logger.warning("event_fanout publish failed (%s): %s", event_type, exc)


def _track_task(task: asyncio.Task[None], event_type: str) -> None:
    _background_tasks.add(task)

    def _done(t: asyncio.Task[None]) -> None:
        _background_tasks.discard(t)
        _log_publish_future(t, event_type)

    task.add_done_callback(_done)


def _apply_in_this_process(fanout: EventFanout, event: UserInvalidationEvent) -> None:
    """Let this process's observers act on an event it is about to publish.

    A shared fanout reaches the publishing pod only when the notice comes back
    on its own LISTEN connection. The route does not wait for that, and it never
    happens if the publish itself fails, so without this the pod that just
    changed a permission or revoked an elevation would keep honouring a cached
    copy of the old one. The observers (the session principal cache) run now;
    they run again on the echo, which is harmless because eviction is
    idempotent. In-process fanout delivers synchronously, so it needs no help.
    """
    if not isinstance(fanout, InProcessFanout):
        _notify_deliver_observers(event)


async def publish_user_event_async(
    event_type: UserEventType,
    user_id: str,
    *,
    version: str = "",
    detail: dict[str, str] | None = None,
) -> None:
    """Publish a compact user-scoped invalidation event from async handlers."""
    if not user_id or not user_id.strip():
        return
    try:
        event = UserInvalidationEvent(
            event_type=event_type,
            user_id=user_id,
            version=version,
            detail=detail or {},
        )
        fanout = get_event_fanout()
        _apply_in_this_process(fanout, event)
        await fanout.publish(event)
    except Exception as exc:
        logger.warning("event_fanout publish failed (%s): %s", event_type, exc)


def publish_user_event(
    event_type: UserEventType,
    user_id: str,
    *,
    version: str = "",
    detail: dict[str, str] | None = None,
) -> None:
    """Safe, non-blocking invalidation publisher for both sync ``def`` and ``async`` callers."""
    if not user_id or not user_id.strip():
        return
    try:
        event = UserInvalidationEvent(
            event_type=event_type,
            user_id=user_id,
            version=version,
            detail=detail or {},
        )
    except Exception as exc:
        logger.warning("event_fanout invalid event (%s): %s", event_type, exc)
        return

    fanout = get_event_fanout()
    if isinstance(fanout, InProcessFanout):
        fanout.publish_nowait(event)
        return
    _apply_in_this_process(fanout, event)

    try:
        running_loop = asyncio.get_running_loop()
    except RuntimeError:
        running_loop = None

    if running_loop is not None:
        task = running_loop.create_task(fanout.publish(event))
        _track_task(task, event_type)
        return

    with _fanout_lock:
        target_loop = _bound_loop
    if target_loop is not None and target_loop.is_running():
        fut = asyncio.run_coroutine_threadsafe(fanout.publish(event), target_loop)
        fut.add_done_callback(lambda f: _log_publish_future(f, event_type))
        return

    logger.debug(
        "event_fanout skipped sync publish (%s): no running event loop bound",
        event_type,
    )


__all__ = [
    "DEFAULT_PG_CHANNEL",
    "DEFAULT_REDIS_CHANNEL",
    "DEFAULT_SUBSCRIBER_QUEUE_MAXSIZE",
    "VALID_EVENT_TYPES",
    "EventFanout",
    "InProcessFanout",
    "PostgresListenNotifyFanout",
    "RedisPubSubFanout",
    "UserEventType",
    "UserInvalidationEvent",
    "bind_event_fanout_loop",
    "create_event_fanout",
    "get_event_fanout",
    "publish_user_event",
    "publish_user_event_async",
    "register_deliver_observer",
    "register_listen_reconnect_observer",
    "set_event_fanout",
]
