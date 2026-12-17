"""Session resolution and request authorization on the PostgreSQL deployment tier.

When the process stores are bound to ``PostgresConductorBackend`` the auth
middleware takes its async path: the session and its account are loaded with
one joined query, the result is held briefly in the per-pod principal cache,
and activity is slid with a conditional update. These tests drive that path —
through ``get_current_user_async`` and through the real ASGI app — against an
in-process PostgreSQL double, and check the refusals as closely as the grants.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import stores
from middleware.auth import AuthMiddleware, resolve_principal_async
from routes import auth as auth_routes
from services import session_principal_cache as cache_mod
from services import username_registry
from services.conductor_persistence import StoredSessionTokenHash, session_token_hash
from services.event_fanout import (
    InProcessFanout,
    UserInvalidationEvent,
    bind_event_fanout_loop,
    set_event_fanout,
)
from services.session_principal_cache import get_session_principal_cache

from maistro.security.passwords import hash_password

_TESTS = Path(__file__).resolve().parent
if str(_TESTS) not in sys.path:
    sys.path.insert(0, str(_TESTS))

from _scaling_pg_double import (  # noqa: E402
    PgConductor,
    make_account,
    pg_conductor,
    session_document,
)


@pytest.fixture
async def pg() -> AsyncIterator[PgConductor]:
    async with pg_conductor() as conductor:
        yield conductor


class _Now:
    """The server clock every session decision reads."""

    def __init__(self) -> None:
        self.value = auth_routes._session_now()

    def __call__(self) -> datetime:
        return self.value

    def advance(self, **delta: float) -> None:
        self.value += timedelta(**delta)


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> _Now:
    fake = _Now()
    monkeypatch.setattr(auth_routes, "_session_now", fake)
    return fake


class _CacheClock:
    def __init__(self) -> None:
        self.value = 5_000.0

    def __call__(self) -> float:
        return self.value


@pytest.fixture
def cache_clock(monkeypatch: pytest.MonkeyPatch) -> _CacheClock:
    fake = _CacheClock()
    monkeypatch.setattr(cache_mod.time, "monotonic", fake)
    return fake


@pytest.fixture
def fanout():
    """A fresh in-process fanout, so publishes reach only this test's observers."""
    installed = InProcessFanout()
    set_event_fanout(installed)
    yield installed
    set_event_fanout(None)


def _invalidate(event_type: str, user_id: str) -> None:
    """Deliver an invalidation the way a peer pod's notification arrives."""
    InProcessFanout().publish_nowait(
        UserInvalidationEvent(event_type=event_type, user_id=user_id)  # type: ignore[arg-type]
    )


# ---------------------------------------------------------------------------
# Resolving a session
# ---------------------------------------------------------------------------


async def test_live_session_resolves_to_its_accounts_principal(pg: PgConductor, now: _Now) -> None:
    account = make_account("u-alice", "alice", permissions=["dags.write"])
    session_id = await pg.login(account, "cookie-alice")

    principal = await auth_routes.get_current_user_async(session_id)

    assert principal is not None
    assert principal["id"] == "u-alice"
    assert principal["username"] == "alice"
    assert principal["role"] == "user"
    assert principal["permissions"] == ["dags.write"]
    assert principal["elevated_permissions"] == []
    policy = principal["session_policy"]
    assert policy["idle_expires_at"] == (now.value + timedelta(minutes=30)).isoformat()
    assert policy["absolute_expires_at"] == (now.value + timedelta(days=7)).isoformat()
    assert policy["effective_expires_at"] == policy["idle_expires_at"]


@pytest.mark.parametrize("session_id", [None, "", "cookie-nobody-issued"])
async def test_missing_and_unknown_session_ids_resolve_to_no_one(
    pg: PgConductor, session_id: str | None
) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    assert await auth_routes.get_current_user_async(session_id) is None
    assert await auth_routes.refresh_session_activity_async(session_id) is False


async def test_session_whose_account_row_is_gone_is_refused(pg: PgConductor) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    await pg.backend.delete("users", "u-alice")

    assert await auth_routes.get_current_user_async(session_id) is None


async def test_session_whose_account_document_is_unreadable_is_refused(pg: PgConductor) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    await pg.backend.put_raw("users", "u-alice", json.dumps({"username": "alice"}))

    assert await auth_routes.get_current_user_async(session_id) is None


async def test_idle_expired_session_is_refused_and_deleted(pg: PgConductor, now: _Now) -> None:
    account = make_account("u-alice", "alice")
    session_id = await pg.login(account, "cookie-alice")
    now.advance(minutes=30)

    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_row(session_id) is None


async def test_session_past_its_absolute_lifetime_is_refused_even_if_recently_active(
    pg: PgConductor, now: _Now
) -> None:
    account = make_account("u-alice", "alice")
    await pg.add_account(account)
    session_id = await pg.add_session(
        "cookie-alice",
        session_document(
            account,
            created_at=now.value - timedelta(days=7),
            last_activity_at=now.value - timedelta(seconds=5),
        ),
    )

    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_row(session_id) is None


async def test_deactivated_account_is_refused_and_its_session_deleted(pg: PgConductor) -> None:
    session_id = await pg.login(make_account("u-alice", "alice", is_active=False), "cookie-alice")

    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_row(session_id) is None


async def test_record_without_a_session_shape_is_refused_and_left_in_place(
    pg: PgConductor,
) -> None:
    """The sessions table also holds the setup markers; naming one must not evict it."""
    await pg.add_account(make_account("u-alice", "alice"))
    await pg.add_session("cookie-marker", {"completed_at": "2030-01-01T00:00:00+00:00"})
    # A row a different writer keyed to a real account, still without the shape.
    row = pg.session_row("cookie-marker")
    assert row is not None
    row["user_id"] = "u-alice"

    assert await auth_routes.get_current_user_async("cookie-marker") is None
    assert pg.session_row("cookie-marker") is not None


async def test_without_a_postgres_backend_the_shared_store_path_resolves_the_session() -> None:
    """Single-node deployments keep resolving through the in-process stores."""
    account = stores.users["user"]
    stores.sessions["cookie-single-node"] = session_document(account)
    try:
        principal = await auth_routes.get_current_user_async("cookie-single-node")

        assert principal is not None
        assert principal["id"] == "user"
        assert principal == auth_routes.get_current_user("cookie-single-node")
    finally:
        stores.sessions.pop("cookie-single-node", None)


# ---------------------------------------------------------------------------
# The principal cache in front of the database
# ---------------------------------------------------------------------------


