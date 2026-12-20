"""Tests for maistro.security.auth_static — StaticKeyAuthProvider."""

from __future__ import annotations

import hmac
from unittest import mock

import pytest

from maistro.protocols.auth import AuthError, CredentialNotApplicable
from maistro.security._types import SYSTEM_AUTH, IdentityKind
from maistro.security.auth_static import StaticKeyAuthProvider


class TestAuthenticate:
    @pytest.mark.asyncio
    async def test_valid_key_returns_system_auth(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        result = await provider.authenticate("Bearer secret")
        assert result is SYSTEM_AUTH

    @pytest.mark.asyncio
    async def test_missing_authorization_raises(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        with pytest.raises(CredentialNotApplicable, match="Missing Authorization header"):
            await provider.authenticate(None)

    @pytest.mark.asyncio
    async def test_empty_authorization_raises(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        with pytest.raises(CredentialNotApplicable, match="Missing Authorization header"):
            await provider.authenticate("")

    @pytest.mark.asyncio
    async def test_non_bearer_format_raises(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        with pytest.raises(CredentialNotApplicable, match="Not a Bearer token"):
            await provider.authenticate("Basic secret")

    @pytest.mark.asyncio
    @pytest.mark.parametrize("authorization", ["Bearer", "Bearer\t"])
    async def test_bare_bearer_is_a_rejected_credential(self, authorization: str) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        with pytest.raises(AuthError, match="Invalid API key"):
            await provider.authenticate(authorization)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("authorization", ["Bearer", "Bearer "])
    async def test_empty_configured_key_does_not_accept_empty_bearer(
        self, authorization: str
    ) -> None:
        provider = StaticKeyAuthProvider(api_key="")
        with pytest.raises(AuthError, match="Invalid API key"):
            await provider.authenticate(authorization)

    @pytest.mark.asyncio
    async def test_wrong_key_raises(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        with pytest.raises(AuthError, match="Invalid API key"):
            await provider.authenticate("Bearer wrong")

    @pytest.mark.asyncio
    async def test_token_is_stripped_of_whitespace(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        result = await provider.authenticate("Bearer secret  ")
        assert result is SYSTEM_AUTH

    @pytest.mark.asyncio
    async def test_read_only_returns_limited_system_identity(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret", read_only=True)
        result = await provider.authenticate("Bearer secret")
        assert result.user_id == "system"
        assert result.username == "system"
        assert result.roles == frozenset({"user"})
        assert result.kind == IdentityKind.SYSTEM
        assert result.auth_method == "api_key"
        assert result is not SYSTEM_AUTH

    @pytest.mark.asyncio
    async def test_headers_argument_is_ignored(self) -> None:
        provider = StaticKeyAuthProvider(api_key="secret")
        result = await provider.authenticate("Bearer secret", headers={"x-foo": "bar"})
        assert result is SYSTEM_AUTH

    @pytest.mark.asyncio
    async def test_empty_token_or_empty_key_short_circuits_before_compare_digest(self) -> None:
        with mock.patch.object(hmac, "compare_digest", wraps=hmac.compare_digest) as spy:
            with pytest.raises(AuthError, match="Invalid API key"):
                await StaticKeyAuthProvider(api_key="secret").authenticate("Bearer ")
            with pytest.raises(AuthError, match="Invalid API key"):
                await StaticKeyAuthProvider(api_key="").authenticate("Bearer non-empty")
        assert spy.call_count == 0
