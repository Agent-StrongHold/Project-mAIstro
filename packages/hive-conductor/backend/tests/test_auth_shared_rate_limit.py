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

from maistro.security.auth_throttle import AuthLimits, AuthThrottle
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


class _RefundFailsLimiter(InMemoryRateLimiter):
    """A shared backend that counts and clears normally but cannot give an attempt back."""

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        raise ConnectionError("rate-limit store unreachable")


class _SpyLimiter(InMemoryRateLimiter):
    """A real shared backend that remembers which buckets were charged, in order."""

    def __init__(self) -> None:
        super().__init__()
        self.charged: list[str] = []
        self.refunded: list[str] = []

    async def check_and_increment(self, key: str, limit: int, window_seconds: float):  # type: ignore[no-untyped-def]
        self.charged.append(key)
        return await super().check_and_increment(key, limit, window_seconds)

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        self.refunded.append(key)
        await super().refund(key, window_seconds, count)


def _global_bucket_size(limiter: InMemoryRateLimiter, action: str = "login") -> int:
    return len(limiter._buckets.get(f"auth:{action}:global", ()))


def _login_pod_with_global_budget(budget: int) -> None:
    """A fresh pod whose cluster-wide failure budget is ``budget`` attempts wide."""
    _fresh_pod()
    auth_routes._LOGIN_THROTTLE = AuthThrottle(AuthLimits(global_failures=budget))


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


def test_ordinary_successful_logins_do_not_spend_the_cluster_wide_failure_budget() -> None:
    limiter = InMemoryRateLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    statuses = []
    for _ in range(8):
        _login_pod_with_global_budget(3)
        response = client.post(
            "/v1/auth/login", json={"username": "testuser", "password": "testpass"}
        )
        statuses.append(response.status_code)

    # Eight valid sign-ins against a budget of three: if they were charged, the
    # fourth would be refused and the whole deployment locked out of login.
    assert statuses == [200] * 8
    assert _global_bucket_size(limiter) == 0


def test_failed_logins_still_spend_the_cluster_wide_failure_budget() -> None:
    limiter = InMemoryRateLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    statuses = []
    for password in ("wrong-1", "wrong-2", "wrong-3", "wrong-4", "testpass"):
        _login_pod_with_global_budget(3)
        response = client.post(
            "/v1/auth/login", json={"username": "testuser", "password": password}
        )
        statuses.append(response.status_code)

    # Three failures use the budget; the fourth attempt and even the right
    # password after it are refused by the cluster-wide bucket (the per-account
    # limit of five is not what stopped them).
    assert statuses == [401, 401, 401, 429, 429]
    # The in-memory backend does not count the attempts it refuses.
    assert _global_bucket_size(limiter) == 3


def test_an_attempt_refused_by_its_own_account_never_reaches_the_cluster_wide_bucket() -> None:
    spy = _SpyLimiter()
    auth_routes.configure_auth_rate_limiter(spy)
    client = TestClient(app)

    for _ in range(5):
        assert _login(client, "wrong-password") == 401
    assert _global_bucket_size(spy) == 5

    spy.charged.clear()
    assert _login(client, "wrong-password") == 429

    # The sixth attempt was stopped by the account bucket; the one shared by
    # every caller was not charged for it.
    assert [key.split(":")[2] for key in spy.charged] == ["c", "a"]
    assert _global_bucket_size(spy) == 5


def test_budgets_are_charged_narrowest_first() -> None:
    spy = _SpyLimiter()
    auth_routes.configure_auth_rate_limiter(spy)
    client = TestClient(app)

    assert _login(client, "testpass") == 200

    assert [key.split(":")[2] for key in spy.charged] == ["c", "a", "global"]
    assert spy.refunded == ["auth:login:global"]


def test_failure_to_give_the_global_attempt_back_does_not_fail_the_login(
    caplog: pytest.LogCaptureFixture,
) -> None:
    limiter = _RefundFailsLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="hive.auth"):
        before = [_login(client, "wrong-password") for _ in range(4)]
        success = _login(client, "testpass")
        after = [_login(client, "wrong-password") for _ in range(4)]

    assert success == 200
    assert "shared auth rate-limiter reset failed" in caplog.text
    # The failed refund did not stop the per-client and per-account counters
    # from being cleared: nine attempts against an account limit of five, and
    # still no lockout.
    assert before + after == [401] * 8


def test_failure_to_clear_the_counters_does_not_stop_the_global_attempt_being_given_back() -> None:
    limiter = _ResetFailsLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    assert _login(client, "testpass") == 200
    assert _global_bucket_size(limiter) == 0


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