async def test_repeat_resolution_inside_the_ttl_does_not_query_the_database_again(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    first = await auth_routes.get_current_user_async(session_id)
    assert pg.session_reads() == 1
    cache_clock.value += 3.0
    second = await auth_routes.get_current_user_async(session_id)

    assert pg.session_reads() == 1
    assert second == first


async def test_once_the_ttl_has_passed_the_session_is_read_from_the_database_again(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    account = make_account("u-alice", "alice")
    session_id = await pg.login(account, "cookie-alice")
    assert (await auth_routes.get_current_user_async(session_id))["role"] == "user"

    await pg.add_account(account.model_copy(update={"role": "admin"}))
    cache_clock.value += 8.5
    principal = await auth_routes.get_current_user_async(session_id)

    assert pg.session_reads() == 2
    assert principal is not None
    assert principal["role"] == "admin"


async def test_cached_session_still_expires_on_the_server_clock(
    pg: PgConductor, now: _Now, cache_clock: _CacheClock
) -> None:
    """A warm cache entry is not a second, longer session lifetime."""
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None

    now.advance(minutes=30)

    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_row(session_id) is None
    assert get_session_principal_cache().get(session_id) is None


async def test_session_invalidation_event_makes_a_revoked_session_stop_resolving(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    other_id = await pg.login(make_account("u-bob", "bob"), "cookie-bob")
    assert await auth_routes.get_current_user_async(session_id) is not None
    assert await auth_routes.get_current_user_async(other_id) is not None

    # A peer pod logs alice out: the row goes, and the notification follows.
    await pg.backend.delete_session(session_id)
    _invalidate("session.invalidated", "u-alice")

    assert await auth_routes.get_current_user_async(session_id) is None
    assert await auth_routes.refresh_session_activity_async(session_id) is False
    # Bob's cached principal was not disturbed by alice's invalidation.
    reads_before = pg.session_reads()
    assert await auth_routes.get_current_user_async(other_id) is not None
    assert pg.session_reads() == reads_before


async def test_permission_change_event_makes_the_next_request_see_the_new_grants(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    account = make_account("u-alice", "alice", permissions=["dags.write", "rsi.execute"])
    session_id = await pg.login(account, "cookie-alice")
    assert (await auth_routes.get_current_user_async(session_id))["permissions"] == [
        "dags.write",
        "rsi.execute",
    ]

    await pg.add_account(account.model_copy(update={"permissions": []}))
    _invalidate("permissions.changed", "u-alice")
    principal = await auth_routes.get_current_user_async(session_id)

    assert principal is not None
    assert principal["permissions"] == []


async def test_deactivation_seen_after_invalidation_refuses_and_deletes_the_session(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    account = make_account("u-alice", "alice")
    session_id = await pg.login(account, "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None

    await pg.add_account(account.model_copy(update={"is_active": False}))
    _invalidate("permissions.changed", "u-alice")

    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_row(session_id) is None


@pytest.mark.parametrize(
    "planted",
    [
        {"user_active": False},
        {"session": {"completed_at": "2030-01-01T00:00:00+00:00"}},
        {"user_payload": {"username": "alice"}},
    ],
    ids=["inactive-account", "not-a-session-record", "unreadable-account"],
)
async def test_unusable_cache_entry_is_refused_and_evicted(
    pg: PgConductor, planted: dict[str, Any]
) -> None:
    account = make_account("u-alice", "alice")
    session_id = await pg.login(account, "cookie-alice")
    entry: dict[str, Any] = {
        "principal": {"id": account.id},
        "session": session_document(account),
        "user_payload": account.model_dump(mode="json"),
        "user_active": True,
        "user_id": account.id,
        **planted,
    }
    cache = get_session_principal_cache()
    cache.put(session_id, **entry)

    assert await auth_routes.get_current_user_async(session_id) is None
    assert cache.get(session_id) is None
    assert pg.session_reads() == 0


# ---------------------------------------------------------------------------
# Sliding activity
# ---------------------------------------------------------------------------


async def test_activity_inside_the_write_interval_is_not_written(
    pg: PgConductor, now: _Now
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    issued = pg.session_row(session_id)["last_activity_at"]

    now.advance(seconds=59)
    assert await auth_routes.refresh_session_activity_async(session_id) is True

    assert pg.session_row(session_id)["last_activity_at"] == issued
    assert not any(sql.startswith("UPDATE conductor_sessions") for sql in pg.hub.sql_log)


async def test_activity_after_the_write_interval_slides_the_idle_deadline(
    pg: PgConductor, now: _Now
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    now.advance(seconds=61)
    principal = await auth_routes.get_current_user_async(session_id, refresh_activity=True)

    row = pg.session_row(session_id)
    assert row["last_activity_at"] == now.value.timestamp()
    assert row["payload"]["last_activity_at"] == now.value.isoformat()
    assert row["expires_at"] == (now.value + timedelta(minutes=30)).timestamp()
    assert principal is not None
    assert (
        principal["session_policy"]["idle_expires_at"]
        == (now.value + timedelta(minutes=30)).isoformat()
    )


async def test_activity_already_recorded_by_another_pod_is_not_overwritten(
    pg: PgConductor, now: _Now, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None

    now.advance(seconds=90)
    # While this pod served from its cache, a peer recorded activity 10s ago.
    peer_activity = now.value - timedelta(seconds=10)
    row = pg.session_row(session_id)
    row["last_activity_at"] = peer_activity.timestamp()
    row["payload"]["last_activity_at"] = peer_activity.isoformat()

    assert await auth_routes.refresh_session_activity_async(session_id) is True
    assert pg.session_row(session_id)["last_activity_at"] == peer_activity.timestamp()


async def test_activity_recorded_by_another_pod_is_what_this_request_is_served(
    pg: PgConductor, now: _Now, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None

    now.advance(seconds=90)
    peer_activity = now.value - timedelta(seconds=10)
    row = pg.session_row(session_id)
    row["last_activity_at"] = peer_activity.timestamp()
    row["payload"]["last_activity_at"] = peer_activity.isoformat()

    principal = await auth_routes.get_current_user_async(session_id, refresh_activity=True)

    # The idle deadline follows the peer's newer activity, not this pod's older copy.
    assert principal is not None
    assert (
        principal["session_policy"]["idle_expires_at"]
        == (peer_activity + timedelta(minutes=30)).isoformat()
    )


async def test_a_session_ended_by_another_pod_is_not_served_when_activity_is_recorded(
    pg: PgConductor, now: _Now, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None
    cache = get_session_principal_cache()
    assert cache.get(session_id) is not None

    now.advance(seconds=90)
    # A peer pod signed the session out and this pod has not heard yet.
    await pg.backend.delete_session(session_id)

    assert await auth_routes.refresh_session_activity_async(session_id) is False
    assert cache.get(session_id) is None
    assert await auth_routes.get_current_user_async(session_id) is None


async def test_a_session_ended_between_the_read_and_the_activity_write_is_not_cached(
    pg: PgConductor, now: _Now, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    now.advance(seconds=90)
    real_touch = pg.backend.touch_session_activity

    async def _touch_after_the_row_is_gone(*args: Any, **kwargs: Any) -> bool:
        await pg.backend.delete_session(session_id)
        return await real_touch(*args, **kwargs)

    monkeypatch.setattr(pg.backend, "touch_session_activity", _touch_after_the_row_is_gone)

    assert await auth_routes.refresh_session_activity_async(session_id) is False
    assert get_session_principal_cache().get(session_id) is None


async def test_resolving_without_refresh_never_touches_activity(pg: PgConductor, now: _Now) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    issued = pg.session_row(session_id)["last_activity_at"]

    now.advance(minutes=10)
    assert await auth_routes.get_current_user_async(session_id) is not None

    assert pg.session_row(session_id)["last_activity_at"] == issued


# ---------------------------------------------------------------------------
# resolve_principal_async
# ---------------------------------------------------------------------------


async def test_principal_is_resolved_from_cookie_or_bearer_and_not_without_either(
    pg: PgConductor,
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    from_cookie = await resolve_principal_async({"hive_session": session_id}, None)
    from_bearer = await resolve_principal_async({}, f"Bearer {session_id}")

    assert from_cookie is not None and from_cookie["id"] == "u-alice"
    assert from_bearer == from_cookie
    assert await resolve_principal_async({}, None) is None
    assert await resolve_principal_async({}, f"Basic {session_id}") is None


async def test_database_failure_during_resolution_is_not_an_authenticated_request(
    pg: PgConductor,
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    pg.pool.failing_statement = "JOIN conductor_users"

    assert await resolve_principal_async({"hive_session": session_id}, None) is None
    async with pg.client(session_id) as client:
        response = await client.get("/v1/profile")
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


# ---------------------------------------------------------------------------
# The middleware, through the real application
# ---------------------------------------------------------------------------


async def test_request_without_a_session_is_refused(pg: PgConductor) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    async with pg.client() as client:
        anonymous = await client.get("/v1/profile")
    async with pg.client("cookie-forged") as client:
        forged = await client.get("/v1/profile")

    assert anonymous.status_code == 401
    assert anonymous.json() == {"detail": "Authentication required"}
    assert forged.status_code == 401


async def test_request_with_a_live_session_reaches_the_route(pg: PgConductor) -> None:
    account = make_account("u-alice", "alice", permissions=["dags.write"])
    session_id = await pg.login(account, "cookie-alice")

    async with pg.client(session_id) as client:
        by_cookie = await client.get("/v1/auth/capabilities")
    async with pg.client() as client:
        by_bearer = await client.get(
            "/v1/profile", headers={"Authorization": f"Bearer {session_id}"}
        )

    assert by_cookie.status_code == 200
    assert by_cookie.json()["role"] == "user"
    assert by_cookie.json()["assigned_permissions"] == ["dags.write"]
    assert by_bearer.status_code == 200


async def test_public_routes_and_preflight_need_no_session(pg: PgConductor) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    async with pg.client() as client:
        health = await client.get("/health")
        status = await client.get("/v1/setup/status")
        whoami = await client.get("/v1/auth/whoami")
        preflight = await client.options(
            "/v1/profile",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert health.status_code == 200
    assert status.status_code == 200
    assert status.json()["setup_complete"] is True
    assert whoami.status_code == 200
    assert whoami.json()["authenticated"] is False
    assert preflight.status_code == 200


async def test_setup_wizard_routes_require_a_session_once_an_account_exists(
    pg: PgConductor,
) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    async with pg.client() as client:
        questions = await client.get("/v1/setup/questions")
        models = await client.get("/v1/settings/models")

    assert questions.status_code == 401
    assert models.status_code == 401


async def test_admin_session_is_kept_out_of_chat(pg: PgConductor) -> None:
    session_id = await pg.login(make_account("u-root", "root", role="admin"), "cookie-root")

    async with pg.client(session_id) as client:
        response = await client.get("/v1/chat/sessions")

    assert response.status_code == 403
    assert "Admin account cannot use chat" in response.json()["detail"]


async def test_persona_wide_feedback_is_for_admins_only(pg: PgConductor) -> None:
    user_session = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    admin_session = await pg.login(make_account("u-root", "root", role="admin"), "cookie-root")
    path = "/v1/workspaces/persona-templates/any-persona/feedback"

    async with pg.client(user_session) as client:
        as_user = await client.get(path)
    async with pg.client(admin_session) as client:
        as_admin = await client.get(path)

    assert as_user.status_code == 403
    assert as_user.json() == {"detail": "Admin permission required for persona-wide feedback"}
    assert as_admin.status_code == 200
    assert as_admin.json()["persona_template_id"] == "any-persona"


async def test_protected_operation_without_the_permission_is_refused(pg: PgConductor) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    async with pg.client(session_id) as client:
        response = await client.get("/v1/rsi/runs")

    assert response.status_code == 403
    assert response.json() == {"detail": "Permission 'rsi.execute' required. Elevate to proceed."}


async def test_assigned_permission_alone_is_not_enough_without_elevation(
    pg: PgConductor,
) -> None:
    account = make_account("u-alice", "alice", permissions=["rsi.execute"])
    session_id = await pg.login(account, "cookie-alice")

    async with pg.client(session_id) as client:
        response = await client.get("/v1/rsi/runs")

    assert response.status_code == 403


async def test_unexpired_elevation_lets_the_protected_operation_through(
    pg: PgConductor, now: _Now
) -> None:
    account = make_account("u-alice", "alice", permissions=["rsi.execute"])
    await pg.add_account(account)
    session_id = await pg.add_session(
        "cookie-alice",
        session_document(
            account,
            elevated_grants={"ops-console": ["rsi.execute"]},
            elevated_grant_expires={"ops-console": (now.value + timedelta(minutes=10)).isoformat()},
        ),
    )

    async with pg.client(session_id) as client:
        elevated = await client.get("/v1/rsi/runs")
        now.advance(minutes=11)
        get_session_principal_cache().flush()
        lapsed = await client.get("/v1/rsi/runs")

    assert elevated.status_code == 200
    assert lapsed.status_code == 403


async def test_denied_request_is_audited_durably(pg: PgConductor) -> None:
    account = make_account("u-alice", "alice", permissions=["rsi.execute"])
    session_id = await pg.login(account, "cookie-alice")

    async with pg.client(session_id) as client:
        response = await client.get("/v1/rsi/runs", headers={"X-Task-Id": "task-not-elevated"})

    assert response.status_code == 403
    entries = [
        row["payload"]
        for (namespace, _key), row in pg.hub.tables["conductor_kv_records"].items()
        if namespace == "audit_log"
    ]
    denied = [entry for entry in entries if entry["action"] == "elevation_scope_denied"]
    assert len(denied) == 1
    assert denied[0]["target"] == "task-not-elevated"
    assert denied[0]["detail"] == {"permission": "rsi.execute", "reason": "task_not_elevated"}
    assert denied[0]["severity"] == "warning"


async def test_denied_request_does_not_count_as_session_activity(
    pg: PgConductor, now: _Now
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    issued = pg.session_row(session_id)["last_activity_at"]
    now.advance(minutes=5)

    async with pg.client(session_id) as client:
        assert (await client.get("/v1/rsi/runs")).status_code == 403

    assert pg.session_row(session_id)["last_activity_at"] == issued


async def test_allowed_request_slides_activity_but_a_head_probe_does_not(
    pg: PgConductor, now: _Now
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    issued = pg.session_row(session_id)["last_activity_at"]
    now.advance(minutes=5)

    async with pg.client(session_id) as client:
        await client.head("/v1/profile")
        assert pg.session_row(session_id)["last_activity_at"] == issued

        assert (await client.get("/v1/profile")).status_code == 200

    assert pg.session_row(session_id)["last_activity_at"] == now.value.timestamp()


async def test_session_revoked_while_the_request_is_being_authorized_is_refused(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Resolution passed, then the session was logged out before activity was recorded."""
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    loop = asyncio.get_running_loop()
    original = AuthMiddleware._permission_denial

    def _logout_meanwhile(self: AuthMiddleware, *args: Any) -> str | None:
        asyncio.run_coroutine_threadsafe(pg.backend.delete_session(session_id), loop).result(5)
        get_session_principal_cache().evict_session(session_id)
        return original(self, *args)

    monkeypatch.setattr(AuthMiddleware, "_permission_denial", _logout_meanwhile)

    async with pg.client(session_id) as client:
        response = await client.get("/v1/profile")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


async def test_voice_prefix_without_a_configured_device_credential_is_refused(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VOICE_SERVICE_KEY", raising=False)
    monkeypatch.delenv("VOICE_SERVICE_ACCOUNT", raising=False)
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")

    async with pg.client() as client:
        response = await client.post(
            "/v1/voice/converse",
            headers={"Authorization": "Bearer not-a-session-and-not-a-device-key"},
        )

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Login, logout and elevation against PostgreSQL
# ---------------------------------------------------------------------------

_PASSWORD = "Correct-Horse-Battery-9!"


async def _register_login_capable(pg: PgConductor, user_id: str, username: str, **kw: Any) -> None:
    account = make_account(user_id, username, password_hash=hash_password(_PASSWORD), **kw)
    await asyncio.to_thread(username_registry.create_users, [account])


@pytest.fixture
def _fresh_throttles(monkeypatch: pytest.MonkeyPatch) -> None:
    from maistro.security.auth_throttle import AuthThrottle, StricterLimits

    monkeypatch.setattr(auth_routes, "_LOGIN_THROTTLE", AuthThrottle())
    monkeypatch.setattr(auth_routes, "_ELEVATE_THROTTLE", AuthThrottle(StricterLimits().elevate))


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_login_issues_a_session_stored_only_as_a_hash(pg: PgConductor) -> None:
    await _register_login_capable(pg, "u-alice", "alice")

    async with pg.client() as client:
        login = await client.post(
            "/v1/auth/login", json={"username": "alice", "password": _PASSWORD}
        )
        cookie = login.cookies.get("hive_session")
        whoami = await client.get("/v1/auth/whoami")

    assert login.status_code == 200
    assert login.json()["user"]["id"] == "u-alice"
    assert cookie
    assert cookie not in pg.hub.tables["conductor_sessions"]
    assert pg.session_row(cookie)["user_id"] == "u-alice"
    assert whoami.json()["authenticated"] is True
    assert whoami.json()["user"]["username"] == "alice"


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_wrong_password_is_refused_and_audited(pg: PgConductor) -> None:
    await _register_login_capable(pg, "u-alice", "alice")

    async with pg.client() as client:
        response = await client.post(
            "/v1/auth/login", json={"username": "alice", "password": "not-the-password"}
        )
    # The audit write is scheduled on the serving loop; let it land.
    for _ in range(50):
        actions = [
            row["payload"]["action"]
            for (namespace, _key), row in pg.hub.tables["conductor_kv_records"].items()
            if namespace == "audit_log"
        ]
        if "login_failed" in actions:
            break
        await asyncio.sleep(0.01)

    assert response.status_code == 401
    assert response.cookies.get("hive_session") is None
    assert pg.hub.tables["conductor_sessions"] == {}
    assert actions.count("login_failed") == 1


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_failed_audit_write_is_logged_and_does_not_change_the_answer(
    pg: PgConductor, caplog: pytest.LogCaptureFixture
) -> None:
    await _register_login_capable(pg, "u-alice", "alice")
    pg.pool.failing_statement = "INSERT INTO conductor_kv_records"

    with caplog.at_level(logging.WARNING, logger="routes.audit"):
        async with pg.client() as client:
            response = await client.post(
                "/v1/auth/login", json={"username": "alice", "password": "not-the-password"}
            )
        for _ in range(50):
            if "async audit_log write failed" in caplog.text:
                break
            await asyncio.sleep(0.01)

    assert response.status_code == 401
    assert "async audit_log write failed for action=login_failed" in caplog.text


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_logout_revokes_the_session_for_the_next_request(pg: PgConductor) -> None:
    await _register_login_capable(pg, "u-alice", "alice")

    async with pg.client() as client:
        login = await client.post(
            "/v1/auth/login", json={"username": "alice", "password": _PASSWORD}
        )
        cookie = login.cookies.get("hive_session")
        assert (await client.get("/v1/profile")).status_code == 200

        logout = await client.post("/v1/auth/logout")
        client.cookies.set("hive_session", cookie)
        after = await client.get("/v1/profile")

    assert logout.status_code == 200
    assert pg.session_row(cookie) is None
    assert after.status_code == 401


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_elevation_is_visible_to_the_very_next_request(pg: PgConductor) -> None:
    await _register_login_capable(pg, "u-alice", "alice", permissions=["rsi.execute"])

    async with pg.client() as client:
        await client.post("/v1/auth/login", json={"username": "alice", "password": _PASSWORD})
        before = await client.get("/v1/rsi/runs")

        elevate = await client.post(
            "/v1/auth/elevate",
            json={"password": _PASSWORD, "permissions": ["rsi.execute"], "task_id": "ops-console"},
        )
        after = await client.get("/v1/rsi/runs")

    assert before.status_code == 403
    assert elevate.status_code == 200
    assert elevate.json()["elevated_permissions"] == ["rsi.execute"]
    assert after.status_code == 200


class _RecordingLimiter:
    """A shared rate limiter that remembers every key it is asked about."""

    def __init__(self, *, allow: bool = True) -> None:
        self.allow = allow
        self.keys: list[str] = []

    async def check_and_increment(self, key: str, limit: int, window_seconds: float) -> Any:
        from maistro.security.rate_limiter import RateLimitDecision

        self.keys.append(key)
        return RateLimitDecision(
            allowed=self.allow,
            remaining=limit,
            reset_after_seconds=window_seconds,
            retry_after_seconds=60.0,
        )

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        self.keys.append(f"refund:{key}")

    async def reset(self, key: str | None = None) -> None:
        self.keys.append(f"reset:{key}")


async def _audit_actors(pg: PgConductor, action: str) -> list[str]:
    for _ in range(50):
        actors = [
            row["payload"]["actor"]
            for (namespace, _key), row in pg.hub.tables["conductor_kv_records"].items()
            if namespace == "audit_log" and row["payload"]["action"] == action
        ]
        if actors:
            return actors
        await asyncio.sleep(0.01)
    return []


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
@pytest.mark.parametrize("password", [_PASSWORD, "not-the-password"], ids=["right", "wrong"])
async def test_elevating_never_gives_the_shared_limiter_the_session_cookie(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    await _register_login_capable(pg, "u-alice", "alice", permissions=["rsi.execute"])
    limiter = _RecordingLimiter()
    monkeypatch.setattr(auth_routes, "_AUTH_RATE_LIMITER", limiter)
    async with pg.client() as client:
        login = await client.post(
            "/v1/auth/login", json={"username": "alice", "password": _PASSWORD}
        )
        cookie = login.cookies.get("hive_session")
        assert cookie
        limiter.keys.clear()

        await client.post(
            "/v1/auth/elevate",
            json={"password": password, "permissions": ["rsi.execute"], "task_id": "ops-console"},
        )

    assert limiter.keys
    assert not any(cookie in key for key in limiter.keys)
    assert f"auth:elevate:a:{session_token_hash(cookie)}" in limiter.keys


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
@pytest.mark.parametrize(
    ("password", "refunded"),
    [(_PASSWORD, True), ("not-the-password", False)],
    ids=["right", "wrong"],
)
async def test_only_a_verified_elevation_gives_back_its_global_attempt(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch, password: str, refunded: bool
) -> None:
    await _register_login_capable(pg, "u-alice", "alice", permissions=["rsi.execute"])
    limiter = _RecordingLimiter()
    monkeypatch.setattr(auth_routes, "_AUTH_RATE_LIMITER", limiter)
    async with pg.client() as client:
        await client.post("/v1/auth/login", json={"username": "alice", "password": _PASSWORD})
        limiter.keys.clear()

        await client.post(
            "/v1/auth/elevate",
            json={"password": password, "permissions": ["rsi.execute"], "task_id": "ops-console"},
        )

    assert ("refund:auth:elevate:global" in limiter.keys) is refunded


@pytest.mark.usefixtures("_fresh_throttles", "fanout")
async def test_a_refused_elevation_is_audited_without_the_session_cookie(
    pg: PgConductor, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _register_login_capable(pg, "u-alice", "alice", permissions=["rsi.execute"])
    async with pg.client() as client:
        login = await client.post(
            "/v1/auth/login", json={"username": "alice", "password": _PASSWORD}
        )
        cookie = login.cookies.get("hive_session")
        assert cookie
        # The shared budget has run out for everyone.
        monkeypatch.setattr(auth_routes, "_AUTH_RATE_LIMITER", _RecordingLimiter(allow=False))

        refused = await client.post(
            "/v1/auth/elevate",
            json={"password": _PASSWORD, "permissions": ["rsi.execute"], "task_id": "ops-console"},
        )

    assert refused.status_code == 429
    actors = await _audit_actors(pg, "elevate_throttled")
    assert actors
    assert cookie not in actors
    assert actors == [session_token_hash(cookie)]


# ---------------------------------------------------------------------------
# Session keys and the row keys they are stored under
# ---------------------------------------------------------------------------


def test_every_plain_string_is_hashed_into_a_row_key() -> None:
    row_key = session_token_hash("cookie-alice")

    assert row_key.startswith("sha256:")
    assert len(row_key) == 71
    # A plain string is hashed whatever it looks like, a row key included.
    assert session_token_hash(row_key) != row_key
    assert session_token_hash(str(StoredSessionTokenHash(row_key))) != row_key
    # Only a key read back from the table is used as it stands.
    assert session_token_hash(StoredSessionTokenHash(row_key)) == row_key
    assert type(session_token_hash(StoredSessionTokenHash(row_key))) is str


async def test_a_sessions_row_key_is_not_accepted_in_place_of_its_session_key(
    pg: PgConductor,
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    row_key = session_token_hash(session_id)
    assert row_key in pg.hub.tables["conductor_sessions"]

    assert await auth_routes.get_current_user_async(row_key) is None
    assert await pg.backend.get_session_with_user(row_key) is None
    assert await pg.backend.contains("sessions", row_key) is False
    async with pg.client(row_key) as client:
        by_cookie = await client.get("/v1/profile")
        await client.post("/v1/auth/logout")
    async with pg.client() as client:
        by_bearer = await client.get("/v1/profile", headers={"Authorization": f"Bearer {row_key}"})

    assert by_cookie.status_code == 401
    assert by_bearer.status_code == 401
    # The session itself is untouched and its real key still resolves.
    assert pg.session_row(session_id) is not None
    principal = await auth_routes.get_current_user_async(session_id)
    assert principal is not None
    assert principal["id"] == "u-alice"


_OLD_SESSION = {"user_id": "u-alice", "last_activity_at": "2020-01-01T00:00:00+00:00"}


async def _get_raw(pg: PgConductor, key: str) -> None:
    assert await pg.backend.get_raw("sessions", key) is None


async def _contains(pg: PgConductor, key: str) -> None:
    assert await pg.backend.contains("sessions", key) is False


async def _delete(pg: PgConductor, key: str) -> None:
    await pg.backend.delete("sessions", key)


async def _delete_session(pg: PgConductor, key: str) -> None:
    await pg.backend.delete_session(key)


async def _put_raw(pg: PgConductor, key: str) -> None:
    await pg.backend.put_raw("sessions", key, json.dumps({"user_id": "u-mallory"}))


async def _put_raw_if_absent(pg: PgConductor, key: str) -> None:
    await pg.backend.put_raw_if_absent("sessions", key, json.dumps({"user_id": "u-mallory"}))


async def _touch(pg: PgConductor, key: str) -> None:
    touched = await pg.backend.touch_session_activity(
        key,
        activity_epoch=9_999_999_999.0,
        activity_iso="2286-11-20T17:46:39+00:00",
        expires_at=9_999_999_999.0,
        previous_activity_cutoff_epoch=9_999_999_999.0,
    )
    assert touched is False


async def _joined(pg: PgConductor, key: str) -> None:
    assert await pg.backend.get_session_with_user(key) is None


async def _sync_get_raw(pg: PgConductor, key: str) -> None:
    assert await asyncio.to_thread(pg.adapter.get_raw, "sessions", key) is None


async def _sync_contains(pg: PgConductor, key: str) -> None:
    assert await asyncio.to_thread(pg.adapter.contains, "sessions", key) is False


async def _sync_delete(pg: PgConductor, key: str) -> None:
    await asyncio.to_thread(pg.adapter.delete, "sessions", key)


async def _sync_put_raw(pg: PgConductor, key: str) -> None:
    await asyncio.to_thread(
        pg.adapter.put_raw, "sessions", key, json.dumps({"user_id": "u-mallory"})
    )


@pytest.mark.parametrize(
    "operation",
    [
        _get_raw,
        _contains,
        _delete,
        _delete_session,
        _put_raw,
        _put_raw_if_absent,
        _touch,
        _joined,
        _sync_get_raw,
        _sync_contains,
        _sync_delete,
        _sync_put_raw,
    ],
    ids=lambda op: op.__name__.lstrip("_"),
)
async def test_no_operation_on_a_session_accepts_its_row_key_as_the_session_key(
    pg: PgConductor, operation: Any
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    row_key = session_token_hash(session_id)
    before = dict(pg.hub.tables["conductor_sessions"][row_key])

    await operation(pg, str(row_key))

    # Whatever the operation did, it did not reach alice's row.
    assert pg.hub.tables["conductor_sessions"][row_key] == before
    principal = await auth_routes.get_current_user_async(session_id)
    assert principal is not None
    assert principal["id"] == "u-alice"


async def test_sessions_listed_from_the_table_are_addressed_by_their_listed_key(
    pg: PgConductor,
) -> None:
    await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    await pg.login(make_account("u-bob", "bob"), "cookie-bob")

    listed = dict(await pg.backend.list_all_raw("sessions"))

    assert sorted(listed) == sorted(
        [session_token_hash("cookie-alice"), session_token_hash("cookie-bob")]
    )
    for key, raw in listed.items():
        assert await pg.backend.contains("sessions", key) is True
        assert await pg.backend.get_raw("sessions", key) == raw
    alice_key = next(k for k in listed if k == session_token_hash("cookie-alice"))
    await pg.backend.delete("sessions", alice_key)
    assert pg.session_row("cookie-alice") is None
    assert pg.session_row("cookie-bob") is not None


async def test_revoking_a_tasks_elevation_reaches_every_stored_session(
    pg: PgConductor, now: _Now
) -> None:
    expires = (now.value + timedelta(minutes=10)).isoformat()
    for user_id, name, cookie in (
        ("u-alice", "alice", "cookie-alice"),
        ("u-bob", "bob", "cookie-bob"),
    ):
        account = make_account(user_id, name, permissions=["rsi.execute"])
        await pg.add_account(account)
        await pg.add_session(
            cookie,
            session_document(
                account,
                elevated_grants={"ops-console": ["rsi.execute"], "other-task": ["rsi.execute"]},
                elevated_grant_expires={"ops-console": expires, "other-task": expires},
            ),
        )

    revoked = await asyncio.to_thread(auth_routes.revoke_task_elevation_for_task, "ops-console")

    assert revoked == 2
    assert len(pg.hub.tables["conductor_sessions"]) == 2
    for cookie in ("cookie-alice", "cookie-bob"):
        stored = json.loads(await pg.backend.get_raw("sessions", cookie))
        assert stored["elevated_grants"] == {"other-task": ["rsi.execute"]}
        assert stored["elevated_grant_expires"] == {"other-task": expires}


# ---------------------------------------------------------------------------
# How long a cached session can outlive its row
# ---------------------------------------------------------------------------


async def test_session_removed_elsewhere_stops_resolving_within_one_ttl_however_busy_it_is(
    pg: PgConductor, cache_clock: _CacheClock
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    assert await auth_routes.get_current_user_async(session_id) is not None

    # Removed by another pod; no invalidation notice reaches this one.
    await pg.backend.delete("sessions", session_id)
    for _ in range(8):
        cache_clock.value += 1.0
        assert await auth_routes.get_current_user_async(session_id) is not None
    assert pg.session_reads() == 1

    cache_clock.value += 1.0
    assert await auth_routes.get_current_user_async(session_id) is None
    assert pg.session_reads() == 2
    # And it stays refused: nothing put the entry back.
    assert await auth_routes.get_current_user_async(session_id) is None


async def test_with_the_cache_turned_off_every_resolution_reads_the_database(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    # monkeypatch puts the configured TTL back, whatever the environment set.
    monkeypatch.setattr(get_session_principal_cache(), "_ttl", 0.0)

    assert await auth_routes.get_current_user_async(session_id) is not None
    assert await auth_routes.get_current_user_async(session_id) is not None
    assert pg.session_reads() == 2

    await pg.backend.delete("sessions", session_id)
    assert await auth_routes.get_current_user_async(session_id) is None


# ---------------------------------------------------------------------------
# Requests that are running when the account changes
# ---------------------------------------------------------------------------


def _park_the_next_principal_build(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[asyncio.Event, asyncio.Event]:
    """Make the first request to build a principal wait until the test lets it go.

    The build happens after the request has looked the session up (in the cache
    or the database) and before it puts the result in the cache, so a request
    parked there is the "still running" request of an interleaving. Only that
    first request waits; every later one goes straight through.
    """
    parked = asyncio.Event()
    release = asyncio.Event()
    real = auth_routes._run_store_op
    waiting = [True]

    async def slow(fn: Any) -> Any:
        if waiting[0]:
            waiting[0] = False
            parked.set()
            await release.wait()
        return await real(fn)

    monkeypatch.setattr(auth_routes, "_run_store_op", slow)
    return parked, release


async def test_a_request_served_from_the_cache_cannot_bring_back_a_role_that_was_taken_away(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = make_account("u-alice", "alice", role="admin")
    session_id = await pg.login(account, "cookie-alice")
    first = await auth_routes.get_current_user_async(session_id)
    assert first is not None
    assert first["role"] == "admin"
    parked, release = _park_the_next_principal_build(monkeypatch)

    # Request A is served alice's cached admin entry and stops mid-request.
    request_a = asyncio.create_task(auth_routes.get_current_user_async(session_id))
    await parked.wait()
    # Alice is demoted, this pod is told, and request B reads the new state.
    await pg.add_account(account.model_copy(update={"role": "user"}))
    _invalidate("permissions.changed", "u-alice")
    second = await auth_routes.get_current_user_async(session_id)
    assert second is not None
    assert second["role"] == "user"
    # Request A carries on and writes back what it was served.
    release.set()
    stale = await request_a
    assert stale is not None

    # The write-back did not put the admin role back for the next request.
    cache_clock.value += 7.0
    third = await auth_routes.get_current_user_async(session_id)
    assert third is not None
    assert third["role"] == "user"


async def test_a_request_that_read_the_database_before_a_demotion_does_not_cache_it_after(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = make_account("u-alice", "alice", role="admin")
    session_id = await pg.login(account, "cookie-alice")
    parked, release = _park_the_next_principal_build(monkeypatch)

    # Request A reads alice as an admin from the database and stops mid-request.
    request_a = asyncio.create_task(auth_routes.get_current_user_async(session_id))
    await parked.wait()
    assert pg.session_reads() == 1
    # She is demoted and this pod is told before A gets to cache anything.
    await pg.add_account(account.model_copy(update={"role": "user"}))
    _invalidate("permissions.changed", "u-alice")
    assert get_session_principal_cache().get(session_id) is None
    release.set()
    assert await request_a is not None

    # A cached nothing, so the next request reads the demoted account itself.
    principal = await auth_routes.get_current_user_async(session_id)
    assert principal is not None
    assert principal["role"] == "user"
    assert pg.session_reads() == 2


async def test_a_demotion_that_lands_while_the_database_is_being_read_is_not_lost(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = make_account("u-alice", "alice", role="admin")
    session_id = await pg.login(account, "cookie-alice")
    parked = asyncio.Event()
    release = asyncio.Event()
    real_read = pg.backend.get_session_with_user
    waiting = [True]

    async def read_then_wait(session_key: str) -> Any:
        result = await real_read(session_key)  # alice, still an admin
        if waiting[0]:
            waiting[0] = False
            parked.set()
            await release.wait()
        return result

    monkeypatch.setattr(pg.backend, "get_session_with_user", read_then_wait)

    request_a = asyncio.create_task(auth_routes.get_current_user_async(session_id))
    await parked.wait()
    # The read has returned the admin account; before the request has used it,
    # alice is demoted and this pod is told.
    await pg.add_account(account.model_copy(update={"role": "user"}))
    _invalidate("permissions.changed", "u-alice")
    release.set()
    assert await request_a is not None

    principal = await auth_routes.get_current_user_async(session_id)
    assert principal is not None
    assert principal["role"] == "user"
    assert pg.session_reads() == 2


async def test_a_session_logged_out_while_a_request_is_in_flight_is_not_cached_after(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    session_id = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    parked, release = _park_the_next_principal_build(monkeypatch)

    request_a = asyncio.create_task(auth_routes.get_current_user_async(session_id))
    await parked.wait()
    # A peer pod logs alice out and the notice reaches this one.
    await pg.backend.delete_session(session_id)
    _invalidate("session.invalidated", "u-alice")
    release.set()
    await request_a

    assert get_session_principal_cache().get(session_id) is None
    assert await auth_routes.get_current_user_async(session_id) is None


# ---------------------------------------------------------------------------
# Signing everyone out
# ---------------------------------------------------------------------------


async def test_purging_every_session_takes_effect_on_the_very_next_request(
    pg: PgConductor, cache_clock: _CacheClock, fanout: InProcessFanout
) -> None:
    alice = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    bob = await pg.login(make_account("u-bob", "bob"), "cookie-bob")
    # A record in the same store that is not a session and has no owner.
    await pg.backend.put_raw("sessions", "__hive_setup__", json.dumps({"configured": True}))
    assert await auth_routes.get_current_user_async(alice) is not None
    assert await auth_routes.get_current_user_async(bob) is not None
    assert get_session_principal_cache().get(alice) is not None

    async with (
        fanout.subscribe("u-alice") as alice_notices,
        fanout.subscribe("u-bob") as bob_notices,
    ):
        await asyncio.to_thread(stores.purge_all_sessions)

        assert pg.hub.tables["conductor_sessions"] == {}
        # No time has passed: the cached copies went with the rows.
        assert get_session_principal_cache().get(alice) is None
        assert get_session_principal_cache().get(bob) is None
        assert await auth_routes.get_current_user_async(alice) is None
        assert await auth_routes.get_current_user_async(bob) is None
        # Each owner, and only each owner, was told once.
        for owner, notices in (("u-alice", alice_notices), ("u-bob", bob_notices)):
            event = notices.get_nowait()
            assert (event.event_type, event.user_id) == ("session.invalidated", owner)
            assert event.detail == {"action": "sessions_purged"}
            assert notices.empty()


async def test_a_purge_that_fails_part_way_empties_the_cache_even_if_no_notice_gets_out(
    pg: PgConductor, cache_clock: _CacheClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    from services import event_fanout

    alice = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    bob = await pg.login(make_account("u-bob", "bob"), "cookie-bob")
    assert await auth_routes.get_current_user_async(alice) is not None
    assert await auth_routes.get_current_user_async(bob) is not None
    real_delete = pg.backend.delete
    deletes = [0]

    async def second_delete_fails(store_name: str, key: str) -> None:
        deletes[0] += 1
        if deletes[0] == 2:
            raise ConnectionError("connection to PostgreSQL was lost")
        await real_delete(store_name, key)

    monkeypatch.setattr(pg.backend, "delete", second_delete_fails)
    # A notice delivered on this pod empties the cache too, so take it away to
    # see the purge's own flush on its own.
    monkeypatch.setattr(event_fanout, "publish_user_event", lambda *a, **k: None)

    with pytest.raises(ConnectionError):
        await asyncio.to_thread(stores.purge_all_sessions)

    assert len(pg.hub.tables["conductor_sessions"]) == 1
    assert get_session_principal_cache().get(alice) is None
    assert get_session_principal_cache().get(bob) is None


async def test_a_purge_that_fails_part_way_still_tells_the_owners(
    pg: PgConductor,
    cache_clock: _CacheClock,
    fanout: InProcessFanout,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alice = await pg.login(make_account("u-alice", "alice"), "cookie-alice")
    bob = await pg.login(make_account("u-bob", "bob"), "cookie-bob")
    assert await auth_routes.get_current_user_async(alice) is not None
    assert await auth_routes.get_current_user_async(bob) is not None
    real_delete = pg.backend.delete
    deletes = [0]

    async def second_delete_fails(store_name: str, key: str) -> None:
        deletes[0] += 1
        if deletes[0] == 2:
            raise ConnectionError("connection to PostgreSQL was lost")
        await real_delete(store_name, key)

    monkeypatch.setattr(pg.backend, "delete", second_delete_fails)

    async with (
        fanout.subscribe("u-alice") as alice_notices,
        fanout.subscribe("u-bob") as bob_notices,
    ):
        with pytest.raises(ConnectionError):
            await asyncio.to_thread(stores.purge_all_sessions)

        # One row was deleted and one was not, and both owners were told, so
        # no pod keeps serving either session from its cache.
        assert len(pg.hub.tables["conductor_sessions"]) == 1
        assert alice_notices.qsize() == 1
        assert bob_notices.qsize() == 1


# ---------------------------------------------------------------------------
# The pod that makes a change stops honouring the old state at once
# ---------------------------------------------------------------------------


class _SharedFanout:
    """A fanout that carries notices to other pods and never echoes them back here."""

    def __init__(self, *, publish_fails: bool) -> None:
        self.publish_fails = publish_fails
        self.attempts = 0
        self.published: list[UserInvalidationEvent] = []

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish(self, event: UserInvalidationEvent) -> None:
        self.attempts += 1
        if self.publish_fails:
            raise ConnectionError("NOTIFY could not be sent")
        self.published.append(event)

    def subscribe(self, user_id: str) -> Any:
        raise NotImplementedError


@pytest.fixture
async def shared_fanout(request: pytest.FixtureRequest) -> Any:
    installed = _SharedFanout(publish_fails=getattr(request, "param", False))
    set_event_fanout(installed)  # type: ignore[arg-type]
    # Sync routes run on worker threads and hand their notice to the server's
    # loop; without the binding the publish would be skipped, not attempted.
    bind_event_fanout_loop(asyncio.get_running_loop())
    yield installed
    bind_event_fanout_loop(None)
    set_event_fanout(None)


async def _publish_attempted(fanout: _SharedFanout) -> None:
    """Wait for the notice a sync route queued to reach the fanout."""
    for _ in range(200):
        if fanout.attempts:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("no notice was handed to the fanout")


@pytest.mark.parametrize("shared_fanout", [False, True], indirect=True, ids=["sent", "not-sent"])
async def test_the_pod_that_assigns_permissions_stops_serving_the_old_ones_at_once(
    pg: PgConductor, cache_clock: _CacheClock, shared_fanout: _SharedFanout
) -> None:
    admin = await pg.login(make_account("u-root", "root", role="admin"), "cookie-root")
    alice = await pg.login(make_account("u-alice", "alice", permissions=["dags.write"]), "cookie-a")
    before = await auth_routes.get_current_user_async(alice)
    assert before is not None
    assert before["permissions"] == ["dags.write"]

    async with pg.client(admin) as client:
        response = await client.patch(
            "/v1/auth/users/u-alice/permissions", json={"permissions": []}
        )

    assert response.status_code == 200
    # No time has passed and no notice has come back from the database: the
    # pod that made the change did not wait for either, and, with the notice
    # unsent, never could have.
    after = await auth_routes.get_current_user_async(alice)
    assert after is not None
    assert after["permissions"] == []
    # The notice really was handed to the fanout, and it is the failure of that
    # hand-off that the "not-sent" case exercises.
    await _publish_attempted(shared_fanout)
    assert bool(shared_fanout.published) is not shared_fanout.publish_fails


@pytest.mark.parametrize("shared_fanout", [False, True], indirect=True, ids=["sent", "not-sent"])
async def test_the_pod_that_revokes_an_elevation_stops_honouring_it_at_once(
    pg: PgConductor, cache_clock: _CacheClock, shared_fanout: _SharedFanout
) -> None:
    alice = await pg.login(
        make_account("u-alice", "alice", permissions=["rsi.execute"]), "cookie-a"
    )
    await asyncio.to_thread(
        lambda: stores.sessions.__setitem__(
            alice,
            {
                **stores.sessions[alice],
                "elevated_grants": {"ops-console": ["rsi.execute"]},
                "elevated_grant_expires": {"ops-console": "2999-01-01T00:00:00+00:00"},
            },
        )
    )
    cache = get_session_principal_cache()
    cache.flush()
    before = await auth_routes.get_current_user_async(alice)
    assert before is not None
    assert before["elevated_permissions"] == ["rsi.execute"]

    await asyncio.to_thread(auth_routes.revoke_task_elevation_for_task, "ops-console")

    after = await auth_routes.get_current_user_async(alice)
    assert after is not None
    assert after["elevated_permissions"] == []
    await _publish_attempted(shared_fanout)
    assert bool(shared_fanout.published) is not shared_fanout.publish_fails


@pytest.mark.parametrize("kind", ["in-process", "shared"])
async def test_this_pods_observers_hear_each_notice_once_from_the_publishing_path(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from services import event_fanout

    fanout = InProcessFanout() if kind == "in-process" else _SharedFanout(publish_fails=False)
    heard: list[str] = []
    monkeypatch.setattr(event_fanout, "_deliver_observers", [lambda e: heard.append(e.user_id)])
    set_event_fanout(fanout)  # type: ignore[arg-type]
    try:
        await event_fanout.publish_user_event_async("permissions.changed", "u-1")
        await asyncio.to_thread(event_fanout.publish_user_event, "permissions.changed", "u-2")
        await asyncio.sleep(0)
    finally:
        set_event_fanout(None)

    # In-process fanout delivers synchronously and a shared one is helped along
    # locally: either way, once per notice from this publishing path. A real
    # shared fanout also carries the notice to this pod's own listener, so
    # observers must be idempotent: they run again on that echo, which this
    # stand-in (it never echoes) does not model.
    assert heard == ["u-1", "u-2"]
