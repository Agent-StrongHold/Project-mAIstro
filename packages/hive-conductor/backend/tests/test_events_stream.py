"""Behavioral tests for Phase 3 real-time SSE push (GET /v1/events/stream) and EventFanout.

Covers:
- 401 fail-closed on unauthenticated GET /v1/events/stream.
- Immediate unbuffered, uncompressed SSE delivery of compact invalidation frames
  (profile.updated, permissions.changed, session.invalidated) + initial
  `: connected` comment and periodic `: keepalive` heartbeats.
- Strict cross-user isolation (user B never receives user A's events).
- Bounded slow-consumer queues (drop-oldest, zero unbounded RAM growth) and
  zero subscriber leaks on disconnect.
- PostgresListenNotifyFanout SQL (LISTEN, pg_notify, user filtering, UNLISTEN
  on stop, reconnect handling, channel name injection rejection).
- RedisPubSubFanout and create_event_fanout tier selection / ImportError fallback.
- End-to-end invalidation publishing from /v1/profile (PUT/PATCH/DELETE),
  profile chat tools, /v1/auth/elevate, /v1/auth/users/{id}/permissions,
  revoke_task_elevation, and /v1/auth/logout.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from main import app
from routes import auth as auth_routes
from routes import events_stream as events_stream_routes
from services import chat_completion, event_fanout, profile_store
from services.event_fanout import (
    DEFAULT_PG_CHANNEL,
    InProcessFanout,
    PostgresListenNotifyFanout,
    RedisPubSubFanout,
    UserInvalidationEvent,
    create_event_fanout,
    set_event_fanout,
)
from starlette.requests import Request

pytestmark = [pytest.mark.contract("behavioral")]


@pytest.fixture(autouse=True)
def _fresh_event_fanout():
    """Install a fresh InProcessFanout for each test so subscriber maps stay isolated."""
    fanout = InProcessFanout()
    set_event_fanout(fanout)
    yield fanout
    set_event_fanout(None)


def _create_temp_user(user_id: str, username: str, *, permissions: list[str] | None = None) -> str:
    """Create a real login-capable user in stores.users and return its plaintext password."""
    import stores

    from maistro.security.passwords import hash_password

    password = "EventStreamPass!123"
    stores.users[user_id] = stores.users._model_class(
        id=user_id,
        username=username,
        password_hash=hash_password(password),
        role="user",
        is_active=True,
        permissions=permissions or [],
        created_at=datetime.now(UTC),
    )
    return password


def _login_session_cookie(username: str, password: str) -> str:
    client = TestClient(app)
    resp = client.post("/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    cookie = resp.cookies.get("hive_session")
    assert cookie
    return str(cookie)


async def _open_asgi_sse_stream(
    *,
    session_cookie: str,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> tuple[
    asyncio.Task[None],
    asyncio.Event,
    asyncio.Queue[dict[str, Any]],
]:
    """Drive the real ASGI `app` over raw ASGI scope so SSE chunks stream live."""
    disconnect = asyncio.Event()
    messages: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

    async def _receive() -> dict[str, Any]:
        await disconnect.wait()
        return {"type": "http.disconnect"}

    async def _send(message: dict[str, Any]) -> None:
        await messages.put(message)

    req_headers: list[tuple[bytes, bytes]] = [
        (b"cookie", f"hive_session={session_cookie}".encode()),
        (b"accept", b"text/event-stream"),
    ]
    if headers:
        req_headers.extend(headers)

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/v1/events/stream",
        "raw_path": b"/v1/events/stream",
        "query_string": b"",
        "headers": req_headers,
        "client": ("127.0.0.1", 50001),
        "server": ("127.0.0.1", 8101),
    }

    task = asyncio.create_task(app(scope, _receive, _send))
    return task, disconnect, messages


async def _next_body_chunk(messages: asyncio.Queue[dict[str, Any]], timeout: float = 2.0) -> str:
    while True:
        msg = await asyncio.wait_for(messages.get(), timeout=timeout)
        if msg["type"] == "http.response.body":
            body = msg.get("body", b"")
            if body:
                return body.decode("utf-8")


def _parse_sse_frame(frame: str) -> tuple[str, dict[str, Any]]:
    event_name = ""
    data_text = ""
    for line in frame.strip().splitlines():
        if line.startswith("event:"):
            event_name = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_text = line.split(":", 1)[1].strip()
    return event_name, json.loads(data_text)


# ---------------------------------------------------------------------------
# 1. Authentication & Live SSE Framing
# ---------------------------------------------------------------------------


class TestEventsStreamAuthAndFraming:
    def test_unauthenticated_stream_returns_401(self) -> None:
        client = TestClient(app)
        resp = client.get("/v1/events/stream")
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Authentication required"

    def test_invalid_session_cookie_returns_401(self) -> None:
        client = TestClient(app)
        client.cookies.set("hive_session", "nonexistent-token")
        resp = client.get("/v1/events/stream")
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_authenticated_sse_streams_compact_frames_unbuffered_and_uncompressed(
        self, _fresh_event_fanout: InProcessFanout
    ) -> None:
        session_cookie = _login_session_cookie("testuser", "testpass")
        task, disconnect, messages = await _open_asgi_sse_stream(
            session_cookie=session_cookie,
            headers=[(b"accept-encoding", b"gzip")],
        )
        try:
            start_msg = await asyncio.wait_for(messages.get(), timeout=2.0)
            assert start_msg["type"] == "http.response.start"
            assert start_msg["status"] == 200
            resp_headers = {k.lower(): v for k, v in start_msg["headers"]}
            assert resp_headers[b"content-type"].startswith(b"text/event-stream")
            assert resp_headers[b"cache-control"] == b"no-cache"
            assert resp_headers[b"x-accel-buffering"] == b"no"
            assert b"content-encoding" not in resp_headers

            # Initial connected comment arrives immediately while stream stays open.
            first = await _next_body_chunk(messages)
            assert first == ": connected\n\n"
            assert not task.done()
            assert _fresh_event_fanout.subscriber_count("user") == 1

            # Publish all three invalidation event types for user "user".
            await _fresh_event_fanout.publish(
                UserInvalidationEvent(
                    event_type="profile.updated",
                    user_id="user",
                    version="4",
                    detail={"op": "patch", "field": "workspace_default_landing"},
                )
            )
            await _fresh_event_fanout.publish(
                UserInvalidationEvent(
                    event_type="permissions.changed",
                    user_id="user",
                    version="1",
                    detail={"action": "elevated", "task_id": "t-1"},
                )
            )
            await _fresh_event_fanout.publish(
                UserInvalidationEvent(
                    event_type="session.invalidated",
                    user_id="user",
                    detail={"reason": "logout"},
                )
            )

            received: list[tuple[str, dict[str, Any]]] = []
            for _ in range(3):
                chunk = await _next_body_chunk(messages)
                received.append(_parse_sse_frame(chunk))

            assert [name for name, _ in received] == [
                "profile.updated",
                "permissions.changed",
                "session.invalidated",
            ]
            assert received[0][1]["event_type"] == "profile.updated"
            assert received[0][1]["version"] == "4"
            assert received[0][1]["detail"] == {
                "op": "patch",
                "field": "workspace_default_landing",
            }
            assert received[1][1]["detail"] == {"action": "elevated", "task_id": "t-1"}
            assert received[2][1]["detail"] == {"reason": "logout"}
            # Compact payload check: no document blobs.
            for _, payload in received:
                assert len(json.dumps(payload)) < 256
        finally:
            disconnect.set()
            await asyncio.wait_for(task, timeout=2.0)

        # Disconnect cleaned up every subscriber queue.
        assert _fresh_event_fanout.subscriber_count("user") == 0
        assert _fresh_event_fanout.active_user_count() == 0

    @pytest.mark.asyncio
    async def test_keepalive_comment_emitted_when_idle(
        self, _fresh_event_fanout: InProcessFanout
    ) -> None:
        disconnected = False

        async def _receive() -> dict[str, Any]:
            await asyncio.sleep(30)
            return {"type": "http.disconnect"}

        req = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/v1/events/stream",
                "headers": [],
                "query_string": b"",
            },
            receive=_receive,
        )

        async def _is_disc() -> bool:
            return disconnected

        req.is_disconnected = _is_disc  # type: ignore[method-assign]

        gen = events_stream_routes._user_event_generator(
            user_id="user",
            request=req,
            fanout=_fresh_event_fanout,
            keepalive_seconds=0.05,
        )
        try:
            assert await asyncio.wait_for(anext(gen), timeout=1.0) == ": connected\n\n"
            assert await asyncio.wait_for(anext(gen), timeout=1.0) == ": keepalive\n\n"
        finally:
            disconnected = True
            await gen.aclose()

        assert _fresh_event_fanout.subscriber_count() == 0


# ---------------------------------------------------------------------------
# 2. Strict Cross-User Isolation & Bounded Queue / Cleanup Safety
# ---------------------------------------------------------------------------


class TestUserIsolationAndBoundedQueues:
    @pytest.mark.asyncio
    async def test_strict_cross_user_isolation_over_sse(
        self, _fresh_event_fanout: InProcessFanout
    ) -> None:
        import stores

        pw_a = _create_temp_user("sse-user-a", "sse_user_a")
        pw_b = _create_temp_user("sse-user-b", "sse_user_b")
        try:
            cookie_a = _login_session_cookie("sse_user_a", pw_a)
            cookie_b = _login_session_cookie("sse_user_b", pw_b)

            task_a, disc_a, msgs_a = await _open_asgi_sse_stream(session_cookie=cookie_a)
            task_b, disc_b, msgs_b = await _open_asgi_sse_stream(session_cookie=cookie_b)
            try:
                assert (await asyncio.wait_for(msgs_a.get(), timeout=2.0))["status"] == 200
                assert (await asyncio.wait_for(msgs_b.get(), timeout=2.0))["status"] == 200
                assert await _next_body_chunk(msgs_a) == ": connected\n\n"
                assert await _next_body_chunk(msgs_b) == ": connected\n\n"

                # Emit event strictly for user A.
                await _fresh_event_fanout.publish(
                    UserInvalidationEvent(
                        event_type="profile.updated",
                        user_id="sse-user-a",
                        version="9",
                    )
                )
                # User A receives it immediately.
                name_a, data_a = _parse_sse_frame(await _next_body_chunk(msgs_a))
                assert name_a == "profile.updated"
                assert data_a["version"] == "9"

                # User B MUST NOT receive user A's event.
                with pytest.raises(TimeoutError):
                    await _next_body_chunk(msgs_b, timeout=0.15)

                # Now emit for user B and confirm user B's own stream still works.
                await _fresh_event_fanout.publish(
                    UserInvalidationEvent(
                        event_type="permissions.changed",
                        user_id="sse-user-b",
                        version="2",
                    )
                )
                name_b, data_b = _parse_sse_frame(await _next_body_chunk(msgs_b))
                assert name_b == "permissions.changed"
                assert data_b["version"] == "2"
            finally:
                disc_a.set()
                disc_b.set()
                await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=2.0)

            assert _fresh_event_fanout.subscriber_count() == 0
            assert _fresh_event_fanout.active_user_count() == 0
        finally:
            stores.users.pop("sse-user-a", None)
            stores.users.pop("sse-user-b", None)

    @pytest.mark.asyncio
    async def test_slow_consumer_bounded_queue_drops_oldest_and_cleans_up_on_disconnect(
        self,
    ) -> None:
        fanout = InProcessFanout(max_queue_size=4)
        async with fanout.subscribe("slow-user") as queue:
            assert fanout.subscriber_count("slow-user") == 1
            for rev in range(1, 11):
                await fanout.publish(
                    UserInvalidationEvent(
                        event_type="profile.updated",
                        user_id="slow-user",
                        version=str(rev),
                    )
                )
            # Queue never grows beyond max_queue_size; oldest 6 were dropped.
            assert queue.qsize() == 4
            assert fanout.dropped_count == 6
            versions = [queue.get_nowait().version for _ in range(4)]
            assert versions == ["7", "8", "9", "10"]

        # Context exit removes subscriber and empty user bucket completely.
        assert fanout.subscriber_count("slow-user") == 0
        assert fanout.subscriber_count() == 0
        assert fanout.active_user_count() == 0

    def test_event_detail_is_bounded_never_carries_large_blobs(self) -> None:
        huge_detail = {f"key_{i}": "x" * 1000 for i in range(20)}
        ev = UserInvalidationEvent(
            event_type="profile.updated",
            user_id="u-1",
            version="v" * 200,
            detail=huge_detail,
        )
        assert len(ev.version) == 64
        assert len(ev.detail) == 8
        assert all(len(v) == 128 for v in ev.detail.values())


# ---------------------------------------------------------------------------
# 3. PostgresListenNotifyFanout & RedisPubSubFanout
# ---------------------------------------------------------------------------


class _FakeAsyncpgConnection:
    def __init__(self) -> None:
        self.executed: list[tuple[str, tuple[Any, ...]]] = []
        self.listeners: dict[str, list[Any]] = {}
        self.termination_listeners: list[Any] = []
        self.closed = False

    async def execute(self, sql: str, *args: Any) -> str:
        self.executed.append((sql, args))
        return "OK"

    async def add_listener(self, channel: str, callback: Any) -> None:
        self.listeners.setdefault(channel, []).append(callback)

    async def remove_listener(self, channel: str, callback: Any) -> None:
        if channel in self.listeners and callback in self.listeners[channel]:
            self.listeners[channel].remove(callback)

    def add_termination_listener(self, callback: Any) -> None:
        self.termination_listeners.append(callback)

    async def close(self) -> None:
        self.closed = True

    def simulate_notify(self, channel: str, payload: str) -> None:
        for cb in list(self.listeners.get(channel, [])):
            cb(self, 1234, channel, payload)

    def simulate_terminate(self) -> None:
        self.closed = True
        for cb in list(self.termination_listeners):
            cb(self)


class _FakeAsyncpgPool:
    def __init__(self, listener_conn: _FakeAsyncpgConnection) -> None:
        self.listener_conn = listener_conn
        self.published: list[tuple[str, tuple[Any, ...]]] = []

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        pool = self

        class _PooledConn:
            async def execute(self, sql: str, *args: Any) -> str:
                pool.published.append((sql, args))
                if sql.strip().lower().startswith("select pg_notify") and len(args) == 2:
                    pool.listener_conn.simulate_notify(str(args[0]), str(args[1]))
                return "SELECT 1"

        yield _PooledConn()


class TestPostgresAndRedisFanout:
    @pytest.mark.asyncio
    async def test_postgres_listen_notify_sql_filtering_and_unlisten_on_stop(self) -> None:
        conn = _FakeAsyncpgConnection()
        pool = _FakeAsyncpgPool(conn)

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            return conn

        fanout = PostgresListenNotifyFanout(
            database_url="postgresql://user:pass@localhost:5432/maistro",
            pool=pool,
            connect_fn=_connect,
        )
        await fanout.start()

        # Verify LISTEN SQL & listener registration.
        assert (f"LISTEN {DEFAULT_PG_CHANNEL}", ()) in conn.executed
        assert len(conn.listeners[DEFAULT_PG_CHANNEL]) == 1

        async with fanout.subscribe("alice") as q_alice, fanout.subscribe("bob") as q_bob:
            event = UserInvalidationEvent(
                event_type="profile.updated",
                user_id="alice",
                version="12",
                detail={"op": "put"},
            )
            await fanout.publish(event)

            # Verify parameterized pg_notify SQL via shared pool.
            assert len(pool.published) == 1
            sql, args = pool.published[0]
            assert sql == "SELECT pg_notify($1, $2)"
            assert args[0] == DEFAULT_PG_CHANNEL
            assert json.loads(args[1])["user_id"] == "alice"

            # Alice received it; Bob received NOTHING (strict user filtering).
            delivered = await asyncio.wait_for(q_alice.get(), timeout=1.0)
            assert delivered.event_type == "profile.updated"
            assert delivered.user_id == "alice"
            assert delivered.version == "12"
            assert q_bob.empty()

            # Malformed or unrelated-channel notifications are ignored safely.
            conn.simulate_notify(DEFAULT_PG_CHANNEL, "{not-valid-json")
            conn.simulate_notify("other_channel", event.to_wire_json())
            assert q_alice.empty()
            assert q_bob.empty()

        await fanout.stop()

        # Verify UNLISTEN SQL, listener removal, and dedicated connection close.
        assert (f"UNLISTEN {DEFAULT_PG_CHANNEL}", ()) in conn.executed
        assert conn.listeners[DEFAULT_PG_CHANNEL] == []
        assert conn.closed is True
        assert fanout.subscriber_count() == 0

    @pytest.mark.asyncio
    async def test_postgres_fanout_reconnects_after_connection_termination(self) -> None:
        conns: list[_FakeAsyncpgConnection] = []

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            c = _FakeAsyncpgConnection()
            conns.append(c)
            return c

        fanout = PostgresListenNotifyFanout(
            database_url="postgresql://user:pass@localhost:5432/maistro",
            connect_fn=_connect,
            reconnect_delay_seconds=0.05,
        )
        await fanout.start()
        assert len(conns) == 1

        conns[0].simulate_terminate()
        for _ in range(40):
            if len(conns) >= 2:
                break
            await asyncio.sleep(0.02)
        assert len(conns) == 2
        assert (f"LISTEN {DEFAULT_PG_CHANNEL}", ()) in conns[1].executed

        await fanout.stop()
        assert (f"UNLISTEN {DEFAULT_PG_CHANNEL}", ()) in conns[1].executed
        assert conns[1].closed is True

    def test_postgres_fanout_rejects_invalid_channel_name(self) -> None:
        with pytest.raises(ValueError, match="Invalid PostgreSQL LISTEN channel"):
            PostgresListenNotifyFanout(
                database_url="postgresql://localhost/db",
                channel="hive; DROP TABLE users;",
            )

    @pytest.mark.asyncio
    async def test_redis_pubsub_fanout_delivers_strictly_by_user_id_and_stops_cleanly(
        self,
    ) -> None:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        subscribed_channels: list[str] = []
        unsubscribed_channels: list[str] = []

        class _FakePubSub:
            async def subscribe(self, channel: str) -> None:
                subscribed_channels.append(channel)

            async def unsubscribe(self, channel: str) -> None:
                unsubscribed_channels.append(channel)

            async def listen(self) -> AsyncIterator[dict[str, Any]]:
                while True:
                    msg = await queue.get()
                    yield msg

            async def aclose(self) -> None:
                return None

        class _FakeRedisClient:
            def pubsub(self) -> _FakePubSub:
                return _FakePubSub()

            async def publish(self, channel: str, payload: str) -> int:
                await queue.put({"type": "message", "channel": channel, "data": payload})
                return 1

        fanout = RedisPubSubFanout(client=_FakeRedisClient())
        await fanout.start()
        assert subscribed_channels == ["hive:user_events"]

        async with fanout.subscribe("u1") as q1, fanout.subscribe("u2") as q2:
            await fanout.publish(
                UserInvalidationEvent(
                    event_type="permissions.changed",
                    user_id="u1",
                    version="3",
                )
            )
            got = await asyncio.wait_for(q1.get(), timeout=1.0)
            assert got.event_type == "permissions.changed"
            assert got.user_id == "u1"
            assert q2.empty()

        await fanout.stop()
        assert unsubscribed_channels == ["hive:user_events"]
        assert fanout.subscriber_count() == 0

    def test_create_event_fanout_tier_selection_and_redis_import_fallback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Laptop / SQLite default -> InProcessFanout
        assert isinstance(create_event_fanout(), InProcessFanout)
        assert isinstance(
            create_event_fanout(database_url="sqlite:///tmp/test.db"),
            InProcessFanout,
        )

        # Postgres URL -> PostgresListenNotifyFanout
        pg = create_event_fanout(database_url="postgresql://user:pass@db:5432/maistro")
        assert isinstance(pg, PostgresListenNotifyFanout)

        # REDIS_URL without redis installed -> clean ImportError fallback
        monkeypatch.setattr(event_fanout, "_redis_async", None)
        fallback_pg = create_event_fanout(
            database_url="postgresql://user:pass@db:5432/maistro",
            redis_url="redis://localhost:6379/0",
        )
        assert isinstance(fallback_pg, PostgresListenNotifyFanout)

        fallback_local = create_event_fanout(redis_url="redis://localhost:6379/0")
        assert isinstance(fallback_local, InProcessFanout)


# ---------------------------------------------------------------------------
# 4. Mutation Routes & Tools Emit Expected SSE Invalidations
# ---------------------------------------------------------------------------


class TestMutationRoutesEmitInvalidations:
    @pytest.mark.asyncio
    async def test_profile_put_patch_delete_emit_profile_updated(
        self,
        authed_client: TestClient,
        _fresh_event_fanout: InProcessFanout,
    ) -> None:
        profile_store.reset()
        async with (
            _fresh_event_fanout.subscribe("user") as q_user,
            _fresh_event_fanout.subscribe("admin") as q_admin,
        ):
            r_put = await asyncio.to_thread(
                authed_client.put,
                "/v1/profile",
                json={"preferences": {"name": "Blake"}},
            )
            assert r_put.status_code == 200
            ev_put = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev_put.event_type == "profile.updated"
            assert ev_put.user_id == "user"
            assert ev_put.detail.get("op") == "put"

            r_patch = await asyncio.to_thread(
                authed_client.patch,
                "/v1/profile",
                json={"field": "timezone", "value": "UTC"},
            )
            assert r_patch.status_code == 200
            ev_patch = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev_patch.event_type == "profile.updated"
            assert ev_patch.detail == {"op": "patch", "field": "timezone"}

            r_del = await asyncio.to_thread(authed_client.delete, "/v1/profile")
            assert r_del.status_code == 200
            ev_del = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev_del.event_type == "profile.updated"
            assert ev_del.detail.get("op") == "delete"

            # Admin received none of user's profile invalidations.
            assert q_admin.empty()

    @pytest.mark.asyncio
    async def test_profile_chat_tools_emit_profile_updated(
        self, _fresh_event_fanout: InProcessFanout
    ) -> None:
        profile_store.reset()
        async with _fresh_event_fanout.subscribe("chat-user") as q_user:
            res_set = await chat_completion._tool_profile_set(
                {"field": "name", "value": "Ada"}, "chat-user"
            )
            assert res_set["updated"] is True
            ev1 = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev1.event_type == "profile.updated"
            assert ev1.detail == {"op": "tool_set", "field": "name"}

            res_fav = await chat_completion._tool_favorite_model(
                {"model": "gpt-4o", "action": "add"}, "chat-user"
            )
            assert res_fav["updated"] is True
            ev2 = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev2.event_type == "profile.updated"
            assert ev2.detail.get("op") == "favorite_model"

            res_del = await chat_completion._tool_profile_delete({"field": "name"}, "chat-user")
            assert res_del["deleted"] is True
            ev3 = await asyncio.wait_for(q_user.get(), timeout=1.0)
            assert ev3.event_type == "profile.updated"
            assert ev3.detail == {"op": "tool_delete", "field": "name"}

    @pytest.mark.asyncio
    async def test_auth_permissions_elevate_revoke_and_logout_emit_events(
        self,
        admin_client: TestClient,
        _fresh_event_fanout: InProcessFanout,
    ) -> None:
        import stores

        pw = _create_temp_user("sse-auth-u", "sse_auth_u", permissions=[])
        try:
            client = TestClient(app)
            login_resp = await asyncio.to_thread(
                client.post,
                "/v1/auth/login",
                json={"username": "sse_auth_u", "password": pw},
            )
            assert login_resp.status_code == 200
            session_id = str(client.cookies.get("hive_session"))

            async with (
                _fresh_event_fanout.subscribe("sse-auth-u") as q_target,
                _fresh_event_fanout.subscribe("admin") as q_admin,
            ):
                # 1. Admin assigns permissions -> permissions.changed for sse-auth-u.
                r_assign = await asyncio.to_thread(
                    admin_client.patch,
                    "/v1/auth/users/sse-auth-u/permissions",
                    json={"permissions": ["rsi.execute"]},
                )
                assert r_assign.status_code == 200
                ev_assign = await asyncio.wait_for(q_target.get(), timeout=1.0)
                assert ev_assign.event_type == "permissions.changed"
                assert ev_assign.detail.get("action") == "permissions_assigned"

                # 2. User elevates -> permissions.changed for sse-auth-u.
                r_elev = await asyncio.to_thread(
                    client.post,
                    "/v1/auth/elevate",
                    json={
                        "password": pw,
                        "permissions": ["rsi.execute"],
                        "task_id": "sse-task-1",
                    },
                )
                assert r_elev.status_code == 200
                ev_elev = await asyncio.wait_for(q_target.get(), timeout=1.0)
                assert ev_elev.event_type == "permissions.changed"
                assert ev_elev.detail == {"action": "elevated", "task_id": "sse-task-1"}

                # 3. Task elevation revoked -> permissions.changed for sse-auth-u.
                auth_routes.revoke_task_elevation(session_id, "sse-task-1")
                ev_rev = await asyncio.wait_for(q_target.get(), timeout=1.0)
                assert ev_rev.event_type == "permissions.changed"
                assert ev_rev.detail == {
                    "action": "elevation_revoked",
                    "task_id": "sse-task-1",
                }

                # 4. User logs out -> session.invalidated for sse-auth-u.
                r_logout = await asyncio.to_thread(client.post, "/v1/auth/logout")
                assert r_logout.status_code == 200
                ev_logout = await asyncio.wait_for(q_target.get(), timeout=1.0)
                assert ev_logout.event_type == "session.invalidated"
                assert ev_logout.detail.get("reason") == "logout"

                # Admin never received sse-auth-u's events.
                assert q_admin.empty()
        finally:
            stores.users.pop("sse-auth-u", None)


# ---------------------------------------------------------------------------
# 5. Event validation, wire decoding, and stream edge cases
# ---------------------------------------------------------------------------


class TestInvalidationEventContract:
    def test_event_rejects_unknown_types_and_blank_users(self) -> None:
        with pytest.raises(ValueError, match="Unsupported event_type"):
            UserInvalidationEvent(event_type="document.body", user_id="u-1")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="user_id must be a non-empty string"):
            UserInvalidationEvent(event_type="profile.updated", user_id="   ")
        with pytest.raises(ValueError, match="user_id must be a non-empty string"):
            UserInvalidationEvent(event_type="profile.updated", user_id=7)  # type: ignore[arg-type]

    def test_event_normalizes_user_id_and_drops_blank_detail_keys(self) -> None:
        event = UserInvalidationEvent(
            event_type="profile.updated",
            user_id="  u-1  ",
            detail={"  ": "dropped", " op ": "put", "revision": 7},  # type: ignore[dict-item]
        )

        assert event.user_id == "u-1"
        assert event.detail == {"op": "put", "revision": "7"}

    def test_wire_payload_round_trips_and_client_frame_omits_the_user_id(self) -> None:
        event = UserInvalidationEvent(
            event_type="permissions.changed",
            user_id="u-1",
            version="4",
            ts=1_900_000_000.123456,
            detail={"action": "elevated"},
        )

        decoded = UserInvalidationEvent.from_wire_json(event.to_wire_json().encode("utf-8"))

        assert decoded is not None
        assert decoded.event_type == "permissions.changed"
        assert decoded.user_id == "u-1"
        assert decoded.version == "4"
        assert decoded.ts == 1_900_000_000.123
        assert decoded.detail == {"action": "elevated"}
        assert json.loads(event.to_client_json()) == {
            "event_type": "permissions.changed",
            "version": "4",
            "ts": 1_900_000_000.123,
            "detail": {"action": "elevated"},
        }

    @pytest.mark.parametrize(
        "payload",
        [
            "{not json",
            b"\xff\xfe",
            "[1, 2, 3]",
            '"just a string"',
            '{"event_type": "document.body", "user_id": "u-1"}',
            '{"event_type": "profile.updated"}',
            '{"event_type": "profile.updated", "user_id": "   "}',
            '{"event_type": "profile.updated", "user_id": 42}',
        ],
        ids=[
            "malformed-json",
            "undecodable-bytes",
            "array",
            "bare-string",
            "unknown-event-type",
            "missing-user",
            "blank-user",
            "non-text-user",
        ],
    )
    def test_untrusted_wire_payloads_that_are_not_events_decode_to_none(
        self, payload: str | bytes
    ) -> None:
        assert UserInvalidationEvent.from_wire_json(payload) is None

    def test_wire_payload_with_unusable_timestamp_or_detail_is_still_delivered(self) -> None:
        before = time.time()
        decoded = UserInvalidationEvent.from_wire_json(
            '{"event_type": "profile.updated", "user_id": "u-1", '
            '"ts": "yesterday", "detail": ["not", "a", "mapping"], "version": null}'
        )
        after = time.time()

        assert decoded is not None
        assert before <= decoded.ts <= after
        assert decoded.detail == {}
        assert decoded.version == ""


class TestStreamGeneratorEdges:
    @staticmethod
    def _request(disconnect_answers: list[bool]) -> Request:
        request = Request(
            {
                "type": "http",
                "method": "GET",
                "path": "/v1/events/stream",
                "headers": [],
                "query_string": b"",
            }
        )
        answers = iter(disconnect_answers)

        async def _is_disconnected() -> bool:
            return next(answers, True)

        request.is_disconnected = _is_disconnected  # type: ignore[method-assign]
        return request

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("", 25.0),
            ("12.5", 12.5),
            ("soon", 25.0),
            ("0.01", 1.0),
            ("86400", 300.0),
        ],
        ids=["unset", "configured", "unparseable", "floor", "ceiling"],
    )
    def test_keepalive_interval_is_read_from_the_environment_and_bounded(
        self, monkeypatch: pytest.MonkeyPatch, raw: str, expected: float
    ) -> None:
        monkeypatch.setenv("HIVE_EVENTS_KEEPALIVE_SECONDS", raw)

        assert events_stream_routes._keepalive_interval_seconds() == expected

    async def test_idle_stream_keeps_sending_keepalives_until_the_client_leaves(
        self, _fresh_event_fanout: InProcessFanout
    ) -> None:
        # Connected for two idle intervals, then gone when the third one elapses.
        request = self._request([False, False, False, False, False, True])

        frames = [
            frame
            async for frame in events_stream_routes._user_event_generator(
                user_id="user",
                request=request,
                fanout=_fresh_event_fanout,
                keepalive_seconds=0.02,
            )
        ]

        assert frames == [": connected\n\n", ": keepalive\n\n", ": keepalive\n\n"]
        assert _fresh_event_fanout.subscriber_count() == 0

    async def test_stream_never_frames_an_event_addressed_to_another_user(self) -> None:
        """Even a fanout that hands over a foreign event must not leak it."""
        queue: asyncio.Queue[UserInvalidationEvent] = asyncio.Queue()
        queue.put_nowait(
            UserInvalidationEvent(event_type="permissions.changed", user_id="someone-else")
        )
        queue.put_nowait(
            UserInvalidationEvent(event_type="profile.updated", user_id="user", version="9")
        )

        class _MisdeliveringFanout(InProcessFanout):
            @contextlib.asynccontextmanager
            async def subscribe(self, user_id: str) -> AsyncIterator[asyncio.Queue[Any]]:  # type: ignore[override]
                yield queue

        request = self._request([False, False, False, True])

        frames = [
            frame
            async for frame in events_stream_routes._user_event_generator(
                user_id="user",
                request=request,
                fanout=_MisdeliveringFanout(),
                keepalive_seconds=0.02,
            )
        ]

        assert frames[0] == ": connected\n\n"
        assert len(frames) == 2
        assert frames[1].startswith("event: profile.updated\n")
        assert "permissions.changed" not in "".join(frames)
        assert _parse_sse_frame(frames[1])[1]["version"] == "9"


# ---------------------------------------------------------------------------
# 6. Local hub robustness
# ---------------------------------------------------------------------------


class TestLocalHubRobustness:
    def test_queue_size_must_be_positive(self) -> None:
        with pytest.raises(ValueError, match="max_queue_size must be >= 1"):
            InProcessFanout(max_queue_size=0)

    async def test_blank_subscriber_is_refused(self) -> None:
        fanout = InProcessFanout()
        with pytest.raises(ValueError, match="user_id must be a non-empty string"):
            async with fanout.subscribe("   "):
                raise AssertionError("a blank subscriber must not be given a queue")
        assert fanout.subscriber_count() == 0

    async def test_failing_observer_does_not_block_delivery_or_later_observers(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        seen: list[str] = []

        def _broken(_event: UserInvalidationEvent) -> None:
            raise RuntimeError("observer bug")

        monkeypatch.setattr(event_fanout, "_deliver_observers", [])
        event_fanout.register_deliver_observer(_broken)
        event_fanout.register_deliver_observer(lambda event: seen.append(event.user_id))
        event_fanout.register_deliver_observer(_broken)  # registering twice adds nothing
        assert len(event_fanout._deliver_observers) == 2

        fanout = InProcessFanout()
        async with fanout.subscribe("u-1") as queue:
            await fanout.publish(UserInvalidationEvent(event_type="profile.updated", user_id="u-1"))

            assert queue.qsize() == 1
        assert seen == ["u-1"]

    def test_backends_report_their_tier(self) -> None:
        assert InProcessFanout().backend_kind == "in_process"
        postgres = PostgresListenNotifyFanout(
            database_url="postgresql://u:p@db/maistro", channel="hive_custom_events"
        )
        assert postgres.backend_kind == "postgres"
        assert postgres.channel == "hive_custom_events"
        assert postgres.dropped_count == 0
        assert postgres.active_user_count() == 0

    async def test_publish_from_another_thread_reaches_a_subscriber_on_the_serving_loop(
        self,
    ) -> None:
        fanout = InProcessFanout()
        async with fanout.subscribe("u-1") as queue:
            await asyncio.to_thread(
                fanout.publish_nowait,
                UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="3"),
            )

            delivered = await asyncio.wait_for(queue.get(), timeout=1.0)
        assert delivered.version == "3"


# ---------------------------------------------------------------------------
# 7. PostgreSQL LISTEN/NOTIFY lifecycle
# ---------------------------------------------------------------------------


class _AcquireContext:
    """What ``pool.acquire()`` returns: awaitable, and an async context manager."""

    def __init__(self, pool: _LendingPool) -> None:
        self._pool = pool
        self._conn: _FakeAsyncpgConnection | None = None

    async def _lend(self) -> _FakeAsyncpgConnection:
        conn = _FakeAsyncpgConnection()
        conn.pool = self._pool  # type: ignore[attr-defined]
        self._pool.lent.append(conn)
        return conn

    def __await__(self) -> Any:
        return self._lend().__await__()

    async def __aenter__(self) -> Any:
        pool = self._pool

        class _Publisher:
            async def execute(self, sql: str, *args: Any) -> str:
                pool.published.append((sql, args))
                for conn in pool.lent:
                    if conn not in pool.released:
                        conn.simulate_notify(str(args[0]), str(args[1]))
                return "SELECT 1"

        return _Publisher()

    async def __aexit__(self, *_exc: object) -> None:
        return None


class _LendingPool:
    """A pool that lends its own connections for LISTEN, as asyncpg's does."""

    def __init__(self) -> None:
        self.lent: list[_FakeAsyncpgConnection] = []
        self.released: list[_FakeAsyncpgConnection] = []
        self.published: list[tuple[str, tuple[Any, ...]]] = []

    def acquire(self) -> _AcquireContext:
        return _AcquireContext(self)

    async def release(self, conn: _FakeAsyncpgConnection) -> None:
        self.released.append(conn)


