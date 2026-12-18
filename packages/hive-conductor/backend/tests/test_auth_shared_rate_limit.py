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
        self.refund_calls: list[tuple[str, float, int]] = []

    async def check_and_increment(self, key: str, limit: int, window_seconds: float):  # type: ignore[no-untyped-def]
        self.charged.append(key)
        return await super().check_and_increment(key, limit, window_seconds)

    async def refund(self, key: str, window_seconds: float, count: int = 1) -> None:
        self.refunded.append(key)
        self.refund_calls.append((key, window_seconds, count))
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
    # Handed back in the window it was charged in, and exactly one attempt: on
    # the fixed-window stores a wrong window gives back nothing, and a larger
    # count gives back other callers' attempts.
    assert spy.refund_calls == [("auth:login:global", AuthLimits().window_seconds, 1)]


class _StoreKeyLimitLimiter(InMemoryRateLimiter):
    """A shared backend whose store refuses a key that is too long to index.

    PostgreSQL cannot index a text key past about 2.7 KB, and Redis keys are
    bounded too, so a limiter write with a caller-sized key fails in the store.
    """

    MAX_KEY = 512

    async def check_and_increment(self, key: str, limit: int, window_seconds: float):  # type: ignore[no-untyped-def]
        if len(key) > self.MAX_KEY:
            raise ValueError("index row size exceeds the maximum")
        return await super().check_and_increment(key, limit, window_seconds)


class _ClientBucketDownLimiter(InMemoryRateLimiter):
    """A shared backend that cannot serve the per-address bucket, only."""

    async def check_and_increment(self, key: str, limit: int, window_seconds: float):  # type: ignore[no-untyped-def]
        if ":c:" in key:
            raise ConnectionError("rate-limit store unreachable")
        return await super().check_and_increment(key, limit, window_seconds)


def test_short_names_keep_their_bucket_keys() -> None:
    assert auth_routes._shared_scope_keys("login", "203.0.113.9", "  Alice ") == (
        "auth:login:c:203.0.113.9",
        "auth:login:a:alice",
        "auth:login:global",
    )


@pytest.mark.parametrize("action", ["login", "register"])
def test_an_overlong_name_or_address_is_hashed_into_a_short_bucket_key(action: str) -> None:
    long_name = "n" * 5000
    long_address = "a" * 5000

    client_key, account_key, global_key = auth_routes._shared_scope_keys(
        action, long_address, long_name
    )

    assert max(len(client_key), len(account_key)) < 200
    assert global_key == f"auth:{action}:global"
    # Distinct inputs stay distinct, and the same input maps to the same bucket.
    assert auth_routes._shared_scope_keys(action, long_address, long_name)[1] == account_key
    assert auth_routes._shared_scope_keys(action, long_address, long_name + "x")[1] != account_key
    assert auth_routes._shared_scope_keys(action, long_address + "x", long_name)[0] != client_key


def test_an_overlong_part_maps_to_the_same_stretched_key_on_every_pod() -> None:
    # Spelled out from literals, not read from the module: a per-process salt or
    # a bare fast digest would pass a self-comparison but not this one.
    import hashlib

    long_name = "n" * 5000
    expected = hashlib.pbkdf2_hmac(
        "sha256",
        long_name.encode("utf-8"),
        b"maistro.hive.auth.shared-rate-limit-key.v1",
        10_000,
    ).hex()

    _, account_key, _ = auth_routes._shared_scope_keys("login", "203.0.113.9", long_name)

    assert account_key == f"auth:login:a:pbkdf2:{expected}"
    assert hashlib.sha256(long_name.encode("utf-8")).hexdigest() not in account_key


def test_an_overlong_username_still_spends_the_cluster_wide_budget() -> None:
    limiter = _StoreKeyLimitLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    _fresh_pod()
    response = client.post(
        "/v1/auth/login", json={"username": "n" * 5000, "password": "wrong-password"}
    )

    assert response.status_code == 401
    # The store would have refused a 5 KB key; because the key is bounded the
    # per-account bucket is charged and so is the cluster-wide one behind it.
    assert _global_bucket_size(limiter) == 1
    assert max(len(key) for key in limiter._buckets) <= _StoreKeyLimitLimiter.MAX_KEY


def test_an_exhausted_cluster_wide_budget_refuses_an_overlong_username() -> None:
    limiter = _StoreKeyLimitLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)
    limits = AuthLimits()
    for _ in range(limits.global_failures):
        asyncio.run(
            limiter.check_and_increment(
                "auth:login:global", limits.global_failures, limits.window_seconds
            )
        )

    _fresh_pod()
    response = client.post(
        "/v1/auth/login", json={"username": "n" * 5000, "password": "wrong-password"}
    )

    assert response.status_code == 429


def test_a_bucket_the_store_cannot_serve_does_not_skip_the_ones_behind_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    limiter = _ClientBucketDownLimiter()
    auth_routes.configure_auth_rate_limiter(limiter)
    client = TestClient(app)

    with caplog.at_level(logging.WARNING, logger="hive.auth"):
        assert _login(client, "wrong-password") == 401

    # The per-address bucket was unavailable; the account and cluster-wide
    # buckets after it were still charged, and the outage was logged once.
    assert len(limiter._buckets.get("auth:login:a:testuser", ())) == 1
    assert _global_bucket_size(limiter) == 1
    assert caplog.text.count("shared auth rate-limiter unavailable") == 1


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
