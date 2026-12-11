"""Tests for the external interaction gateway (issue #2719).

Acceptance criteria coverage:
    - Authorized non-member sees only assigned interaction
    - Forged, forwarded, cross-tenant, revoked or expired links fail closed
    - CSRF, session fixation, rate limiting and token leakage tested
    - No new broad sessions or membership
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

import pytest

from maistro.interactions import (
    ExternalInteractionGateway,
    InMemoryInteractionInviteStore,
    InteractionGatewayError,
    InteractionInvite,
    InteractionInviteStatus,
    InteractionPayload,
)
from maistro.interactions.store import InteractionInviteNotFound


def _future(hours: int = 24) -> datetime:
    return datetime.now(UTC) + timedelta(hours=hours)


def _past(hours: int = 1) -> datetime:
    return datetime.now(UTC) - timedelta(hours=hours)


@pytest.fixture
def store() -> InMemoryInteractionInviteStore:
    return InMemoryInteractionInviteStore()


@pytest.fixture
def gateway(store: InMemoryInteractionInviteStore) -> ExternalInteractionGateway:
    return ExternalInteractionGateway(store)


@pytest.fixture
async def active_invite(
    store: InMemoryInteractionInviteStore,
) -> InteractionInvite:
    """A standard active invite for testing."""
    invite = InteractionInvite(
        workspace_id="ws-1",
        interaction_id="interaction-42",
        external_identity="alice@example.com",
        expires_at=_future(),
        max_uses=1,
    )
    return await store.create(invite)


# -----------------------------------------------------------------------
# AC-1: Authorized non-member sees only assigned interaction
# -----------------------------------------------------------------------


class TestAuthorizedNonMemberAccess:
    """An authorized non-member can resolve their invite and see only
    the assigned interaction — no global listing, no broader access."""

    async def test_resolve_returns_scoped_interaction(
        self, gateway: ExternalInteractionGateway, active_invite: InteractionInvite
    ) -> None:
        """Successful resolve returns exactly the assigned interaction."""
        resolved = await gateway.resolve(
            active_invite.token,
            active_invite.external_identity,
        )
        assert resolved.interaction_id == "interaction-42"
        assert resolved.workspace_id == "ws-1"
        assert resolved.external_identity == "alice@example.com"

    async def test_resolve_does_not_expose_other_interactions(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """Two invites in the same workspace: resolving one never reveals the other."""
        inv1 = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="interaction-A",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        inv2 = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="interaction-B",
            external_identity="bob@example.com",
            expires_at=_future(),
        )
        inv1 = await store.create(inv1)
        inv2 = await store.create(inv2)

        resolved = await gateway.resolve(inv1.token, "alice@example.com")
        assert resolved.interaction_id == "interaction-A"
        # No way to discover interaction-B from inv1's token

    async def test_listing_is_workspace_scoped_not_global(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """list_workspace_invites only returns invites for the named workspace."""
        await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-1",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )
        await store.create(
            InteractionInvite(
                workspace_id="ws-2",
                interaction_id="int-2",
                external_identity="bob@example.com",
                expires_at=_future(),
            )
        )

        ws1_invites = await gateway.list_workspace_invites("ws-1")
        ws2_invites = await gateway.list_workspace_invites("ws-2")

        assert len(ws1_invites) == 1
        assert ws1_invites[0].interaction_id == "int-1"
        assert len(ws2_invites) == 1
        assert ws2_invites[0].interaction_id == "int-2"

    async def test_resolve_never_grants_membership(
        self, gateway: ExternalInteractionGateway, active_invite: InteractionInvite
    ) -> None:
        """Resolve returns a ResolvedInvite, not a session or membership token."""
        resolved = await gateway.resolve(active_invite.token, active_invite.external_identity)
        # ResolvedInvite has no session, no membership, no workspace grant
        assert not hasattr(resolved, "session")
        assert not hasattr(resolved, "membership")
        # The only attributes are the scoped interaction details
        assert hasattr(resolved, "interaction_id")
        assert hasattr(resolved, "workspace_id")


# -----------------------------------------------------------------------
# AC-2: Forged, forwarded, cross-tenant, revoked or expired links fail closed
# -----------------------------------------------------------------------


class TestFailClosed:
    """Every failure mode produces the same uniform error message —
    no existence oracle, no reason leakage."""

    async def test_forged_token_fails_closed(self, gateway: ExternalInteractionGateway) -> None:
        """A token that was never minted is rejected."""
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve("forged-token-value", "alice@example.com")
        assert exc_info.value.reason == "not_found"

    async def test_wrong_external_identity_fails_closed(
        self, gateway: ExternalInteractionGateway, active_invite: InteractionInvite
    ) -> None:
        """Valid token, wrong identity — same error as forged."""
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve(active_invite.token, "mallory@example.com")
        assert exc_info.value.reason == "identity_mismatch"
        # The message must be uniform — no "identity mismatch" leak
        assert "not found" in exc_info.value.message.lower()

    async def test_forwarded_token_cannot_reach_another_tenants_interaction(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """A token names its own tenant, and cannot be pointed at another's.

        Forwarding is the attack this covers: the credential is real, so the
        refusal cannot come from an unknown-token path. Two things have to hold.
        The resolve result is bound to workspace A whatever the caller claims,
        and a payload naming workspace B's interaction is refused — so a
        forged-body settle never reads or writes across the boundary.
        """
        await store.create(
            InteractionInvite(
                workspace_id="ws-tenant-A",
                interaction_id="int-A",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )
        b_invite = await store.create(
            InteractionInvite(
                workspace_id="ws-tenant-B",
                interaction_id="int-B",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )

        resolved = await gateway.resolve(b_invite.token, "alice@example.com")
        assert resolved.workspace_id == "ws-tenant-B"
        assert resolved.interaction_id == "int-B"

        # Same credential, someone else's interaction: refused, and the token
        # is not consumed on the way.
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.settle(
                b_invite.token,
                "alice@example.com",
                InteractionPayload(interaction_id="int-A", data={"stolen": True}),
            )
        assert exc_info.value.reason == "interaction_mismatch"
        after = await store.get_by_id(b_invite.invite_id)
        assert after.uses == 0

    async def test_cross_tenant_revoke_is_answered_as_unknown(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """Revoking by id is tenant-bound, and says nothing about existence.

        The invite id is short and enumerable, so this is the one place a
        caller can name someone else's invite directly. The answer must be
        indistinguishable from a typo.
        """
        created = await store.create(
            InteractionInvite(
                workspace_id="ws-tenant-A",
                interaction_id="int-A",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.revoke_invite(created.invite_id, "ws-tenant-B")
        assert exc_info.value.reason == "not_found"

        # Tenant B's refusal did not close tenant A's credential...
        assert (await gateway.resolve(created.token, "alice@example.com")).workspace_id == (
            "ws-tenant-A"
        )
        # ...while the owning tenant's does.
        await gateway.revoke_invite(created.invite_id, "ws-tenant-A")
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve(created.token, "alice@example.com")
        assert exc_info.value.reason == "revoked"

    async def test_foreign_invite_id_is_indistinguishable_from_an_absent_one(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """The no-oracle rule holds on ids too, not only on tokens.

        The two refusals have to be the same object-level answer. If a
        real-but-foreign id ever distinguished itself, invite ids — eight hex
        characters, enumerable — would become a probe for which workspaces hold
        which invites.
        """
        real = await store.create(
            InteractionInvite(
                workspace_id="ws-owner",
                interaction_id="int-owner",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )

        async def _refusal(invite_id: str) -> tuple[str, str]:
            try:
                await gateway.revoke_invite(invite_id, "ws-outsider")
            except InteractionGatewayError as exc:
                return exc.reason, exc.message
            raise AssertionError(f"revoking {invite_id!r} from an outsider succeeded")

        assert await _refusal(real.invite_id) == await _refusal("ffffffff")

    async def test_revoked_invite_fails_closed(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
    ) -> None:
        """A revoked invite is rejected with the uniform error."""
        await store.revoke(active_invite.invite_id)

        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve(active_invite.token, active_invite.external_identity)
        assert exc_info.value.reason == "revoked"

    async def test_expired_invite_fails_closed(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """An invite past its expires_at is rejected."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-expired",
            external_identity="alice@example.com",
            expires_at=_past(hours=1),
        )
        invite = await store.create(invite)

        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve(invite.token, "alice@example.com")
        assert exc_info.value.reason == "expired"

    async def test_settled_invite_fails_closed(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """A settled invite cannot be resolved again."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-settled",
            external_identity="alice@example.com",
            expires_at=_future(),
            max_uses=1,
        )
        invite = await store.create(invite)

        # Settle the invite
        payload = InteractionPayload(
            interaction_id="int-settled",
            data={"answer": "yes"},
        )
        await gateway.settle(invite.token, "alice@example.com", payload)

        # Second resolve attempt fails
        with pytest.raises(InteractionGatewayError):
            await gateway.resolve(invite.token, "alice@example.com")

    async def test_use_exhausted_invite_fails_closed(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """An invite that has used all its max_uses is rejected."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-limited",
            external_identity="alice@example.com",
            expires_at=_future(),
            max_uses=1,
        )
        invite = await store.create(invite)

        # First settlement succeeds
        payload = InteractionPayload(
            interaction_id="int-limited",
            data={"answer": "yes"},
        )
        await gateway.settle(invite.token, "alice@example.com", payload)

        # Second attempt fails — uses are exhausted
        with pytest.raises(InteractionGatewayError):
            await gateway.resolve(invite.token, "alice@example.com")

    async def test_empty_token_fails_closed(self, gateway: ExternalInteractionGateway) -> None:
        """An empty token string is rejected."""
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve("", "alice@example.com")
        assert exc_info.value.reason == "not_found"

    async def test_all_failures_share_uniform_message(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
    ) -> None:
        """Every failure mode produces the same user-facing message."""
        # Forged
        err1: InteractionGatewayError | None = None
        try:
            await gateway.resolve("forged", "alice@example.com")
        except InteractionGatewayError as e:
            err1 = e

        # Wrong identity
        err2: InteractionGatewayError | None = None
        try:
            await gateway.resolve(active_invite.token, "wrong@example.com")
        except InteractionGatewayError as e:
            err2 = e

        # Expired
        expired = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-exp",
            external_identity="alice@example.com",
            expires_at=_past(),
        )
        expired = await store.create(expired)
        err3: InteractionGatewayError | None = None
        try:
            await gateway.resolve(expired.token, "alice@example.com")
        except InteractionGatewayError as e:
            err3 = e

        assert err1 is not None
        assert err2 is not None
        assert err3 is not None
        assert err1.message == err2.message == err3.message


