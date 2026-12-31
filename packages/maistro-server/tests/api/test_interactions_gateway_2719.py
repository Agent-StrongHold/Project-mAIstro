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
    InteractionInviteStatus,
)
from maistro.workspaces import InMemoryWorkspaceStore
from maistro_server.api.interactions import (
    EXTERNAL_CSRF_HEADER,
    EXTERNAL_IDENTITY_HEADER,
    EXTERNAL_INVITATION_HEADER,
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
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: active_invite.token,
            },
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
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: "forged-token-value",
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_wrong_identity_returns_404(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """A valid token with wrong identity returns the same 404."""
        response = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "attacker@example.com",
                EXTERNAL_INVITATION_HEADER: active_invite.token,
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND
        # Same error message as forged token — no information leakage
        forged_response = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: "nonexistent",
            },
        )
        assert response.json()["detail"] == forged_response.json()["detail"]

    def test_missing_identity_header_returns_400(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Requests without X-External-Identity are rejected."""
        response = client.get(
            "/v1/interactions/external/view",
            headers={EXTERNAL_INVITATION_HEADER: active_invite.token},
        )
        assert response.status_code == status.HTTP_400_BAD_REQUEST

    def test_token_not_in_response_body(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Token leakage prevention: the token never appears in view responses."""
        response = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: active_invite.token,
            },
        )
        assert response.status_code == status.HTTP_200_OK
        body = response.text
        # The raw token value must not appear in the response body
        assert active_invite.token not in body

    def test_empty_token_returns_404(self, client: TestClient) -> None:
        """An empty token string is rejected."""
        response = client.get(
            "/v1/interactions/external/view",
            headers={"X-External-Identity": "external@example.com", EXTERNAL_INVITATION_HEADER: ""},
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
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: active_invite.token,
            },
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
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: invite.token,
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_query_token_does_not_authenticate_view(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """A token in the URL is not a credential, even when the value is real."""
        leaked = client.get(
            "/v1/interactions/external/view",
            params={"token": active_invite.token},
            headers={"X-External-Identity": "external@example.com"},
        )
        assert leaked.status_code == status.HTTP_404_NOT_FOUND
        accepted = client.get(
            "/v1/interactions/external/view",
            params={"token": "ignored"},
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_INVITATION_HEADER: active_invite.token,
            },
        )
        assert accepted.status_code == status.HTTP_200_OK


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
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: active_invite.token,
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
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: active_invite.token,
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
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: active_invite.token,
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
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: active_invite.token,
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
            EXTERNAL_INVITATION_HEADER: active_invite.token,
        }
        # First settlement succeeds
        first = client.post(
            "/v1/interactions/external/settle",
            json={"data": {"approved": True}},
            headers=headers,
        )
        assert first.status_code == status.HTTP_201_CREATED

        # Second settlement fails
        second = client.post(
            "/v1/interactions/external/settle",
            json={"data": {"approved": True}},
            headers=headers,
        )
        assert second.status_code == status.HTTP_404_NOT_FOUND

    def test_settle_forged_token_returns_404(self, client: TestClient) -> None:
        """Settlement with a forged token returns 404."""
        response = client.post(
            "/v1/interactions/external/settle",
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: "forged-token",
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
            json={"data": {"approved": True}},
            headers={
                EXTERNAL_INVITATION_HEADER: active_invite.token,
                "X-External-Identity": "external@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_201_CREATED
        assert active_invite.token not in response.text

    def test_query_token_does_not_authenticate_settle(
        self, client: TestClient, active_invite: InteractionInvite
    ) -> None:
        """Settlement ignores a token placed in the query string."""
        response = client.post(
            "/v1/interactions/external/settle",
            params={"token": active_invite.token},
            json={"data": {"approved": True}},
            headers={
                "X-External-Identity": "external@example.com",
                EXTERNAL_CSRF_HEADER: "1",
            },
        )
        assert response.status_code == status.HTTP_404_NOT_FOUND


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
            headers={"X-External-Identity": "any", EXTERNAL_INVITATION_HEADER: "any"},
        )
        assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE


# -----------------------------------------------------------------------
# The member half: where the token is minted, and where it can be closed
#
# The external routes above never issue a token — they only consume one.
# create/list/revoke are the only paths that put an invite credential into
# the world and the only paths that take it back, so "authorized non-member
# sees only the assigned interaction" and "revoked links fail closed" both
# depend on them being exercised, not just present.
# -----------------------------------------------------------------------


class TestMemberRoutes:
    """/v1/workspaces/{ws}/invites — canonical Workspace membership, never a session."""

    @pytest.fixture
    def member(self, gateway: ExternalInteractionGateway) -> tuple[TestClient, dict[str, str]]:
        """The router with the canonical Workspace store and three principals."""
        import asyncio

        from maistro_server.api import interactions as interactions_api
        from maistro_server.api import workspace_access
        from maistro_server.api.auth import verify_api_key
        from maistro_server.api.principal import Principal

        app = FastAPI()
        app.include_router(interactions_api.router, prefix="/v1")
        workspace_store = InMemoryWorkspaceStore()
        configure_gateway(gateway)
        workspace_access.configure_workspace_store(workspace_store)

        current: dict[str, Principal] = {}

        def _resolve() -> Principal:
            return current["principal"]

        app.dependency_overrides[verify_api_key] = _resolve
        client = TestClient(app)

        def _workspace(name: str, owner: str) -> str:
            return asyncio.run(
                workspace_store.create(creator_user_id=owner, name=name)
            ).workspace_id

        def _as(user_id: str) -> None:
            current["principal"] = Principal(user_id=user_id, roles=frozenset({"user"}))

        try:
            ws_a = _workspace("Alpha", "alice")
            ws_b = _workspace("Beta", "bob")
            _as("alice")
            yield client, {"ws_a": ws_a, "ws_b": ws_b, "as": lambda uid: _as(uid)}
        finally:
            client.close()
            app.dependency_overrides.clear()
            workspace_access.configure_workspace_store(None)
            configure_gateway(None)

    def _create(self, client: TestClient, ws: str, interaction_id: str, expires_at: str) -> dict:
        response = client.post(
            f"/v1/workspaces/{ws}/invites",
            json={
                "interaction_id": interaction_id,
                "external_identity": "ext@example.com",
                "expires_at": expires_at,
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    def test_create_returns_the_token_once_and_listing_never_repeats_it(
        self, member: tuple[TestClient, dict]
    ) -> None:
        """AC-3 token leakage: minted once to the member, absent from every read."""
        client, ids = member
        created = self._create(client, ids["ws_a"], "int-1", "2099-01-01T00:00:00Z")
        token = created["token"]
        assert token and created["status"] == "active"

        listed = client.get(f"/v1/workspaces/{ids['ws_a']}/invites")
        assert listed.status_code == 200
        assert [row["invite_id"] for row in listed.json()] == [created["invite_id"]]
        assert "token" not in listed.json()[0]
        assert token not in listed.text

        # The minted credential works, and only for its own interaction.
        viewed = client.get(
            "/v1/interactions/external/view",
            headers={"X-External-Identity": "ext@example.com", EXTERNAL_INVITATION_HEADER: token},
        )
        assert viewed.status_code == 200
        assert viewed.json()["interaction_id"] == "int-1"

    def test_no_session_or_cookie_is_minted_anywhere_on_this_surface(
        self, member: tuple[TestClient, dict]
    ) -> None:
        """AC-4 "no new broad sessions", proven on the response, not the object.

        ``ResolvedInvite`` carrying no session field is necessary but not
        sufficient: the leak that would matter is a ``Set-Cookie`` handing the
        browser an ambient credential the server then trusts, because that is
        what makes a fixed or planted value usable. Session fixation has no
        purchase while no response on the invite surface sets state.
        """
        client, ids = member
        created = self._create(client, ids["ws_a"], "int-cookie", "2099-01-01T00:00:00Z")

        for response in (
            client.get(
                "/v1/interactions/external/view",
                headers={
                    "X-External-Identity": "ext@example.com",
                    EXTERNAL_INVITATION_HEADER: created["token"],
                },
            ),
            client.post(
                "/v1/interactions/external/settle",
                json={"data": {"ok": True}},
                headers={
                    "X-External-Identity": "ext@example.com",
                    EXTERNAL_CSRF_HEADER: "1",
                    EXTERNAL_INVITATION_HEADER: created["token"],
                },
            ),
            client.get(f"/v1/workspaces/{ids['ws_a']}/invites"),
        ):
            assert response.status_code in (200, 201)
            assert "set-cookie" not in response.headers

    def test_naive_expiry_from_json_does_not_become_a_500(
        self, member: tuple[TestClient, dict]
    ) -> None:
        """The HTTP shape of the ``expires_at`` comparison crash.

        ``2099-01-01T00:00:00`` is valid ISO 8601 and pydantic hands it back
        naive; the expiry gate compares it against an aware ``now``, so the
        first external view raised ``TypeError`` and answered 500. A 500 is
        worse than a refusal here: it is loud, it is not the uniform 404, and
        it confirms the token is real.
        """
        client, ids = member
        created = self._create(client, ids["ws_a"], "int-naive", "2099-01-01T00:00:00")

        viewed = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "ext@example.com",
                EXTERNAL_INVITATION_HEADER: created["token"],
            },
        )
        assert viewed.status_code == 200
        assert viewed.json()["interaction_id"] == "int-naive"

    def test_lapsed_invite_is_listed_as_expired_not_active(
        self, member: tuple[TestClient, dict], gateway: ExternalInteractionGateway
    ) -> None:
        """The member's audit view cannot advertise an invite that is closed.

        Nothing sweeps ``status``, so every read derives it from the same
        ``expires_at`` rule the gateway refuses on. The stored row stays
        ACTIVE — ``test_effective_status_reports_expiry_without_rewriting_the_row``
        pins that — so this is a projection, not a second authority.
        """
        import asyncio

        client, ids = member
        created = self._create(client, ids["ws_a"], "int-late", "2000-01-01T00:00:00Z")
        assert created["status"] == "expired"
        stored = asyncio.run(gateway._store.get_by_id(created["invite_id"]))
        assert stored.status is InteractionInviteStatus.ACTIVE

        listed = client.get(f"/v1/workspaces/{ids['ws_a']}/invites")
        row = next(r for r in listed.json() if r["invite_id"] == created["invite_id"])
        assert row["status"] == "expired"

    def test_revoke_closes_the_token(self, member: tuple[TestClient, dict]) -> None:
        client, ids = member
        created = self._create(client, ids["ws_a"], "int-rev", "2099-01-01T00:00:00Z")

        revoked = client.delete(f"/v1/workspaces/{ids['ws_a']}/invites/{created['invite_id']}")
        assert revoked.status_code == 204

        viewed = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "ext@example.com",
                EXTERNAL_INVITATION_HEADER: created["token"],
            },
        )
        assert viewed.status_code == 404

    def test_cross_workspace_revoke_is_answered_as_unknown(
        self, member: tuple[TestClient, dict]
    ) -> None:
        """AC-2 cross-tenant, on the one route that takes an invite id as input.

        Bob may administer Beta. Presenting Alpha's invite id under /workspaces/
        {beta}/ must not revoke it and must not say the id exists: 403 would
        confirm it, so the guard answers exactly as an unknown id does.
        """
        client, ids = member
        created = self._create(client, ids["ws_a"], "int-a", "2099-01-01T00:00:00Z")

        client.get(f"/v1/workspaces/{ids['ws_b']}/invites")  # sanity: bob owns Beta
        ids["as"]("bob")
        stolen = client.delete(f"/v1/workspaces/{ids['ws_b']}/invites/{created['invite_id']}")
        assert stolen.status_code == 404
        assert stolen.json()["detail"] == "Invite not found"

        ids["as"]("alice")
        still_open = client.get(
            "/v1/interactions/external/view",
            headers={
                "X-External-Identity": "ext@example.com",
                EXTERNAL_INVITATION_HEADER: created["token"],
            },
        )
        assert still_open.status_code == 200

    def test_non_member_cannot_mint_or_enumerate(self, member: tuple[TestClient, dict]) -> None:
        """The member boundary is the canonical Workspace one, not a token."""
        client, ids = member
        ids["as"]("carol")
        minted = client.post(
            f"/v1/workspaces/{ids['ws_a']}/invites",
            json={
                "interaction_id": "int-nope",
                "external_identity": "ext@example.com",
                "expires_at": "2099-01-01T00:00:00Z",
            },
        )
        assert minted.status_code == 404
        listed = client.get(f"/v1/workspaces/{ids['ws_a']}/invites")
        assert listed.status_code == 404
        assert listed.json()["detail"] == "Workspace not found"


