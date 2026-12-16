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