async def _until(condition: Any, *, timeout: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition was not reached in time")
        await asyncio.sleep(0.01)


class TestPostgresFanoutLifecycle:
    def test_fanout_needs_somewhere_to_listen(self) -> None:
        with pytest.raises(ValueError, match="requires database_url, pool, or connect_fn"):
            PostgresListenNotifyFanout()

    async def test_starting_twice_opens_one_listener(self) -> None:
        conns: list[_FakeAsyncpgConnection] = []

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            conns.append(_FakeAsyncpgConnection())
            return conns[-1]

        fanout = PostgresListenNotifyFanout(connect_fn=_connect)
        await fanout.start()
        await fanout.start()
        try:
            assert len(conns) == 1
        finally:
            await fanout.stop()

    async def test_listener_is_borrowed_from_the_pool_and_given_back_on_stop(self) -> None:
        pool = _LendingPool()
        fanout = PostgresListenNotifyFanout(pool=pool, channel="hive_pool_events")
        await fanout.start()
        assert len(pool.lent) == 1
        listener = pool.lent[0]
        assert ("LISTEN hive_pool_events", ()) in listener.executed

        async with fanout.subscribe("u-1") as queue:
            await fanout.publish(
                UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="2")
            )
            delivered = await asyncio.wait_for(queue.get(), timeout=1.0)
            assert delivered.version == "2"
            assert queue.empty()  # delivered once, by the notification

        await fanout.stop()

        assert pool.released == [listener]
        assert listener.closed is False  # a borrowed connection is returned, not closed
        assert ("UNLISTEN hive_pool_events", ()) in listener.executed

    async def test_dedicated_connection_is_opened_with_the_configured_dsn(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dialled: list[str] = []
        conn = _FakeAsyncpgConnection()

        async def _connect(dsn: str) -> _FakeAsyncpgConnection:
            dialled.append(dsn)
            return conn

        monkeypatch.setattr(event_fanout.asyncpg, "connect", _connect)
        fanout = PostgresListenNotifyFanout(database_url="postgresql://u:p@db:5432/maistro")

        await fanout.start()
        try:
            assert dialled == ["postgresql://u:p@db:5432/maistro"]
            # With no pool, NOTIFY goes out on the listening connection itself.
            await fanout.publish(
                UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="5")
            )
            sql, args = conn.executed[-1]
            assert sql == "SELECT pg_notify($1, $2)"
            assert args[0] == DEFAULT_PG_CHANNEL
            assert json.loads(args[1])["version"] == "5"
        finally:
            await fanout.stop()
        assert conn.closed is True

    async def test_failed_listen_closes_the_half_open_connection(self) -> None:
        class _RefusesListen(_FakeAsyncpgConnection):
            async def execute(self, sql: str, *args: Any) -> str:
                if sql.startswith("LISTEN"):
                    raise ConnectionError("server closed the connection")
                return await super().execute(sql, *args)

        conn = _RefusesListen()

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            return conn

        fanout = PostgresListenNotifyFanout(connect_fn=_connect)

        with pytest.raises(ConnectionError):
            await fanout.start()

        assert conn.closed is True
        assert conn.listeners[DEFAULT_PG_CHANNEL] == []
        await fanout.stop()

    async def test_notification_on_another_channel_is_ignored(self) -> None:
        conn = _FakeAsyncpgConnection()

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            return conn

        fanout = PostgresListenNotifyFanout(connect_fn=_connect)
        await fanout.start()
        try:
            async with fanout.subscribe("u-1") as queue:
                payload = UserInvalidationEvent(
                    event_type="profile.updated", user_id="u-1"
                ).to_wire_json()
                callback = conn.listeners[DEFAULT_PG_CHANNEL][0]

                callback(conn, 99, "some_other_channel", payload)
                assert queue.empty()

                callback(conn, 99, DEFAULT_PG_CHANNEL, payload)
                assert queue.qsize() == 1
        finally:
            await fanout.stop()

    async def test_while_the_listener_is_down_this_pods_own_events_still_reach_its_streams(
        self,
    ) -> None:
        conns: list[_FakeAsyncpgConnection] = []

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            conns.append(_FakeAsyncpgConnection())
            return conns[-1]

        # Without a pool there is nothing to NOTIFY through once the listener drops.
        solo = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=30.0)
        await solo.start()
        try:
            conns[0].simulate_terminate()
            async with solo.subscribe("u-1") as queue:
                await solo.publish(
                    UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="1")
                )
                assert queue.get_nowait().version == "1"
        finally:
            await solo.stop()

        # With a pool the NOTIFY still goes out for peers, and local streams are served too.
        listener = _FakeAsyncpgConnection()
        pool = _FakeAsyncpgPool(listener)

        async def _connect_pooled(_dsn: str) -> _FakeAsyncpgConnection:
            return listener

        pooled = PostgresListenNotifyFanout(
            pool=pool, connect_fn=_connect_pooled, reconnect_delay_seconds=30.0
        )
        await pooled.start()
        try:
            listener.simulate_terminate()
            listener.listeners.clear()  # a dead connection delivers nothing
            async with pooled.subscribe("u-1") as queue:
                await pooled.publish(
                    UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="2")
                )
                assert queue.get_nowait().version == "2"
            assert [sql for sql, _args in pool.published] == ["SELECT pg_notify($1, $2)"]
        finally:
            await pooled.stop()

    async def test_stale_connection_termination_does_not_open_another_listener(self) -> None:
        conns: list[_FakeAsyncpgConnection] = []

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            conns.append(_FakeAsyncpgConnection())
            return conns[-1]

        fanout = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=0.05)
        await fanout.start()
        try:
            conns[0].simulate_terminate()
            await _until(lambda: len(conns) == 2)

            # The first connection reports its termination a second time.
            conns[0].simulate_terminate()
            await asyncio.sleep(0.2)

            assert len(conns) == 2
        finally:
            await fanout.stop()

    async def test_stopping_abandons_a_pending_reconnect(self) -> None:
        conns: list[_FakeAsyncpgConnection] = []

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            conns.append(_FakeAsyncpgConnection())
            return conns[-1]

        # Stopped before the reconnect was even scheduled.
        early = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=0.05)
        await early.start()
        conns[0].simulate_terminate()
        await early.stop()

        # Stopped while the reconnect was waiting out its backoff.
        late = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=0.05)
        await late.start()
        conns[1].simulate_terminate()
        await asyncio.sleep(0.01)
        await late.stop()

        await asyncio.sleep(0.2)
        assert len(conns) == 2, "neither stopped fanout may dial again"

    async def test_reconnect_is_retried_with_backoff_and_observers_run_once_connected(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        conns: list[_FakeAsyncpgConnection] = []
        attempts = 0

        async def _connect(_dsn: str) -> _FakeAsyncpgConnection:
            nonlocal attempts
            attempts += 1
            if attempts == 2:
                raise ConnectionError("database is restarting")
            conns.append(_FakeAsyncpgConnection())
            return conns[-1]

        reconnected: list[str] = []

        def _broken() -> None:
            raise RuntimeError("observer bug")

        monkeypatch.setattr(event_fanout, "_listen_reconnect_observers", [])
        event_fanout.register_listen_reconnect_observer(_broken)
        event_fanout.register_listen_reconnect_observer(lambda: reconnected.append("flushed"))
        event_fanout.register_listen_reconnect_observer(_broken)  # no duplicate entry
        assert len(event_fanout._listen_reconnect_observers) == 2

        fanout = PostgresListenNotifyFanout(connect_fn=_connect, reconnect_delay_seconds=0.05)
        await fanout.start()
        try:
            with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
                conns[0].simulate_terminate()
                await _until(lambda: len(conns) == 2)

            assert attempts == 3
            assert "PostgreSQL LISTEN reconnect failed" in caplog.text
            assert "database is restarting" in caplog.text
            assert reconnected == ["flushed"]
            assert (f"LISTEN {DEFAULT_PG_CHANNEL}", ()) in conns[1].executed
        finally:
            await fanout.stop()


# ---------------------------------------------------------------------------
# 8. Redis pub/sub construction and reader robustness
# ---------------------------------------------------------------------------


class _ScriptedPubSub:
    def __init__(self, messages: list[Any], *, then_fail: bool = False) -> None:
        self._messages = messages
        self._then_fail = then_fail
        self.subscribed: list[str] = []
        self.closed = False

    async def subscribe(self, channel: str) -> None:
        self.subscribed.append(channel)

    async def unsubscribe(self, channel: str) -> None:
        raise ConnectionError("already disconnected")

    async def aclose(self) -> None:
        self.closed = True

    async def listen(self) -> AsyncIterator[Any]:
        for message in self._messages:
            yield message
        if self._then_fail:
            raise ConnectionError("redis went away")
        await asyncio.Event().wait()


class _ScriptedRedis:
    def __init__(self, pubsub: _ScriptedPubSub) -> None:
        self._pubsub = pubsub
        self.pubsub_calls = 0
        self.closed = False

    def pubsub(self) -> _ScriptedPubSub:
        self.pubsub_calls += 1
        return self._pubsub

    async def aclose(self) -> None:
        self.closed = True


class TestRedisFanoutRobustness:
    def test_fanout_needs_a_url_or_a_client(self) -> None:
        with pytest.raises(ValueError, match="redis_url or client is required"):
            RedisPubSubFanout()

    def test_url_without_the_redis_package_is_a_clear_import_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(event_fanout, "_redis_async", None)

        with pytest.raises(ImportError, match="optional 'redis' package"):
            RedisPubSubFanout("redis://cache:6379/0")

    async def test_client_built_from_a_url_is_owned_and_closed_on_stop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = _ScriptedRedis(_ScriptedPubSub([]))
        built: list[tuple[str, dict[str, Any]]] = []

        class _RedisModule:
            @staticmethod
            def from_url(url: str, **kwargs: Any) -> _ScriptedRedis:
                built.append((url, kwargs))
                return client

        monkeypatch.setattr(event_fanout, "_redis_async", _RedisModule)

        fanout = create_event_fanout(
            database_url="postgresql://u:p@db/maistro", redis_url="  redis://cache:6379/0  "
        )

        assert isinstance(fanout, RedisPubSubFanout)
        assert built == [("redis://cache:6379/0", {"decode_responses": True})]
        assert fanout.backend_kind == "redis"
        assert fanout.channel == "hive:user_events"

        await fanout.start()
        await fanout.start()
        assert client.pubsub_calls == 1
        await fanout.stop()

        assert client.closed is True

    async def test_supplied_client_is_left_open_on_stop(self) -> None:
        pubsub = _ScriptedPubSub([])
        client = _ScriptedRedis(pubsub)
        fanout = RedisPubSubFanout(client=client, channel="hive:custom")

        await fanout.start()
        assert pubsub.subscribed == ["hive:custom"]
        await fanout.stop()

        # A failing unsubscribe did not stop the pub/sub handle being closed.
        assert pubsub.closed is True
        assert client.closed is False

    async def test_reader_skips_what_is_not_an_event_and_delivers_what_is(self) -> None:
        good = UserInvalidationEvent(event_type="profile.updated", user_id="u-1", version="8")
        pubsub = _ScriptedPubSub(
            [
                {"type": "subscribe", "data": 1},
                "not-a-message",
                {"type": "message", "data": 12345},
                {"type": "message", "data": "{not json"},
                {"type": "message", "data": good.to_wire_json().encode("utf-8")},
            ]
        )
        fanout = RedisPubSubFanout(client=_ScriptedRedis(pubsub))

        async with fanout.subscribe("u-1") as queue:
            await fanout.start()
            delivered = await asyncio.wait_for(queue.get(), timeout=1.0)

            assert delivered.version == "8"
            assert queue.empty()
            assert fanout.dropped_count == 0
            assert fanout.active_user_count() == 1
        await fanout.stop()

    async def test_reader_failure_is_logged_and_does_not_escape(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fanout = RedisPubSubFanout(client=_ScriptedRedis(_ScriptedPubSub([], then_fail=True)))

        with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
            await fanout.start()
            await _until(lambda: "Redis pubsub reader stopped" in caplog.text)

        assert "redis went away" in caplog.text
        await fanout.stop()


# ---------------------------------------------------------------------------
# 9. publish_user_event / publish_user_event_async on a networked fanout
# ---------------------------------------------------------------------------


class _RecordingFanout:
    """A non-local fanout: publishing is a coroutine that must be scheduled."""

    def __init__(self, *, fail: bool = False) -> None:
        self.published: list[UserInvalidationEvent] = []
        self._fail = fail

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish(self, event: UserInvalidationEvent) -> None:
        if self._fail:
            raise ConnectionError("notify channel unavailable")
        self.published.append(event)

    def subscribe(self, user_id: str) -> Any:
        raise NotImplementedError


class TestPublishHelpers:
    @pytest.fixture(autouse=True)
    def _unbound_loop(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(event_fanout, "_bound_loop", None)

    async def test_blank_user_publishes_nothing(self) -> None:
        fanout = _RecordingFanout()
        set_event_fanout(fanout)

        await event_fanout.publish_user_event_async("profile.updated", "   ")
        event_fanout.publish_user_event("profile.updated", "")
        await asyncio.sleep(0)

        assert fanout.published == []

    async def test_unknown_event_type_is_logged_and_not_published(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fanout = _RecordingFanout()
        set_event_fanout(fanout)

        with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
            event_fanout.publish_user_event("document.body", "u-1")  # type: ignore[arg-type]
            await event_fanout.publish_user_event_async("document.body", "u-1")  # type: ignore[arg-type]
            await asyncio.sleep(0)

        assert fanout.published == []
        assert "event_fanout invalid event (document.body)" in caplog.text
        assert "event_fanout publish failed (document.body)" in caplog.text

    async def test_async_publish_failure_is_logged_not_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        set_event_fanout(_RecordingFanout(fail=True))

        with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
            await event_fanout.publish_user_event_async("session.invalidated", "u-1")

        assert "event_fanout publish failed (session.invalidated)" in caplog.text
        assert "notify channel unavailable" in caplog.text

    async def test_publish_on_the_serving_loop_is_scheduled_and_completes(self) -> None:
        fanout = _RecordingFanout()
        set_event_fanout(fanout)

        event_fanout.publish_user_event(
            "permissions.changed", "u-1", version="6", detail={"action": "elevated"}
        )
        assert fanout.published == []  # not run inline: the caller is never blocked
        await _until(lambda: len(fanout.published) == 1)

        event = fanout.published[0]
        assert (event.event_type, event.user_id, event.version) == (
            "permissions.changed",
            "u-1",
            "6",
        )
        assert event.detail == {"action": "elevated"}
        await _until(lambda: not event_fanout._background_tasks)

    async def test_scheduled_publish_failure_is_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        set_event_fanout(_RecordingFanout(fail=True))

        with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
            event_fanout.publish_user_event("session.invalidated", "u-1")
            await _until(lambda: "event_fanout publish failed" in caplog.text)

        assert "notify channel unavailable" in caplog.text
        assert not event_fanout._background_tasks

    async def test_publish_from_a_worker_thread_uses_the_bound_serving_loop(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        fanout = _RecordingFanout()
        set_event_fanout(fanout)
        event_fanout.bind_event_fanout_loop(asyncio.get_running_loop())

        await asyncio.to_thread(event_fanout.publish_user_event, "session.invalidated", "u-1")
        await _until(lambda: len(fanout.published) == 1)
        assert fanout.published[0].event_type == "session.invalidated"

        # A failure on the serving loop is reported from the thread-safe future.
        set_event_fanout(_RecordingFanout(fail=True))
        with caplog.at_level(logging.WARNING, logger="hive.event_fanout"):
            await asyncio.to_thread(event_fanout.publish_user_event, "session.invalidated", "u-2")
            await _until(lambda: "event_fanout publish failed" in caplog.text)

    async def test_publish_from_a_worker_thread_without_a_bound_loop_is_dropped(self) -> None:
        fanout = _RecordingFanout()
        set_event_fanout(fanout)
        event_fanout.bind_event_fanout_loop(None)

        await asyncio.to_thread(event_fanout.publish_user_event, "session.invalidated", "u-1")
        await asyncio.sleep(0.05)

        assert fanout.published == []