# -----------------------------------------------------------------------
# AC-3: rate limiting, on the door that has no other credential
# -----------------------------------------------------------------------


class TestExternalRateLimiting:
    """The external routes carry the canonical limit.

    ``test_rate_limit.py`` proves the middleware works; that is not this claim.
    The external surface is the only place on this server where an anonymous
    caller supplies its own credential, so it is the one worth pinning: a
    forged-token spray must be stopped by the shared limiter on the way to the
    gateway rather than after it.
    """

    def test_forged_token_spray_is_throttled_before_the_gateway(
        self, gateway: ExternalInteractionGateway, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from maistro.config.settings import get_settings
        from maistro_server.api.rate_limit import RateLimitMiddleware

        monkeypatch.setenv("RATE_LIMIT_PER_MINUTE", "2")
        monkeypatch.setenv("RATE_LIMIT_BURST", "0")
        get_settings.cache_clear()
        app = FastAPI()
        app.include_router(router, prefix="/v1")
        app.add_middleware(RateLimitMiddleware)
        configure_gateway(gateway)
        try:
            client = TestClient(app)
            codes = [
                client.get(
                    "/v1/interactions/external/view",
                    headers={
                        "X-External-Identity": "spray@example.com",
                        EXTERNAL_INVITATION_HEADER: f"forged-{i}",
                    },
                ).status_code
                for i in range(6)
            ]
            assert 429 in codes, f"spray was never throttled: {codes}"
            # Throttling must not have replaced the uniform refusal: the
            # requests that got through answered 404, as any forgery does.
            assert codes[0] == 404
        finally:
            configure_gateway(None)
            get_settings.cache_clear()


# -----------------------------------------------------------------------
# The convention that keeps live handlers out of the dead-code ledger
# -----------------------------------------------------------------------


def test_all_covers_every_route_handler() -> None:
    """Every ``@router`` handler is declared in the module's ``__all__``.

    FastAPI registers handlers from the decorators, which static import
    scanning cannot see. ``__all__`` is this repository's existing answer
    (a2a.py, catalog.py, user_model.py all state it) and it is what keeps a
    live route handler from re-entering the ``fastapi-route-handler`` Vulture
    ledger as unbanked debt a candidate cannot authorize. Declaring the drift
    here makes the failure message actionable instead of a ratchet red.
    """
    import ast
    from pathlib import Path

    import maistro_server.api.interactions as interactions_api

    source = Path(str(interactions_api.__file__)).read_text(encoding="utf-8")
    handlers = {
        node.name
        for node in ast.walk(ast.parse(source))
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(dec, ast.Call)
            and isinstance(dec.func, ast.Attribute)
            and isinstance(dec.func.value, ast.Name)
            and dec.func.value.id == "router"
            for dec in node.decorator_list
        )
    }
    missing = sorted(handlers - set(interactions_api.__all__))
    assert not missing, (
        f"route handlers missing from interactions.py __all__: {missing}. Declare "
        "them there rather than re-entering the fastapi-route-handler Vulture "
        "ledger as unbanked debt."
    )