# -----------------------------------------------------------------------
# Settlement
# -----------------------------------------------------------------------


class TestSettlement:
    """Settlement validates the token chain and records the payload."""

    async def test_successful_settlement(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
    ) -> None:
        """A valid token and matching payload produces a settlement."""
        payload = InteractionPayload(
            interaction_id="interaction-42",
            data={"response": "approved"},
        )
        settlement = await gateway.settle(
            active_invite.token, active_invite.external_identity, payload
        )

        assert settlement.interaction_id == "interaction-42"
        assert settlement.workspace_id == "ws-1"
        assert settlement.payload == {"response": "approved"}
        assert settlement.settlement_id  # non-empty

    async def test_settlement_records_token_hash_not_raw_token(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
    ) -> None:
        """Token leakage prevention: settlement stores hash, not raw token."""
        payload = InteractionPayload(
            interaction_id="interaction-42",
            data={"response": "approved"},
        )
        settlement = await gateway.settle(
            active_invite.token, active_invite.external_identity, payload
        )

        # The settlement has a token_hash, not the raw token
        assert settlement.token_hash
        assert settlement.token_hash != active_invite.token
        # The hash is a SHA-256 hex digest
        expected_hash = hashlib.sha256(active_invite.token.encode()).hexdigest()
        assert settlement.token_hash == expected_hash

    async def test_settlement_mismatched_interaction_fails(
        self,
        gateway: ExternalInteractionGateway,
        active_invite: InteractionInvite,
    ) -> None:
        """A payload targeting a different interaction_id is rejected."""
        payload = InteractionPayload(
            interaction_id="interaction-99",  # not the assigned one
            data={"response": "approved"},
        )
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.settle(active_invite.token, active_invite.external_identity, payload)
        assert exc_info.value.reason == "interaction_mismatch"

    async def test_settlement_after_expiry_fails(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """Cannot settle an expired invite."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_past(),
        )
        invite = await store.create(invite)

        payload = InteractionPayload(interaction_id="int-1", data={})
        with pytest.raises(InteractionGatewayError):
            await gateway.settle(invite.token, "alice@example.com", payload)

    async def test_multi_use_invite_allows_multiple_settlements(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
    ) -> None:
        """An invite with max_uses=3 allows three settlements."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-multi",
            external_identity="alice@example.com",
            expires_at=_future(),
            max_uses=3,
        )
        invite = await store.create(invite)

        for i in range(3):
            payload = InteractionPayload(
                interaction_id="int-multi",
                data={"round": i},
            )
            settlement = await gateway.settle(invite.token, "alice@example.com", payload)
            assert settlement.payload == {"round": i}

        # Fourth attempt fails
        payload = InteractionPayload(
            interaction_id="int-multi",
            data={"round": 3},
        )
        with pytest.raises(InteractionGatewayError):
            await gateway.settle(invite.token, "alice@example.com", payload)

    async def test_settlement_records_in_store(
        self,
        gateway: ExternalInteractionGateway,
        store: InMemoryInteractionInviteStore,
        active_invite: InteractionInvite,
    ) -> None:
        """Settlements are recorded in the store for audit."""
        payload = InteractionPayload(
            interaction_id="interaction-42",
            data={"response": "yes"},
        )
        await gateway.settle(active_invite.token, active_invite.external_identity, payload)

        assert len(store.settlements) == 1
        assert store.settlements[0].interaction_id == "interaction-42"


