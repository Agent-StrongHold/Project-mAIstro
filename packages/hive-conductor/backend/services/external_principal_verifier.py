"""OIDC-backed external principal verifier for hive-conductor (#2724).

This adapter bridges hive-conductor's ``OAuthLoginService.authenticate_external_principal``
to the ``ExternalPrincipalVerifier`` protocol from maistro-core. It allows the
maistro-server external interaction gateway to verify Entra/Google identities
through hive-conductor's existing OAuth wiring.

The credential format is a JSON string carried in the ``X-External-Proof`` header:
    {"provider": "entra", "code": "...", "state": "...", "browser_state": "..."}

This matches the parameters ``authenticate_external_principal`` expects.
"""

from __future__ import annotations

import json
from typing import Any

from maistro.interactions import (
    ExternalPrincipalUnverified,
    ExternalPrincipalVerifier,
    VerifiedExternalPrincipal,
)
from services.oauth_login import get_oauth_login_service


class OAuthExternalPrincipalVerifier:
    """Verifies external principals via hive-conductor's OAuthLoginService.

    Implements :class:`maistro.interactions.ExternalPrincipalVerifier` by
    parsing a JSON credential and delegating to
    ``OAuthLoginService.authenticate_external_principal``.
    """

    def __init__(self) -> None:
        self._oauth = get_oauth_login_service()

    async def verify_external_principal(self, credential: str | None) -> VerifiedExternalPrincipal:
        if not credential:
            raise ExternalPrincipalUnverified("no credential provided")
        try:
            data = json.loads(credential)
            provider = data["provider"]
            code = data["code"]
            state = data["state"]
            browser_state = data.get("browser_state")
        except (json.JSONDecodeError, KeyError, TypeError) as exc:
            raise ExternalPrincipalUnverified("malformed credential") from exc

        if not isinstance(provider, str) or not provider.strip():
            raise ExternalPrincipalUnverified("credential missing provider")
        if not isinstance(code, str) or not code.strip():
            raise ExternalPrincipalUnverified("credential missing code")
        if not isinstance(state, str) or not state.strip():
            raise ExternalPrincipalUnverified("credential missing state")
        if browser_state is not None and not isinstance(browser_state, str):
            raise ExternalPrincipalUnverified("credential browser_state must be a string")

        try:
            return await self._oauth.authenticate_external_principal(
                provider=provider.strip(),
                code=code.strip(),
                state=state.strip(),
                browser_state=browser_state.strip() if browser_state else None,
            )
        except Exception as exc:
            # Any OAuth failure (invalid code, state mismatch, provider error, etc.)
            # becomes a uniform unverified refusal — the door never distinguishes
            # between "bad credential" and "no such invite".
            raise ExternalPrincipalUnverified("external principal verification failed") from exc


def create_oauth_external_principal_verifier() -> ExternalPrincipalVerifier:
    """Factory for the verifier instance.

    Separated so tests can replace the OAuth service without importing the
    module-level singleton.
    """
    return OAuthExternalPrincipalVerifier()


def make_external_proof_credential(
    *,
    provider: str,
    code: str,
    state: str,
    browser_state: str | None = None,
) -> str:
    """Construct the JSON credential for the ``X-External-Proof`` header.

    This is the encoding the verifier expects. Callers (e.g., the email
    invitation flow's callback handler) should use this to produce the
    credential the external party presents to the gateway.
    """
    data: dict[str, Any] = {
        "provider": provider,
        "code": code,
        "state": state,
    }
    if browser_state is not None:
        data["browser_state"] = browser_state
    return json.dumps(data, separators=(",", ":"))