# -----------------------------------------------------------------------
# The routes are actually callable, and actually document their headers
# -----------------------------------------------------------------------


class TestRouteRegistration:
    """Shape checks on the mounted router, independent of any store.

    A handler can be registered, listed by ``app.routes``, and still be
    uncallable — so the assertions belong on the generated schema rather than
    on a response this suite would have to authenticate to reach.
    """

    @pytest.fixture
    def schema(self) -> dict:
        app = FastAPI()
        app.include_router(router, prefix="/v1")
        return app.openapi()

    def test_member_routes_take_the_canonical_auth_dependency(self, schema: dict) -> None:
        """``Depends(RequireAuth)`` makes an endpoint uncallable for everyone.

        ``RequireAuth`` is *already* an ``Annotated`` alias carrying
        ``Depends(verify_api_key)``. Wrapping it in ``Depends`` again hands
        FastAPI an alias to introspect as a callable, and the route starts
        demanding ``args`` and ``kwargs`` as required query parameters:
        authentication never runs, the workspace store is never consulted, and
        the endpoint stays mounted while refusing every real call with 422.
        This is the shape that bug leaves behind.
        """
        for operation in ("post", "get"):
            params = {
                (p["name"], p["in"])
                for p in schema["paths"]["/v1/workspaces/{workspace_id}/invites"][operation].get(
                    "parameters", []
                )
            }
            assert ("args", "query") not in params, f"{operation} introspected the alias"
            assert ("kwargs", "query") not in params, f"{operation} introspected the alias"
            assert ("workspace_id", "path") in params

    def test_settle_documents_the_header_it_enforces(self, schema: dict) -> None:
        """The CSRF contract is declared, not just enforced.

        A custom header the code reads off ``request.headers`` without
        declaring is invisible to the client that has to send it — and a
        declared parameter nobody reads is the mirror defect. Both halves of
        that pair are pinned: this asserts the schema names the header, and
        ``test_settle_without_csrf_header_returns_403`` asserts the code acts
        on it.
        """
        params = {
            (p["name"].lower(), p["in"])
            for p in schema["paths"]["/v1/interactions/external/settle"]["post"].get(
                "parameters", []
            )
        }
        assert ("x-external-request", "header") in params
        assert ("x-external-identity", "header") in params
        assert ("x-interaction-invitation", "header") in params
        assert ("token", "query") not in params

    def test_external_view_declares_no_session_surface(self, schema: dict) -> None:
        """No cookie parameter, so no ambient credential to fix or plant.

        The external view authenticates with the invitation header and one
        identity header. A query token would put the credential in the URL.
        Anything else in its parameter list — a cookie, an authorization
        scheme — would mean the gateway had grown a session, which AC-4
        forbids.
        """
        get = schema["paths"]["/v1/interactions/external/view"]["get"]
        params = {(p["name"].lower(), p["in"]) for p in get.get("parameters", [])}
        assert params == {
            ("x-external-identity", "header"),
            ("x-interaction-invitation", "header"),
        }
        assert not get.get("security"), "external view acquired an auth scheme"