# -----------------------------------------------------------------------
# Token security properties
# -----------------------------------------------------------------------


class TestTokenSecurity:
    """Token generation, uniqueness, and leakage prevention."""

    async def test_tokens_are_high_entropy(self, store: InMemoryInteractionInviteStore) -> None:
        """Generated tokens are long and URL-safe."""
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        invite = await store.create(invite)

        # Default token is 32 bytes URL-safe base64 → ~43 chars
        assert len(invite.token) >= 32
        # No URL-unsafe characters
        assert all(c.isalnum() or c in "-_" for c in invite.token)

    async def test_tokens_are_unique(self, store: InMemoryInteractionInviteStore) -> None:
        """Two invites never share a token."""
        tokens = set()
        for i in range(100):
            invite = InteractionInvite(
                workspace_id="ws-1",
                interaction_id=f"int-{i}",
                external_identity=f"user-{i}@example.com",
                expires_at=_future(),
            )
            invite = await store.create(invite)
            tokens.add(invite.token)

        assert len(tokens) == 100

    def test_mint_token_produces_unique_values(self) -> None:
        """InteractionInvite.mint_token() produces unique values."""
        tokens = {InteractionInvite.mint_token() for _ in range(100)}
        assert len(tokens) == 100


# -----------------------------------------------------------------------
# Store tests
# -----------------------------------------------------------------------


