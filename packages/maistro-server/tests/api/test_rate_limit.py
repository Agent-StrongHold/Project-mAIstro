"""Integration tests for maistro_server.api.rate_limit.RateLimitMiddleware.

The middleware wraps the shared
`maistro.security.rate_limiter.InMemoryRateLimiter` sliding-window limiter.
`InMemoryRateLimiter`'s own unit tests
(packages/maistro-core/tests/security/test_rate_limiter.py) already cover the
sliding-window logic in isolation; these tests exercise the middleware
end-to-end: header presence, 429 body shape, and — per #842 — the identity
model of the bucket key: canonical authenticated principal when the bearer
resolves, and a bounded pre-auth client identity (the connecting IP, not
header text) otherwise.

Uses a standalone FastAPI app (not the shared `maistro_server.main.app`
singleton) so each test can set its own tight rate limit and API keys via
env vars — following the `_make_app` pattern in tests/api/test_auth.py.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI, Response
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

from maistro.config.settings import get_settings
from maistro.observability.metrics import (
    http_request_duration,
    http_requests_total,
    maistro_request_duration_seconds,
)
from maistro.security.rate_limiter import InMemoryRateLimiter
from maistro.tasks.http_contract import DELEGATION_HEADER, sign_delegation_context
from maistro_server.api import auth as auth_module
from maistro_server.api import rate_limit as rate_limit_mod
from maistro_server.api.auth import build_auth_providers
from maistro_server.api.rate_limit import RateLimitMiddleware, _match_route_template


def _make_app() -> FastAPI:
    """Build a minimal app with only the rate limit middleware + test routes."""
    app = FastAPI()

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/thing")
    def thing() -> dict[str, str]:
        return {"status": "ok"}

    app.add_middleware(RateLimitMiddleware)
    return app


@pytest.fixture()
def tight_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    """Set a tight rate limit so a handful of requests trips it."""
    monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
    monkeypatch.setenv("RATE_LIMIT_BURST", "0")
    get_settings.cache_clear()


def configure_api_keys(monkeypatch: pytest.MonkeyPatch, *entries: str) -> None:
    """Point settings at an explicit API_KEYS list (JSON, like the env var).

        The middleware resolves bearers through the canonical resolver, so these
    tests must pin the key list rather than depend on whatever the ambient
    environment carries.
    """
    monkeypatch.setenv("API_KEYS", json.dumps(list(entries)))
    get_settings.cache_clear()


def configure_admin_api_keys(monkeypatch: pytest.MonkeyPatch, *entries: str) -> None:
    """Point settings at an explicit ADMIN_API_KEYS list (JSON, like the env var)."""
    monkeypatch.setenv("ADMIN_API_KEYS", json.dumps(list(entries)))
    get_settings.cache_clear()


class TestHealthExemption:
    def test_health_path_never_rate_limited(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        for _ in range(10):
            response = client.get("/health")
            assert response.status_code == 200


class TestRateLimitHeadersAnd429Body:
    def test_allows_requests_under_limit(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        response = client.get("/thing")
        assert response.status_code == 200

    def test_429_after_limit_exceeded(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        last_response = None
        for _ in range(5):
            last_response = client.get("/thing")
            if last_response.status_code == 429:
                break
        assert last_response is not None
        assert last_response.status_code == 429

    def test_429_response_has_rate_limit_and_retry_after_headers(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        last_response = None
        for _ in range(5):
            last_response = client.get("/thing")
            if last_response.status_code == 429:
                break
        assert last_response is not None
        assert last_response.status_code == 429
        assert "X-RateLimit-Limit" in last_response.headers
        assert "X-RateLimit-Remaining" in last_response.headers
        assert "X-RateLimit-Reset" in last_response.headers
        assert "Retry-After" in last_response.headers

    def test_429_body_shape(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        last_response = None
        for _ in range(5):
            last_response = client.get("/thing")
            if last_response.status_code == 429:
                break
        assert last_response is not None
        body = last_response.json()
        assert body["error"]["type"] == "rate_limited"
        assert body["error"]["message"] == "Too many requests"


class TestKeyExtractionPriority:
    def test_valid_credential_keys_the_principal_bucket(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A valid bearer keys the bucket on the resolved principal: the
        same token keeps hitting the same bucket until it trips."""
        configure_api_keys(monkeypatch, "dev:rl-key")
        client = TestClient(_make_app())
        headers = {"Authorization": "Bearer rl-key"}

        first = client.get("/thing", headers=headers)
        assert first.status_code == 200
        second = client.get("/thing", headers=headers)
        assert second.status_code == 200
        # Limit is 2/minute with burst=0 — the third call against the same
        # principal bucket must be denied.
        third = client.get("/thing", headers=headers)
        assert third.status_code == 429

    def test_falls_back_to_client_ip_when_no_authorization_header(self, tight_limits: None) -> None:
        client = TestClient(_make_app())
        first = client.get("/thing")
        assert first.status_code == 200
        second = client.get("/thing")
        assert second.status_code == 200
        third = client.get("/thing")
        assert third.status_code == 429

    def test_different_principals_get_independent_buckets(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Per-principal limits are real limits: exhausting one principal's
        bucket does not touch a different principal's (#842 AC: quota follows
        the canonical identity)."""
        configure_api_keys(monkeypatch, "ops:rl-secret-a", "dev:rl-secret-b")
        client = TestClient(_make_app())
        headers_ops = {"Authorization": "Bearer rl-secret-a"}
        headers_dev = {"Authorization": "Bearer rl-secret-b"}

        # Exhaust ops' bucket.
        client.get("/thing", headers=headers_ops)
        client.get("/thing", headers=headers_ops)
        exhausted = client.get("/thing", headers=headers_ops)
        assert exhausted.status_code == 429

        # dev has its own, still-fresh principal bucket.
        response_dev = client.get("/thing", headers=headers_dev)
        assert response_dev.status_code == 200


class TestPrincipalIdentityKeying:
    """#842: rate limits key to the authenticated principal, not to
    attacker-controlled bearer text."""

    def test_one_principal_many_bearer_strings_shares_one_bucket(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC: one principal with many bearer strings stays in one principal
        bucket — rotating credentials (or overlapping old/new keys during
        rotation) preserves the principal-level abuse history."""
        configure_api_keys(monkeypatch, "ops:rl-key-one", "ops:rl-key-two")
        client = TestClient(_make_app())

        assert (
            client.get("/thing", headers={"Authorization": "Bearer rl-key-one"}).status_code == 200
        )
        assert (
            client.get("/thing", headers={"Authorization": "Bearer rl-key-two"}).status_code == 200
        )
        # Same principal (ops), third request — regardless of which of the
        # principal's two valid secrets is presented.
        assert (
            client.get("/thing", headers={"Authorization": "Bearer rl-key-one"}).status_code == 429
        )

    def test_invalid_bearer_strings_do_not_mint_independent_buckets(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC: invalid bearer tokens never mint independent buckets. Every
        unrecognized credential falls into the same pre-auth client bucket
        as an unauthenticated request."""
        configure_api_keys(monkeypatch, "ops:rl-legit-key")
        client = TestClient(_make_app())

        assert (
            client.get("/thing", headers={"Authorization": "Bearer garbage-one"}).status_code == 200
        )
        assert (
            client.get("/thing", headers={"Authorization": "Bearer garbage-two"}).status_code == 200
        )
        # A third distinct bearer string — still the same pre-auth bucket.
        assert (
            client.get("/thing", headers={"Authorization": "Bearer garbage-three"}).status_code
            == 429
        )

    def test_delegated_users_have_independent_budgets_behind_one_service_key(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_api_keys(monkeypatch, "conductor:rl-key")
        monkeypatch.setenv("TASK_DELEGATION_KEY", "delegation-key")
        client = TestClient(_make_app())

        def headers(user_id: str) -> dict[str, str]:
            return {
                "Authorization": "Bearer rl-key",
                DELEGATION_HEADER: sign_delegation_context(
                    service_principal="conductor",
                    originating_principal=user_id,
                    key="delegation-key",
                ),
            }

        assert client.get("/thing", headers=headers("alice")).status_code == 200
        assert client.get("/thing", headers=headers("alice")).status_code == 200
        assert client.get("/thing", headers=headers("alice")).status_code == 429
        assert client.get("/thing", headers=headers("bob")).status_code == 200

    def test_an_unverifiable_delegation_falls_back_to_the_service_bucket(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Garbage delegation evidence must not mint a fresh budget: the
        request is charged to the authenticated service principal's own
        bucket, so a hostile client cannot rotate fake envelopes to evade the
        per-user limit behind one shared key."""
        configure_api_keys(monkeypatch, "conductor:rl-key")
        monkeypatch.setenv("TASK_DELEGATION_KEY", "delegation-key")
        client = TestClient(_make_app())

        def garbage_headers(envelope: str) -> dict[str, str]:
            return {"Authorization": "Bearer rl-key", DELEGATION_HEADER: envelope}

        def delegated_headers(user_id: str) -> dict[str, str]:
            return {
                "Authorization": "Bearer rl-key",
                DELEGATION_HEADER: sign_delegation_context(
                    service_principal="conductor",
                    originating_principal=user_id,
                    key="delegation-key",
                ),
            }

        valid_alice = sign_delegation_context(
            service_principal="conductor", originating_principal="alice", key="delegation-key"
        )
        # A guaranteed-flipped signature digit: appending a fixed char would
        # silently no-op one time in sixteen (when the dropped char was already
        # that char) and leave a perfectly valid envelope — the opposite of the
        # garbage this request must present.
        flip = "0" if valid_alice[-1] != "0" else "1"
        tampered_alice = valid_alice[:-1] + flip
        # Each envelope is garbage, but all are charged to the SAME service
        # bucket: rotating fake envelopes does not rotate the budget.
        assert client.get("/thing", headers=garbage_headers("not-an-envelope")).status_code == 200
        assert client.get("/thing", headers=garbage_headers("a.b")).status_code == 200
        # The service principal's own bucket is now exhausted...
        assert client.get("/thing", headers=garbage_headers(tampered_alice)).status_code == 429
        assert client.get("/thing", headers={"Authorization": "Bearer rl-key"}).status_code == 429
        # ...and a valid delegated principal keeps its independent budget.
        assert client.get("/thing", headers=delegated_headers("alice")).status_code == 200

    def test_anonymous_traffic_cannot_evade_the_network_floor_by_changing_headers(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC: anonymous traffic cannot evade the global/network floor by
        changing headers — mixing absent, invalid, and non-Bearer schemes
        stays inside the one pre-auth bucket."""
        configure_api_keys(monkeypatch, "ops:rl-legit-key")
        client = TestClient(_make_app())

        assert client.get("/thing").status_code == 200
        assert (
            client.get("/thing", headers={"Authorization": "Bearer not-a-key"}).status_code == 200
        )
        # Different scheme entirely — still the same connecting client.
        assert (
            client.get("/thing", headers={"Authorization": "Basic dXNlcjpwYXNz"}).status_code == 429
        )

    def test_forwarded_for_cannot_rotate_the_preauth_bucket(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC: proxy/client-IP handling follows the trusted-proxy policy.
        The pre-auth identity is the address the connection came from;
        arbitrary X-Forwarded-For header text must not rotate it."""
        configure_api_keys(monkeypatch, "ops:rl-legit-key")
        client = TestClient(_make_app())

        assert client.get("/thing", headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
        assert client.get("/thing", headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200
        assert client.get("/thing", headers={"X-Forwarded-For": "203.0.113.3"}).status_code == 429

    def test_metrics_and_responses_never_expose_credential_material(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """AC (#842, via #818's bounded labels): no metric label and no
        response surface ever carries credential material — the bucket key
        is the principal id, never the secret."""
        configure_api_keys(monkeypatch, "ops:rl-metric-secret", "dev:rl-other-secret")
        client = TestClient(_make_app())

        responses = [
            client.get("/thing", headers={"Authorization": "Bearer rl-metric-secret"}),
            client.get("/thing", headers={"Authorization": "Bearer rl-other-secret"}),
            client.get("/thing", headers={"Authorization": "Bearer rl-metric-secret"}),
            client.get("/thing", headers={"Authorization": "Bearer rl-metric-secret"}),
            client.get("/thing", headers={"Authorization": "Bearer invalid-secret"}),
        ]
        assert any(r.status_code == 429 for r in responses)

        for response in responses:
            assert "rl-metric-secret" not in response.text
            assert "rl-other-secret" not in response.text
            for header_value in response.headers.values():
                assert "rl-metric-secret" not in header_value

        metrics = (
            http_requests_total.collect()
            + http_request_duration.collect()
            + maistro_request_duration_seconds.collect()
        )
        for sample in metrics:
            for label_value in sample["labels"].values():
                assert "rl-metric-secret" not in label_value
                assert "rl-other-secret" not in label_value

    def test_valid_principal_bucket_stays_apart_from_the_preauth_floor(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#1101 AC: auth-enabled deployments keep bucketing valid
        credentials by canonical principal and everything else by the pre-auth
        client identity — and the two buckets are independent, so alternating
        header forms (headerless / malformed scheme / arbitrary Bearer) around
        a valid credential neither drains nor refills the principal's quota."""
        configure_api_keys(monkeypatch, "ops:rl-legit-key")
        client = TestClient(_make_app())
        auth = {"Authorization": "Bearer rl-legit-key"}

        # The valid credential exhausts the ops principal bucket...
        assert client.get("/thing", headers=auth).status_code == 200
        assert client.get("/thing", headers=auth).status_code == 200
        assert client.get("/thing", headers=auth).status_code == 429

        # ...while the same connecting client's unauthenticated traffic draws
        # on its own pre-auth bucket: headerless and malformed-scheme requests
        # are fresh until the floor trips, and an arbitrary Bearer cannot
        # escape back into a principal bucket.
        assert client.get("/thing").status_code == 200
        assert (
            client.get("/thing", headers={"Authorization": "Basic dXNlcjpwYXNz"}).status_code == 200
        )
        assert (
            client.get("/thing", headers={"Authorization": "Bearer not-the-key"}).status_code == 429
        )
        # The principal bucket stays exhausted — pre-auth traffic did not
        # consume its budget.
        assert client.get("/thing", headers=auth).status_code == 429


class TestNoAuthDevelopmentBucket:
    """#1101: with ``API_KEYS`` empty — the explicitly unauthenticated
    development configuration — Authorization header content cannot change
    the rate-limit bucket identity. One development client is one bounded
    pre-auth bucket regardless of arbitrary Bearer/no-Bearer variation, and
    distinct client addresses never collapse into a synthetic principal
    bucket. No authenticated identity is invented to support rate limiting
    (#1101 stop condition)."""

    @pytest.fixture()
    def no_auth(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Pin the auth-disabled configuration: ``API_KEYS == []``.

        Set explicitly rather than inherited from the ambient environment —
        these tests are about the empty-list semantics, so they must hold
        even where the ambient env happens to configure keys.
        """
        configure_api_keys(monkeypatch)

    def test_header_contents_cannot_change_the_bucket_identity(
        self, tight_limits: None, no_auth: None
    ) -> None:
        """#1101 AC: alternating headerless / arbitrary Bearer / malformed
        scheme from one client stays inside the ONE pre-auth bucket — header
        text neither mints a second bucket nor escapes an exhausted one."""
        client = TestClient(_make_app())

        assert client.get("/thing").status_code == 200
        assert (
            client.get("/thing", headers={"Authorization": "Bearer anything-at-all"}).status_code
            == 200
        )
        # The bucket these two requests share is now exhausted; every other
        # header form draws on the same one and is denied too.
        assert (
            client.get("/thing", headers={"Authorization": "Bearer something-else"}).status_code
            == 429
        )
        assert (
            client.get("/thing", headers={"Authorization": "Basic dXNlcjpwYXNz"}).status_code == 429
        )
        assert client.get("/thing").status_code == 429

    def test_bearer_sending_development_clients_do_not_collapse_into_one_bucket(
        self, tight_limits: None, no_auth: None
    ) -> None:
        """#1101 AC: distinct development client addresses keep independent
        buckets even when both send arbitrary Bearer headers. Before #1101
        both collapsed into the one global ``principal:dev`` bucket, so the
        second client inherited the first client's exhaustion."""
        app = _make_app()  # ONE app: one limiter, two connecting addresses.
        alice = TestClient(app, client=("203.0.113.10", 1111))
        bob = TestClient(app, client=("203.0.113.20", 2222))
        alice_auth = {"Authorization": "Bearer alice-arbitrary"}
        bob_auth = {"Authorization": "Bearer bob-arbitrary"}

        # Alice exhausts her own (ip-keyed) bucket.
        assert alice.get("/thing", headers=alice_auth).status_code == 200
        assert alice.get("/thing", headers=alice_auth).status_code == 200
        assert alice.get("/thing", headers=alice_auth).status_code == 429

        # Bob's address is a different bucket — his arbitrary Bearer value
        # neither shares Alice's exhaustion nor trips on her spent quota.
        assert bob.get("/thing", headers=bob_auth).status_code == 200
        assert bob.get("/thing", headers=bob_auth).status_code == 200
        assert bob.get("/thing", headers=bob_auth).status_code == 429

    def test_delegation_envelope_cannot_mint_a_bucket_when_auth_disabled(
        self, tight_limits: None, no_auth: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """#1101 stop condition: in auth-disabled mode no service principal
        exists to verify a delegation envelope against, so the envelope must
        not open a ``delegated-principal:`` bucket — the request stays in the
        connecting address's pre-auth bucket."""
        monkeypatch.setenv("TASK_DELEGATION_KEY", "delegation-key")
        client = TestClient(_make_app())
        envelope = sign_delegation_context(
            service_principal="dev", originating_principal="alice", key="delegation-key"
        )
        delegated = {
            "Authorization": "Bearer whatever",
            DELEGATION_HEADER: envelope,
        }

        assert client.get("/thing").status_code == 200
        assert client.get("/thing", headers=delegated).status_code == 200
        # Same ip bucket: the delegated envelope consumed it, it did not
        # sidestep into an independent per-user budget.
        assert client.get("/thing", headers=delegated).status_code == 429
        assert client.get("/thing").status_code == 429


class TestAdr037RequestDuration:
    def test_request_observes_route_template_and_outcome(self) -> None:
        """ADR-037's maistro_request_duration_seconds records the matched route
        TEMPLATE (low-cardinality), never the raw URL with embedded ids."""
        app = FastAPI()

        @app.get("/items/{item_id}")
        def item(item_id: str) -> dict[str, str]:
            return {"id": item_id}

        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        assert client.get("/items/abc123").status_code == 200

        samples = {
            (s["labels"]["route"], s["labels"]["outcome"]): s
            for s in maistro_request_duration_seconds.collect()
        }
        assert ("/items/{item_id}", "2xx") in samples
        assert not any(route == "/items/abc123" for route, _ in samples)

    def test_unrouted_request_uses_fallback_label(self) -> None:
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        assert client.get("/no-such-route").status_code == 404

        samples = {
            (s["labels"]["route"], s["labels"]["outcome"])
            for s in maistro_request_duration_seconds.collect()
        }
        assert ("unrouted", "4xx") in samples

    def test_rate_limited_requests_are_observed_too(self, tight_limits: None) -> None:
        """Rejections are traffic. Omitting 429s understated volume and latency
        during exactly the overload the metric exists to show."""

        def counted() -> int:
            return sum(
                s["count"]
                for s in maistro_request_duration_seconds.collect()
                if s["labels"] == {"route": "/thing", "outcome": "4xx"}
            )

        before = counted()
        client = TestClient(_make_app())
        statuses = [client.get("/thing").status_code for _ in range(4)]
        assert 429 in statuses
        assert counted() >= before + statuses.count(429)


class TestBoundedRouteLabels:
    def test_legacy_request_metrics_use_route_templates(self) -> None:
        app = FastAPI()

        @app.get("/items/{item_id}")
        def item(item_id: str) -> dict[str, str]:
            return {"id": item_id}

        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        for item_id in ("first", "second", "third"):
            assert client.get(f"/items/{item_id}").status_code == 200

        counter_samples = [
            sample
            for sample in http_requests_total.collect()
            if sample["labels"].get("route") == "/items/{item_id}"
        ]
        histogram_samples = [
            sample
            for sample in http_request_duration.collect()
            if sample["labels"].get("route") == "/items/{item_id}"
        ]

        assert len(counter_samples) == 1
        assert counter_samples[0]["value"] >= 3
        assert len(histogram_samples) == 1
        assert histogram_samples[0]["count"] >= 3
        assert all("path" not in sample["labels"] for sample in counter_samples)
        assert all("path" not in sample["labels"] for sample in histogram_samples)

    def test_many_unknown_paths_collapse_to_one_fallback_series(self) -> None:
        app = FastAPI()
        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        counter_series_before = len(http_requests_total.collect())
        histogram_series_before = len(http_request_duration.collect())

        for index in range(25):
            assert client.get(f"/attacker-controlled/{index}/random").status_code == 404

        counter_samples = http_requests_total.collect()
        histogram_samples = http_request_duration.collect()
        assert len(counter_samples) <= counter_series_before + 1
        assert len(histogram_samples) <= histogram_series_before + 1
        assert any(
            sample["labels"] == {"method": "GET", "route": "unrouted", "status": "404"}
            for sample in counter_samples
        )
        assert any(
            sample["labels"] == {"method": "GET", "route": "unrouted"}
            for sample in histogram_samples
        )

    def test_many_distinct_404_uuid_paths_create_no_series_per_url(self) -> None:
        """#818 AC-2, verbatim: the middleware runs before routing/auth, so
        arbitrary 404 UUID paths are exactly the traffic that must not mint
        one metric series per URL — across every middleware-emitted metric."""
        app = FastAPI()

        @app.get("/items/{item_id}")
        def item(item_id: str) -> dict[str, str]:
            return {"id": item_id}

        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        series_before = {
            "counter": len(http_requests_total.collect()),
            "duration": len(http_request_duration.collect()),
            "maistro": len(maistro_request_duration_seconds.collect()),
        }

        paths = [f"/{uuid4()}" for _ in range(60)]
        paths += [f"/items/{uuid4()}" for _ in range(30)]
        for path in paths:
            assert client.get(path).status_code in (200, 404)

        # 60 distinct unmatched URLs + 30 distinct item ids collapse into at
        # most two new series per metric: the `unrouted` fallback class and
        # the `/items/{item_id}` template.
        assert len(http_requests_total.collect()) <= series_before["counter"] + 2
        assert len(http_request_duration.collect()) <= series_before["duration"] + 2
        assert len(maistro_request_duration_seconds.collect()) <= series_before["maistro"] + 2
        assert any(
            sample["labels"] == {"method": "GET", "route": "unrouted", "status": "404"}
            for sample in http_requests_total.collect()
        )
        assert any(
            sample["labels"] == {"method": "GET", "route": "/items/{item_id}", "status": "200"}
            for sample in http_requests_total.collect()
        )

    def test_distinct_routes_stay_distinguishable_without_raw_identifiers(self) -> None:
        """#818 AC-4: bounding must not flatten legitimate route-level
        observability — two real routes stay two series, and no label value
        carries a request-controlled identifier."""
        app = FastAPI()

        @app.get("/items/{item_id}")
        def item(item_id: str) -> dict[str, str]:
            return {"id": item_id}

        @app.get("/users/{user_id}/orders/{order_id}")
        def order(user_id: str, order_id: str) -> dict[str, str]:
            return {"user": user_id, "order": order_id}

        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)
        for index in range(3):
            assert client.get(f"/items/item-{index}").status_code == 200
            assert client.get(f"/users/user-{index}/orders/order-{index}").status_code == 200

        counter_by_route = {
            sample["labels"]["route"]: sample["value"]
            for sample in http_requests_total.collect()
            if sample["labels"].get("method") == "GET" and sample["labels"].get("status") == "200"
        }
        assert counter_by_route.get("/items/{item_id}", 0) >= 3
        assert counter_by_route.get("/users/{user_id}/orders/{order_id}", 0) >= 3

        for sample in http_requests_total.collect():
            route = sample["labels"].get("route", "")
            assert "item-" not in route and "user-" not in route

        histogram_routes = {
            sample["labels"]["route"] for sample in maistro_request_duration_seconds.collect()
        }
        assert {"/items/{item_id}", "/users/{user_id}/orders/{order_id}"} <= histogram_routes


class TestAdminOnlyDeployment:
    """Admin-only deployments (API_KEYS empty, ADMIN_API_KEYS set) key the
    bucket to the resolved admin principal, not the pre-auth client IP
    (#1095).

    Both tests are written to *distinguish* that gate from the pre-#1095
    rule (``if not settings.api_keys`` -> every request keyed by client IP):
    under the old rule all requests below share one per-client ``ip:``
    bucket with the same limit of 2, so each test's decisive assertion
    flips to 429. Each test therefore fails when the admin-only branch of
    ``RateLimitMiddleware._extract_key`` regresses to the old gate.
    """

    def test_valid_admin_credential_keys_the_principal_bucket(
        self, monkeypatch: pytest.MonkeyPatch, tight_limits: None
    ) -> None:
        monkeypatch.setenv("API_KEYS", json.dumps([]))
        configure_admin_api_keys(monkeypatch, "ops:secret")
        get_settings.cache_clear()
        app = _make_app()
        same_client = TestClient(app)
        # Same middleware instance, but a second client address: only the
        # bucket *identity* may decide whether it shares the admin's quota.
        other_client = TestClient(app, client=("203.0.113.9", 1234))
        auth = {"Authorization": "Bearer secret"}
        # Two requests as the admin exhaust the principal:ops bucket.
        assert same_client.get("/thing", headers=auth).status_code == 200
        assert same_client.get("/thing", headers=auth).status_code == 200
        # An invalid bearer from the same client falls into the untouched
        # ``ip:`` pre-auth bucket — 200, not the exhausted principal's 429.
        # (Old gate: same ``ip:`` bucket was exhausted above -> 429.)
        wrong = {"Authorization": "Bearer wrong"}
        assert same_client.get("/thing", headers=wrong).status_code == 200
        # A different client IP presenting the same valid secret shares the
        # exhausted principal bucket — no fresh quota from a new address.
        # (Old gate: fresh per-IP bucket -> 200.)
        assert other_client.get("/thing", headers=auth).status_code == 429

    def test_invalid_admin_bearer_falls_back_to_client_ip(
        self, monkeypatch: pytest.MonkeyPatch, tight_limits: None
    ) -> None:
        monkeypatch.setenv("API_KEYS", json.dumps([]))
        configure_admin_api_keys(monkeypatch, "ops:secret")
        get_settings.cache_clear()
        client = TestClient(_make_app())
        wrong = {"Authorization": "Bearer wrong"}
        # Invalid credentials share the bounded per-client-IP bucket:
        # header text cannot mint fresh quota, and the third request trips.
        assert client.get("/thing", headers=wrong).status_code == 200
        assert client.get("/thing", headers=wrong).status_code == 200
        assert client.get("/thing", headers=wrong).status_code == 429
        # Exhausting the ``ip:`` bucket never contaminated the principal
        # bucket: a valid admin bearer from the same client still succeeds.
        # (Old gate: it shares the exhausted ``ip:`` bucket -> 429.)
        valid = {"Authorization": "Bearer secret"}
        assert client.get("/thing", headers=valid).status_code == 200


class TestSessionCookieIdentityKeying:
    """#2315: cookie-only requests resolve through the same provider chain
    the endpoint dependency uses, so an authenticated BFF user gets their
    principal's quota instead of sharing the pre-auth ``ip:`` bucket with
    every other user behind the same proxy."""

    @pytest.fixture(autouse=True)
    def _reset_providers(self) -> None:
        # The auth provider chain is cached per settings in module-private
        # state; clear it so each test rebuilds the chain from its own env.
        auth_module._PROVIDER_CHAINS.clear()

    @pytest.fixture()
    def cookie_carol(self, tight_limits: None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
        """BFF-style deployment: JWT issuer + session cookie, key index also
        configured. The issuer's decode is stubbed to a fixed carol claims
        set — this test concerns bucket identity, not JWT verification."""
        monkeypatch.setenv("API_KEYS", json.dumps(["ops:index-secret"]))
        monkeypatch.setenv("AUTH_JWKS_URL", "https://idp.example/jwks")
        monkeypatch.setenv("AUTH_JWT_ISSUER", "https://idp.example")
        monkeypatch.setenv("AUTH_JWT_AUDIENCE", "maistro-api")
        monkeypatch.setenv("AUTH_SESSION_COOKIE", "maistro_session")
        get_settings.cache_clear()
        settings = get_settings()
        _cookie_provider, jwt_provider = build_auth_providers(settings)
        assert jwt_provider is not None

        async def decode(token: str) -> dict[str, object]:
            return {"sub": "carol", "realm_access": {"roles": []}}

        jwt_provider._decode_token = decode  # type: ignore[method-assign]
        return TestClient(_make_app())

    def test_cookie_only_requests_key_the_principal_bucket(self, cookie_carol: TestClient) -> None:
        cookie = {"Cookie": "maistro_session=cookie-jwt"}
        # Two cookie-only requests fill carol's principal bucket (limit 2).
        assert cookie_carol.get("/thing", headers=cookie).status_code == 200
        assert cookie_carol.get("/thing", headers=cookie).status_code == 200
        assert cookie_carol.get("/thing", headers=cookie).status_code == 429

    def test_exhausted_cookie_user_does_not_drain_the_ip_bucket(
        self, cookie_carol: TestClient
    ) -> None:
        """Regression gate: cookie users behind a shared proxy keep their own
        quota — exhausting carol's principal bucket leaves the connecting
        address's pre-auth bucket untouched."""
        cookie = {"Cookie": "maistro_session=cookie-jwt"}
        assert cookie_carol.get("/thing", headers=cookie).status_code == 200
        assert cookie_carol.get("/thing", headers=cookie).status_code == 200
        assert cookie_carol.get("/thing", headers=cookie).status_code == 429
        # Same TestClient address as carol's requests — still 200 because the
        # anonymous traffic keys to the ip: bucket carol never drew from.
        assert cookie_carol.get("/thing").status_code == 200

    def test_cookie_and_bearer_share_one_bucket_per_principal(
        self, cookie_carol: TestClient
    ) -> None:
        """The same principal is one bucket regardless of credential form —
        switching between cookie-only and bearer requests cannot mint a
        second, separate quota."""
        cookie = {"Cookie": "maistro_session=cookie-jwt"}
        bearer = {"Authorization": "Bearer cookie-jwt"}
        assert cookie_carol.get("/thing", headers=cookie).status_code == 200
        # The same issuer identity, presented as a bearer — same bucket.
        assert cookie_carol.get("/thing", headers=bearer).status_code == 200
        # Third request as the same principal, whichever form, is denied:
        # the two credential forms never summed into two fresh quotas.
        assert cookie_carol.get("/thing", headers=cookie).status_code == 429
        assert cookie_carol.get("/thing", headers=bearer).status_code == 429
        # The anonymous bucket stayed fresh: recognized credentials never
        # drew from it.
        assert cookie_carol.get("/thing").status_code == 200


class TestRateLimitExactContracts:
    def test_scheme_whitespace_and_delegation_service_principal_exact_match(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        configure_api_keys(monkeypatch, "conductor:rl-key")
        monkeypatch.setenv("TASK_DELEGATION_KEY", "delegation-key")
        client = TestClient(_make_app())

        # Exhaust principal:conductor bucket
        assert client.get("/thing", headers={"Authorization": "Bearer rl-key"}).status_code == 200
        assert client.get("/thing", headers={"Authorization": "Bearer rl-key"}).status_code == 200
        assert client.get("/thing", headers={"Authorization": "Bearer rl-key"}).status_code == 429

        # Non-bearer schemes both lexicographically > "bearer" and < "bearer" + empty token fall back to ip:
        assert client.get("/thing", headers={"Authorization": "Custom rl-key"}).status_code == 200
        assert client.get("/thing", headers={"Authorization": "Basic rl-key"}).status_code == 200
        assert client.get("/thing", headers={"Authorization": "Bearer   "}).status_code == 429

        # Delegation with mismatched service_principal (< "conductor" and > "conductor") stays on conductor's exhausted bucket
        for other_svc in ("aaa-svc", "zzz-svc"):
            env = sign_delegation_context(
                service_principal=other_svc,
                originating_principal="alice",
                key="delegation-key",
            )
            assert (
                client.get(
                    "/thing",
                    headers={"Authorization": "Bearer rl-key", DELEGATION_HEADER: env},
                ).status_code
                == 429
            )

    def test_exact_monotonic_duration_499_outcome_and_match_error_fallback(
        self, tight_limits: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        app = FastAPI()

        @app.get("/exact-dur")
        def exact_dur() -> dict[str, str]:
            return {"ok": "1"}

        @app.get("/client-closed")
        def client_closed() -> Response:
            return Response(status_code=499)

        app.add_middleware(RateLimitMiddleware)
        client = TestClient(app)

        # 499 // 100 == 4 ("4xx"), whereas 499 // 99 == 5 ("5xx")
        assert client.get("/client-closed").status_code == 499
        outcomes_499 = {
            s["labels"]["outcome"]
            for s in maistro_request_duration_seconds.collect()
            if s["labels"]["route"] == "/client-closed"
        }
        assert "4xx" in outcomes_499
        assert "5xx" not in outcomes_499

        # Exact duration = end - start (12.0 - 5.0 = 7.0; distinguishes -, +, *, /, //, %)
        def _sum_for(route: str, outcome: str) -> float:
            return sum(
                s["sum"]
                for s in maistro_request_duration_seconds.collect()
                if s["labels"] == {"route": route, "outcome": outcome}
            )

        before_200 = _sum_for("/exact-dur", "2xx")
        ticks_200 = iter([5.0, 12.0])
        monkeypatch.setattr(
            rate_limit_mod, "time", SimpleNamespace(monotonic=lambda: next(ticks_200))
        )
        assert client.get("/exact-dur").status_code == 200
        assert _sum_for("/exact-dur", "2xx") - before_200 == pytest.approx(7.0)

        # Next call trips 429 (client-closed + exact-dur = 2 calls in pre-auth ip bucket)
        before_429 = _sum_for("/exact-dur", "4xx")
        ticks_429 = iter([5.0, 12.0])
        monkeypatch.setattr(
            rate_limit_mod, "time", SimpleNamespace(monotonic=lambda: next(ticks_429))
        )
        assert client.get("/exact-dur").status_code == 429
        assert _sum_for("/exact-dur", "4xx") - before_429 == pytest.approx(7.0)

        # _match_route_template catches unexpected errors and returns "unrouted"
        class _BrokenApp:
            @property
            def routes(self) -> list[object]:
                raise RuntimeError("broken route table")

        broken_req = SimpleNamespace(app=_BrokenApp(), scope={})
        assert _match_route_template(broken_req) == "unrouted"  # type: ignore[arg-type]


class TestRateLimitPureASGIStreaming:
    def test_is_pure_asgi_middleware(self) -> None:
        assert not issubclass(RateLimitMiddleware, BaseHTTPMiddleware)

    async def test_streaming_response_delivers_chunks_without_buffering(self) -> None:
        first_delivered = asyncio.Event()
        app = FastAPI()

        @app.get("/sse")
        async def sse() -> StreamingResponse:
            async def gen() -> Any:
                yield b"data: 1\n\n"
                await asyncio.wait_for(first_delivered.wait(), timeout=2.0)
                yield b"data: 2\n\n"

            return StreamingResponse(gen(), media_type="text/event-stream")

        app.add_middleware(RateLimitMiddleware)
        sent: list[dict[str, Any]] = []

        async def _receive() -> dict[str, Any]:
            await asyncio.Event().wait()
            return {"type": "http.disconnect"}

        async def _send(message: dict[str, Any]) -> None:
            sent.append(message)
            if message["type"] == "http.response.body" and message.get("body") == b"data: 1\n\n":
                first_delivered.set()

        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/sse",
                "raw_path": b"/sse",
                "query_string": b"",
                "headers": [],
                "client": ("127.0.0.1", 12345),
                "server": ("testserver", 80),
            },
            _receive,
            _send,
        )

        body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
        assert body == b"data: 1\n\ndata: 2\n\n"


class TestInjectedRateLimiterBackend:
    def test_two_apps_sharing_one_backend_enforce_cluster_wide_quota(
        self, tight_limits: None
    ) -> None:

        shared_backend = InMemoryRateLimiter()

        def _app_with_shared() -> FastAPI:
            app = FastAPI()

            @app.get("/thing")
            def thing() -> dict[str, str]:
                return {"status": "ok"}

            app.add_middleware(RateLimitMiddleware, backend=shared_backend)
            return app

        pod_a = TestClient(_app_with_shared())
        pod_b = TestClient(_app_with_shared())

        assert pod_a.get("/thing").status_code == 200
        assert pod_b.get("/thing").status_code == 200
        denied = pod_a.get("/thing")
        assert denied.status_code == 429
        assert denied.headers["X-RateLimit-Limit"] == "2"
        assert denied.headers["X-RateLimit-Remaining"] == "0"
        assert "X-RateLimit-Reset" in denied.headers
        assert "Retry-After" in denied.headers
        assert denied.json()["error"]["type"] == "rate_limited"

    def test_injected_backend_enforces_burst_limit(self, monkeypatch: pytest.MonkeyPatch) -> None:

        monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "100")
        monkeypatch.setenv("RATE_LIMIT_BURST", "1")
        get_settings.cache_clear()

        shared_backend = InMemoryRateLimiter()
        app = FastAPI()

        @app.get("/thing")
        def thing() -> dict[str, str]:
            return {"status": "ok"}

        app.add_middleware(RateLimitMiddleware, backend=shared_backend)
        client = TestClient(app)

        assert client.get("/thing").status_code == 200
        burst_denied = client.get("/thing")
        assert burst_denied.status_code == 429
        assert burst_denied.headers["X-RateLimit-Remaining"] == "0"