class TestSettlementAuditTrail:
    """The settlement record is auditable without becoming a token store.

    ``InteractionSettlement.token_hash`` exists so a settlement can be tied
    back to its credential after the credential is gone. That only holds if
    every copy the server makes carries the digest, which includes the log
    line: a settlement audit that reproduced the invitation header would move
    the credential out of the request and into every shipper the deployment
    runs, and out of the reach of the hash-only rule.
    """

    def test_settlement_audit_log_names_hash_not_token(
        self,
        client: TestClient,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        import logging

        with caplog.at_level(logging.INFO, logger="maistro_server.api.interactions"):
            response = client.post(
                "/v1/interactions/external/settle",
                json={"data": {"approved": True}},
                headers={
                    EXTERNAL_INVITATION_HEADER: active_invite.token,
                    "X-External-Identity": "external@example.com",
                    EXTERNAL_CSRF_HEADER: "1",
                },
            )
        assert response.status_code == 201

        settlement_lines = [
            r.getMessage() for r in caplog.records if "interaction settled" in r.getMessage()
        ]
        assert settlement_lines, "a settlement produced no audit record"
        recorded = settlement_lines[0]
        # The digest is there, so the row is correlatable...
        assert store.settlements[0].token_hash in recorded
        # ...and the credential is not, so it is not a copy of it.
        assert active_invite.token not in recorded


# -----------------------------------------------------------------------
# The CORS boundary: the external surface must be reachable from a browser
# -----------------------------------------------------------------------


class TestCorsBoundary:
    """The external headers must survive preflight on the production app.

    Every other test in this file mounts the router on a bare app, with no
    middleware — which is exactly the configuration that cannot see a CORS
    omission. The external party in #2719 is a browser: its only credentials
    are the invitation header plus the identity and CSRF headers, and the settle
    route refuses without ``X-External-Request``. A header missing from the
    production allow-list turns the preflight into a 400 "Disallowed CORS
    headers" that never reaches the handler, so the surface would be mounted,
    tested green, and unreachable. Same seam
    ``test_the_idempotency_key_header_is_allowed_cross_origin`` guards for the
    task-submission contract (#1176).
    """

    @staticmethod
    def _cors_middleware():
        from maistro_server.main import app

        cors = [m for m in app.user_middleware if m.cls.__name__ == "CORSMiddleware"]
        assert cors, "the app no longer installs CORSMiddleware"
        return app, cors[0]

    def test_external_headers_are_on_the_cors_allow_list(self) -> None:
        _, cors = self._cors_middleware()
        allow_headers = set(cors.kwargs["allow_headers"])
        assert EXTERNAL_IDENTITY_HEADER in allow_headers
        assert EXTERNAL_CSRF_HEADER in allow_headers
        assert EXTERNAL_INVITATION_HEADER in allow_headers

    def test_a_browsers_settle_preflight_is_answered(self) -> None:
        """The claim is the response, not the list the app was handed.

        An allow-list entry that the middleware never reaches — a wildcard
        swallowed by a narrower rule, a header name that drifted from the one
        the route parses — reads identical here and fails in the browser. So
        this drives the real middleware stack with the real preflight a
        cross-origin client sends, and asks what it got back.
        """
        from fastapi.testclient import TestClient

        app, cors = self._cors_middleware()
        origins = cors.kwargs["allow_origins"]
        assert origins, "no trusted origin configured, so the preflight proves nothing"

        # No context manager: entering it would run the runtime lifespan and
        # start the task queue, neither of which a preflight touches.
        client = TestClient(app)
        response = client.options(
            "/v1/interactions/external/settle",
            headers={
                "Origin": origins[0],
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": (
                    f"{EXTERNAL_IDENTITY_HEADER.lower()}, {EXTERNAL_CSRF_HEADER.lower()}, "
                    f"{EXTERNAL_INVITATION_HEADER.lower()}"
                ),
            },
        )
        assert response.status_code == 200, response.text
        allowed = {
            h.strip().lower()
            for h in response.headers.get("access-control-allow-headers", "").split(",")
        }
        assert EXTERNAL_IDENTITY_HEADER.lower() in allowed
        assert EXTERNAL_CSRF_HEADER.lower() in allowed
        assert EXTERNAL_INVITATION_HEADER.lower() in allowed