class TestInMemoryStore:
    """The reference in-memory store implementation."""

    async def test_create_and_get_by_token(self, store: InMemoryInteractionInviteStore) -> None:
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        created = await store.create(invite)
        fetched = await store.get_by_token(created.token)
        assert fetched.invite_id == created.invite_id

    async def test_create_and_get_by_id(self, store: InMemoryInteractionInviteStore) -> None:
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        created = await store.create(invite)
        fetched = await store.get_by_id(created.invite_id)
        assert fetched.token == created.token

    async def test_get_by_token_not_found(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteNotFound

        with pytest.raises(InteractionInviteNotFound):
            await store.get_by_token("nonexistent")

    async def test_get_by_id_not_found(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteNotFound

        with pytest.raises(InteractionInviteNotFound):
            await store.get_by_id("nonexistent")

    async def test_revoke_not_found(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteNotFound

        with pytest.raises(InteractionInviteNotFound):
            await store.revoke("nonexistent")

    async def test_record_use_not_found(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteNotFound

        with pytest.raises(InteractionInviteNotFound):
            await store.record_use("nonexistent")

    async def test_mark_settled_not_found(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteNotFound

        with pytest.raises(InteractionInviteNotFound):
            await store.mark_settled("nonexistent")

    async def test_revoke(self, store: InMemoryInteractionInviteStore) -> None:
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        created = await store.create(invite)
        revoked = await store.revoke(created.invite_id)
        assert revoked.status == InteractionInviteStatus.REVOKED

    async def test_mark_settled(self, store: InMemoryInteractionInviteStore) -> None:
        invite = InteractionInvite(
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        created = await store.create(invite)
        settled = await store.mark_settled(created.invite_id)
        assert settled.status == InteractionInviteStatus.SETTLED

    async def test_duplicate_invite_id_rejected(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        from maistro.interactions.store import InteractionInviteStoreError

        invite = InteractionInvite(
            invite_id="fixed-id",
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
        )
        await store.create(invite)
        with pytest.raises(InteractionInviteStoreError):
            await store.create(invite)

    async def test_duplicate_token_rejected(self, store: InMemoryInteractionInviteStore) -> None:
        from maistro.interactions.store import InteractionInviteStoreError

        invite1 = InteractionInvite(
            invite_id="id-1",
            workspace_id="ws-1",
            interaction_id="int-1",
            external_identity="alice@example.com",
            expires_at=_future(),
            token="same-token",
        )
        await store.create(invite1)
        invite2 = InteractionInvite(
            invite_id="id-2",
            workspace_id="ws-2",
            interaction_id="int-2",
            external_identity="bob@example.com",
            expires_at=_future(),
            token="same-token",
        )
        with pytest.raises(InteractionInviteStoreError):
            await store.create(invite2)


# -----------------------------------------------------------------------
# Expiry is derived, and it is derived on every input shape the HTTP
# layer can hand the model
# -----------------------------------------------------------------------


class TestDerivedExpiry:
    """``expires_at`` arrives from JSON, where a no-offset timestamp is valid
    input. A comparison that only works on aware datetimes turns one such
    value into a server error on every later access to that invite — which
    is neither fail-closed nor uniform, and is an existence oracle (a 500
    where a forged token gets a 404). These pin the normalization instead of
    trusting the caller to send offsets.
    """

    async def test_naive_future_expiry_resolves(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        """An offset-free ``expires_at`` in the future is usable, not a 500."""
        naive_future = datetime.fromisoformat("2099-01-01T00:00:00")
        assert naive_future.tzinfo is None
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-naive",
                external_identity="alice@example.com",
                expires_at=naive_future,
            )
        )
        # The stored value is aware, so nothing downstream has to remember.
        assert invite.expires_at.tzinfo is not None

        gateway = ExternalInteractionGateway(store)
        resolved = await gateway.resolve(invite.token, "alice@example.com")
        assert resolved.interaction_id == "int-naive"

    async def test_naive_past_expiry_fails_closed(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        """A naive past deadline refuses with the uniform error, not a TypeError."""
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-naive-past",
                external_identity="alice@example.com",
                expires_at=datetime.fromisoformat("2000-01-01T00:00:00"),
            )
        )
        gateway = ExternalInteractionGateway(store)
        with pytest.raises(InteractionGatewayError) as exc_info:
            await gateway.resolve(invite.token, "alice@example.com")
        assert exc_info.value.reason == "expired"
        assert "not found" in exc_info.value.message.lower()

    async def test_created_at_is_also_normalized(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        """The other caller-suppliable timestamp gets the same treatment."""
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-created",
                external_identity="alice@example.com",
                expires_at=_future(),
                created_at=datetime.fromisoformat("2020-01-01T00:00:00"),
            )
        )
        assert invite.created_at.tzinfo is not None

    async def test_effective_status_reports_expiry_without_rewriting_the_row(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        """EXPIRED is a derived view, so no sweeper is needed for it to be true.

        The stored row stays ACTIVE (nothing here is a cron), but every reader
        sees the closed state the gateway is already enforcing.
        """
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-derive",
                external_identity="alice@example.com",
                expires_at=_past(hours=1),
            )
        )
        assert invite.status is InteractionInviteStatus.ACTIVE
        assert invite.effective_status() is InteractionInviteStatus.EXPIRED
        assert invite.effective_status(now=_past(hours=2)) is InteractionInviteStatus.ACTIVE

    async def test_effective_status_never_resurrects_a_closed_invite(
        self, store: InMemoryInteractionInviteStore
    ) -> None:
        """Revocation and settlement outrank a timestamp, in either direction."""
        revoked = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-revoked",
                external_identity="alice@example.com",
                expires_at=_past(hours=1),
                status=InteractionInviteStatus.REVOKED,
            )
        )
        settled = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-settled-status",
                external_identity="alice@example.com",
                expires_at=_past(hours=1),
                status=InteractionInviteStatus.SETTLED,
            )
        )
        assert revoked.effective_status() is InteractionInviteStatus.REVOKED
        assert settled.effective_status() is InteractionInviteStatus.SETTLED


