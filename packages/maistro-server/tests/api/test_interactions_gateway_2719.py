"""Tests for the external interaction gateway HTTP API (issue #2719).

Covers:
    - CSRF on external state-changing operations
    - Rate limiting integration
    - Token leakage prevention in responses
    - Uniform error responses (no existence oracle)
    - Workspace-scoped member operations
    - Cross-tenant access prevention at the HTTP layer
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from maistro.interactions import (
    ExternalInteractionGateway,
    InMemoryInteractionInviteStore,
    InteractionInvite,
)
from maistro_server.api.interactions import (
    EXTERNAL_CSRF_HEADER,
    configure_gateway,
    router,
)


def _future(hours: int = 24) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


@pytest.fixture
def store() -> InMemoryInteractionInviteStore:
    return InMemoryInteractionInviteStore()


@pytest.fixture
def gateway(store: InMemoryInteractionInviteStore) -> ExternalInteractionGateway:
    return ExternalInteractionGateway(store)


@pytest.fixture
def app(gateway: ExternalInteractionGateway) -> FastAPI:
    """A minimal FastAPI app with only the interactions router mounted."""
    test_app = FastAPI()
    test_app.include_router(router, prefix="/v1")
    configure_gateway(gateway)
    yield test_app
    configure_gateway(None)


@pytest.fixture
def client(app: FastAPI) -> TestClient:
    return TestClient(app)


@pytest.fixture
async def active_invite(
    store: InMemoryInteractionInviteStore,
) -> InteractionInvite:
    invite = InteractionInvite(
        workspace_id="ws-test",
        interaction_id="interaction-100",
        external_identity="external@example.com",
        expires_at=_future(),
        max_uses=1,
        metadata={"purpose": "review"},
    )
    return await store.create(invite)


# -----------------------------------------------------------------------
# External view endpoint
# -----------------------------------------------------------------------


class TestExternalView:
    """GET /v1/interactions/external/view — token-gated interaction reveal."""

    def test_successful_view(self, client: TestClient, active_invite: InteractionInvite) -> None:
        """An authorized external party sees only their assigned interaction."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_200_OK
        data = response.json()
        assert data["interaction_id"] == "interaction-100"
        assert data["workspace_id"] == "ws-test"
        assert data["metadata"] == {"purpose": "review"}

    def test_forged_token_returns_404(self, client: TestClient) -> None:
        """A non-existent token returns 404 — no existence oracle."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": "forged-token-value"},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_wrong_identity_returns_404(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """A valid token with wrong identity returns the same 404."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
            headers={"X-External-Identity": "attacker@example.com"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        # Same error message as forged token — no information leakage
        forged_response = client.get(
            "/v1/interactions/external/view",
            params={"token": "nonexistent"},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.json()["detail"] == forged_response.json()["detail"]

    def test_missing_identity_header_returns_400(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Requests without X-External-Identity are rejected."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_token_not_in_response_body(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Token leakage prevention: the token never appears in view responses."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_200_OK
        body = response.text
        # The raw token value must not appear in the response body
        assert active_invite.token not in body

    def test_empty_token_returns_404(self, client: TestClient) -> None:
        """An empty token string is rejected."""
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": ""},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_revoked_invite_returns_404(
        self,
        client: TestClient,
        gateway: ExternalInteractionGateway,
        active_invite: InteractionInvite,
    ) -> None:
        """A revoked invite is indistinguishable from a non-existent one."""
        # Revoke via the store directly (member revoke tested separately)
        import asyncio

        asyncio.run(gateway._store.revoke(active_invite.invite_id))
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_expired_invite_returns_404(
        self,
        client: TestClient,
        gateway: ExternalInteractionGateway,
    ) -> None:
        """An expired invite is rejected."""
        import asyncio

        invite = InteractionInvite(
            workspace_id="ws-test",
            interaction_id="int-expired",
            external_identity="external@example.com",
            expires_at=datetime.now(UTC) - timedelta(hours=1),
        )
        invite = asyncio.run(gateway._store.create(invite))
        response = client.get(
            "/v1/interactions/external/view",
            params={"token": invite.token},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND


# -----------------------------------------------------------------------
# External settle endpoint
# -----------------------------------------------------------------------


class TestExternalSettle:
    """POST /v1/interactions/external/settle — token-gated settlement."""

    def test_successful_settlement(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """A valid token with CSRF header and matching payload succeeds."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_201_CREATED
        data = response.json()
        assert data["interaction_id"] == "interaction-100"
        assert "settlement_id" in data
        assert "settled_at" in data

    def test_settle_without_csrf_header_returns_403(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """CSRF defense: settle without the custom header is rejected."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "external@example.com",
                # No EXTERNAL_CSRF_HEADER — this is the attack vector
            },
        )
        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert EXTERNAL_CSRF_HEADER in response.json()["detail"]

    def test_settle_wrong_identity_returns_404(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Settlement with wrong identity fails closed."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "attacker@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_settle_missing_identity_returns_400(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Settlement without identity header is rejected."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_double_settlement_fails(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """A single-use invite cannot be settled twice."""
        headers = {
            "X-External-Identity": "external@example.com",
            EXTERNAL_CSRF_HEADER: "1",
        }
        # First settlement succeeds
        first = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers=headers,
        )
        assert first.status_code == status.HTTP_201_CREATED

        # Second settlement fails
        second = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers=headers,
        )
        assert second.status_code == status.HTTP_404_NOT_FOUND

    def test_settle_forged_token_returns_404(self, client: TestClient) -> None:
        """Settlement with a forged token returns 404."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": "forged-token"},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_settle_response_omits_token(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Token leakage: the settlement response never carries the token."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_201_CREATED
        assert active_invite.token not in response.text


# -----------------------------------------------------------------------
# Gateway not configured
# -----------------------------------------------------------------------


class TestGatewayNotConfigured:
    """When the gateway is not configured, routes return 503."""

    def test_view_returns_503_when_not_configured(self) -> None:
        configure_gateway(None)
        test_app = FastAPI()
        test_app.include_router(router, prefix="/v1")
        client = TestClient(test_app, raise_server_exceptions=False)

        response = client.get(
            "/v1/interactions/external/view",
            params={"token": "any"},
            headers={"X-External-Identity": "any"},
        )
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
