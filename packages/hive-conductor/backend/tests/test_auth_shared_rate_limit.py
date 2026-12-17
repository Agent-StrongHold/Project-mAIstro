"""The cluster-shared rate limiter behind the auth routes.

A multi-pod deployment installs one ``RateLimiterBackend`` that every pod
charges, so an attacker spread across pods spends a single budget. These tests
drive the real endpoints with the per-process throttle renewed before every
request — the shape of a load balancer handing each attempt to a fresh pod —
so only the shared backend can be what refuses.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from main import app
from routes import auth as auth_routes

from maistro.security.auth_throttle import AuthThrottle
from maistro.security.rate_limiter import InMemoryRateLimiter


def _fresh_pod() -> None:
    """Renew every per-process throttle, as if the next request met a new pod."""
    auth_routes._LOGIN_THROTTLE = AuthThrottle()
    auth_routes._OAUTH_START_THROTTLE = AuthThrottle(auth_routes._OAUTH_START_LIMITS)
    auth_routes._OAUTH_CALLBACK_THROTTLE = AuthThrottle(auth_routes._OAUTH_START_LIMITS)


@pytest.fixture(autouse=True)
def _restore_auth_throttles() -> Iterator[None]:
    saved = (
        auth_routes.get_auth_rate_limiter(),
        auth_routes._LOGIN_THROTTLE,
        auth_routes._OAUTH_START_THROTTLE,
        auth_routes._OAUTH_CALLBACK_THROTTLE,
    )
    _fresh_pod()
    yield
    auth_routes.configure_auth_rate_limiter(saved[0])
    auth_routes._LOGIN_THROTTLE = saved[1]
    auth_routes._OAUTH_START_THROTTLE = saved[2]
    auth_routes._OAUTH_CALLBACK_THROTTLE = saved[3]


def _login(client: TestClient, password: str) -> int:
    _fresh_pod()
    response = client.post("/v1/auth/login", json={"username": "testuser", "password": password})
    return response.status_code


class _UnreachableLimiter(InMemoryRateLimiter):
    """A shared backend whose store cannot be reached."""

    async def check_and_increment(self, key: str, limit: int, window_seconds: float):  # type: ignore[no-untyped-def]
        raise ConnectionError("rate-limit store unreachable")


class _ResetFailsLimiter(InMemoryRateLimiter):
    """A shared backend that counts normally but cannot clear a counter."""

    async def reset(self, key: str) -> None:
        raise ConnectionError("rate-limit store unreachable")


def test_shared_backend_is_installed_and_cleared() -> None:
    backend = InMemoryRateLimiter()

    auth_routes.configure_auth_rate_limiter(backend)
    assert auth_routes.get_auth_rate_limiter() is backend

    auth_routes.configure_auth_rate_limiter(None)
    assert auth_routes.get_auth_rate_limiter() is None


def test_successful_login_clears_the_shared_client_and_account_counters() -> None:
    auth_routes.configure_auth_rate_limiter(InMemoryRateLimiter())
    client = TestClient(app)

    before = [_login(client, "wrong-password") for _ in range(4)]
    success = _login(client, "testpass")
    after = [_login(client, "wrong-password") for _ in range(4)]

    assert before == [401, 401, 401, 401]
    assert success == 200
    # Nine attempts against an account limit of five: only the reset on the
    # verified login explains four more plain refusals instead of a lockout.
    assert after == [401, 401, 401, 401]


def test_without_a_successful_login_the_shared_account_budget_runs_out() -> None:
    auth_routes.configure_auth_rate_limiter(InMemoryRateLimiter())
    client = TestClient(app)

    statuses = [_login(client, "wrong-password") for _ in range(6)]

    assert statuses == [401, 401, 401, 401, 401, 429]
    # Even the right password is refused once the shared budget is spent.
    assert _login(client, "testpass") == 429


def test_unreachable_shared_backend_falls_back_to_the_local_throttle(
    caplog: pytest.LogCaptureFixture,
) -> None:
    auth_routes.configure_auth_rate_limiter(_UnreachableLimiter())
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="hive.auth"):
        wrong = _login(client, "wrong-password")
        right = _login(client, "testpass")

    assert wrong == 401
    assert right == 200
    assert "shared auth rate-limiter unavailable" in caplog.text

    # The per-process throttle is still enforcing: without renewing it, the
    # local account budget of five failures runs out as it does single-node.
    statuses = []
    for _ in range(6):
        response = client.post(
            "/v1/auth/login", json={"username": "testuser", "password": "wrong-password"}
        )
        statuses.append(response.status_code)
    assert statuses[:5] == [401, 401, 401, 401, 401]
    assert statuses[5] == 429


def test_failure_to_clear_shared_counters_does_not_fail_the_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    auth_routes.configure_auth_rate_limiter(_ResetFailsLimiter())
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="hive.auth"):
        status = _login(client, "testpass")

    assert status == 200
    assert client.get("/v1/auth/whoami").json()["authenticated"] is True
    assert "shared auth rate-limiter reset failed" in caplog.text


def test_oauth_start_budget_is_shared_across_pods(authed_client: TestClient) -> None:
    auth_routes.configure_auth_rate_limiter(InMemoryRateLimiter())
    per_client = auth_routes._OAUTH_START_LIMITS.per_client

    statuses = []
    for _ in range(per_client + 1):
        _fresh_pod()
        response = authed_client.post(
            "/v1/auth/oauth/not-configured/link/start", follow_redirects=False
        )
        statuses.append(response.status_code)

    assert 429 not in statuses[:per_client]
    assert statuses[per_client] == 429
    assert response.json() == {"detail": "Too many attempts. Wait a few minutes and try again."}
    assert (
        1 <= int(response.headers["Retry-After"]) <= auth_routes._OAUTH_START_LIMITS.window_seconds
    )


def test_oauth_callback_budget_is_shared_across_pods(authed_client: TestClient) -> None:
    auth_routes.configure_auth_rate_limiter(InMemoryRateLimiter())
    per_client = auth_routes._OAUTH_START_LIMITS.per_client

    statuses = []
    for _ in range(per_client + 1):
        _fresh_pod()
        response = authed_client.get(
            "/v1/auth/oauth/not-configured/callback", follow_redirects=False
        )
        statuses.append(response.status_code)

    assert 429 not in statuses[:per_client]
    assert statuses[per_client] == 429
    assert (
        1 <= int(response.headers["Retry-After"]) <= auth_routes._OAUTH_START_LIMITS.window_seconds
    )


@pytest.mark.parametrize(
    ("configured", "expected_peak"),
    [("3", 3), ("not-a-number", None), ("0", None)],
    ids=["configured", "unparseable-uses-default", "below-one-uses-default"],
)
async def test_password_hash_concurrency_limit_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch, configured: str, expected_peak: int | None
) -> None:
    monkeypatch.setenv("HIVE_PASSWORD_HASH_CONCURRENCY", configured)
    monkeypatch.setattr(auth_routes.os, "cpu_count", lambda: 1)
    default_limit = 4  # max(4, cpu_count * 2) on the one-core host patched in above
    limit = expected_peak or default_limit
    auth_routes._PASSWORD_HASH_SEMAPHORES.clear()

    in_flight = 0
    peak = 0
    release = asyncio.Event()
    counter_lock = threading.Lock()
    loop = asyncio.get_running_loop()

    def _held_hash(_password: str) -> str:
        nonlocal in_flight, peak
        with counter_lock:
            in_flight += 1
            peak = max(peak, in_flight)
        asyncio.run_coroutine_threadsafe(release.wait(), loop).result(timeout=5)
        with counter_lock:
            in_flight -= 1
        return "hashed"

    monkeypatch.setattr(auth_routes, "hash_password", _held_hash)
    try:
        jobs = [
            asyncio.create_task(auth_routes._hash_password_offloaded(f"pw-{index}"))
            for index in range(limit + 3)
        ]
        # Every hash that could start has started and is holding its slot.
        for _ in range(200):
            if in_flight >= limit:
                break
            await asyncio.sleep(0.005)
        await asyncio.sleep(0.05)
        saturated = in_flight
        release.set()
        results = await asyncio.gather(*jobs)
    finally:
        auth_routes._PASSWORD_HASH_SEMAPHORES.clear()

    assert saturated == limit
    assert peak == limit
    assert results == ["hashed"] * (limit + 3)