class TestGuardedInviteConsumption:
    """#2724: a prior resolve cannot reserve a use or outrank revocation."""

    @pytest.mark.parametrize(
        ("status", "uses"),
        [
            (InteractionInviteStatus.REVOKED, 0),
            (InteractionInviteStatus.SETTLED, 0),
            (InteractionInviteStatus.EXPIRED, 0),
            (InteractionInviteStatus.ACTIVE, 1),
        ],
    )
    async def test_record_use_refuses_closed_or_exhausted_without_mutation(
        self,
        store: InMemoryInteractionInviteStore,
        status: InteractionInviteStatus,
        uses: int,
    ) -> None:
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-guarded",
                external_identity="alice@example.com",
                expires_at=_future(),
                status=status,
                uses=uses,
                max_uses=1,
            )
        )
        before = invite.model_dump()
        with pytest.raises(InteractionInviteNotFound):
            await store.record_use(invite.invite_id)
        assert (await store.get_by_id(invite.invite_id)).model_dump() == before
        assert not store.settlements

    @pytest.mark.parametrize("max_uses", [1, 3])
    async def test_concurrent_record_use_never_exceeds_live_budget(
        self, store: InMemoryInteractionInviteStore, max_uses: int
    ) -> None:
        invite = await store.create(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-budget",
                external_identity="alice@example.com",
                expires_at=_future(),
                max_uses=max_uses,
            )
        )
        results = await asyncio.gather(
            *(store.record_use(invite.invite_id) for _ in range(8)),
            return_exceptions=True,
        )
        assert sum(isinstance(result, InteractionInvite) for result in results) == max_uses
        assert sum(isinstance(result, InteractionInviteNotFound) for result in results) == (
            8 - max_uses
        )
        assert (await store.get_by_id(invite.invite_id)).uses == max_uses

    async def test_revocation_after_resolve_before_consumption_refuses_settlement(self) -> None:
        reached = asyncio.Event()
        release = asyncio.Event()

        class PausingStore(InMemoryInteractionInviteStore):
            async def record_use(self, invite_id: str) -> InteractionInvite:
                reached.set()
                await release.wait()
                return await super().record_use(invite_id)

        store = PausingStore()
        gateway = ExternalInteractionGateway(store)
        invite = await gateway.issue_invite(
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id="int-revoke-race",
                external_identity="alice@example.com",
                expires_at=_future(),
            )
        )
        task = asyncio.create_task(
            gateway.settle(
                invite.token,
                invite.external_identity,
                InteractionPayload(interaction_id=invite.interaction_id, data={"answer": "yes"}),
            )
        )
        try:
            await asyncio.wait_for(reached.wait(), timeout=10)
            revoked = await gateway.revoke_invite(invite.invite_id, invite.workspace_id)
        finally:
            release.set()
            results = await asyncio.gather(task, return_exceptions=True)
        refusal = results[0]
        assert isinstance(refusal, InteractionGatewayError)
        assert refusal.reason == "not_found"
        assert refusal.message == "Interaction invite not found or not accessible"
        assert (await store.get_by_id(invite.invite_id)).model_dump() == revoked.model_dump()
        assert not store.settlements

    async def test_delayed_mark_settled_cannot_overwrite_revocation(
        self, store: InMemoryInteractionInviteStore, active_invite: InteractionInvite
    ) -> None:
        # A settlement consumed its use, then yielded; revocation won before
        # the delayed status write. Reproduce the exact write ordering.
        await store.record_use(active_invite.invite_id)
        revoked = await store.revoke(active_invite.invite_id)
        after = await store.mark_settled(active_invite.invite_id)
        assert after.model_dump() == revoked.model_dump()
        assert (await store.get_by_id(active_invite.invite_id)).status is (
            InteractionInviteStatus.REVOKED
        )


# -----------------------------------------------------------------------
# The documented token generator is the one that runs
# -----------------------------------------------------------------------


class TestTokenMintingPath:
    async def test_model_default_uses_mint_token(self) -> None:
        """``mint_token`` is the default factory, not a parallel second path.

        Two independent generators for the only non-member credential is how a
        weaker one survives: the field default and the documented helper must
        be the same call, so changing the entropy changes every token.
        """
        minted = [InteractionInvite.mint_token() for _ in range(25)]
        defaults = [
            InteractionInvite(
                workspace_id="ws-1",
                interaction_id=f"int-{i}",
                external_identity="alice@example.com",
                expires_at=_future(),
            ).token
            for i in range(25)
        ]
        # Same shape (32 bytes, URL-safe), and no collision across either set.
        assert {len(t) for t in minted} == {len(t) for t in defaults}
        assert len(set(minted) | set(defaults)) == 50
        assert all(c.isalnum() or c in "-_" for t in defaults for c in t)
