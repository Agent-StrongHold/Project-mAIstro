"""The shipped OIDC verifier at the external door's identity seam (#2724).

The vectors pack and the server suites exercise the door through a verifier
double; these nodes are the *real* verification half: a provider test
environment (the evidence class #2724's scope line names) — an in-process
OIDC issuer holding RSA keys, serving its JWKS over real loopback HTTP, and
minting ID tokens — driven through ``OidcExternalPrincipalVerifier`` with the
same PyJWT/PyJWKClient path production takes. Everything the ledger's gap (1)
record demanded is asserted here against real cryptography: a correctly minted
token for a configured issuer vouches a verified principal, and every
adversarial credential — unknown key, wrong audience, wrong issuer, expired,
``alg=none``, tampered, subject-less, oversized — is refused with the same
uniform signal, so the door's uniform 401 contract is grounded in what the
verifier actually does.
"""

from __future__ import annotations

import ast
import inspect
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import jwt as pyjwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from maistro.config import settings as settings_module
from maistro.config.settings import ExternalOidcProviderSettings
from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.interactions.oidc import (
    ENTRA_ISSUER_TEMPLATE,
    ENTRA_JWKS_TEMPLATE,
    GOOGLE_ISSUER,
    GOOGLE_JWKS_URL,
    OidcExternalPrincipalVerifier,
    OidcProvider,
    entra_provider,
    google_provider,
    resolve_oidc_provider_settings,
)
from maistro.interactions.principal import (
    ExternalPrincipalUnverified,
    canonical_binding,
)

_AUDIENCE = "door-client"
_SUBJECT = "external-recipient"


def _generate_key() -> Any:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class _OidcIssuer:
    """A minimal but real OIDC issuer: RSA keys, real-HTTP JWKS, token minting.

    Serves its JWKS from a loopback ThreadingHTTPServer so the verifier
    exercises PyJWKClient's actual fetch path (kid lookup, caching) rather
    than an intercepted transport. Keys can be held unpublished to mint
    credentials signed by a key the issuer never published.
    """

    def __init__(self) -> None:
        self._keys: dict[str, Any] = {}
        self._published: set[str] = set()
        self.add_key("issuer-key-1")
        issuer = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/jwks.json":
                    body = json.dumps(issuer.jwks()).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                else:
                    self.send_error(404)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.base_url = f"http://127.0.0.1:{self._server.server_address[1]}"
        self.issuer = f"{self.base_url}/realms/test"
        self.jwks_url = f"{self.base_url}/jwks.json"

    def add_key(self, kid: str, *, published: bool = True) -> None:
        self._keys[kid] = _generate_key()
        if published:
            self._published.add(kid)

    def jwks(self) -> dict[str, Any]:
        keys = []
        for kid in sorted(self._published):
            jwk = json.loads(RSAAlgorithm.to_jwk(self._keys[kid].public_key()))
            jwk.update({"kid": kid, "alg": "RS256", "use": "sig"})
            keys.append(jwk)
        return {"keys": keys}

    def mint(
        self,
        *,
        kid: str = "issuer-key-1",
        key: Any = None,
        issuer: str | None = None,
        audience: str | None = None,
        subject: str | None = _SUBJECT,
        expires_at: int | None = None,
        issued_at: int | None = None,
        headers: dict[str, Any] | None = None,
        algorithm: str = "RS256",
        claims: dict[str, Any] | None = None,
    ) -> str:
        now = int(time.time())
        payload: dict[str, Any] = {
            "iss": self.issuer if issuer is None else issuer,
            "aud": _AUDIENCE if audience is None else audience,
            "sub": _SUBJECT if subject is None else subject,
            "exp": now + 600 if expires_at is None else expires_at,
            "iat": now if issued_at is None else issued_at,
        }
        if claims:
            payload.update(claims)
        signing_key = self._keys[kid] if key is None else key
        token_headers: dict[str, Any] = {} if headers is None else dict(headers)
        token_headers.setdefault("kid", kid)
        return pyjwt.encode(payload, signing_key, algorithm=algorithm, headers=token_headers)

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def issuer() -> Any:
    env = _OidcIssuer()
    yield env
    env.close()


def _verifier(issuer: _OidcIssuer, **spec_overrides: Any) -> OidcExternalPrincipalVerifier:
    spec = {
        "provider": "test-issuer",
        "issuer": issuer.issuer,
        "audience": _AUDIENCE,
        "jwks_url": issuer.jwks_url,
    }
    spec.update(spec_overrides)
    return OidcExternalPrincipalVerifier([OidcProvider(**spec)])


async def _refusal(verifier: OidcExternalPrincipalVerifier, credential: Any) -> str:
    with pytest.raises(ExternalPrincipalUnverified) as excinfo:
        await verifier.verify_external_principal(credential)
    return str(excinfo.value)


class TestProviderTestEnvironmentVerification:
    """A correctly minted token vouches exactly the principal it names."""

    async def test_valid_id_token_verifies_to_its_subject_binding(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        token = issuer.mint(
            claims={"email": "recipient@example.test", "email_verified": True, "name": "Recip"}
        )
        principal = await verifier.verify_external_principal(token)
        assert principal.provider == "test-issuer"
        assert principal.subject == _SUBJECT
        assert principal.binding == canonical_binding("test-issuer", _SUBJECT)
        assert principal.email == "recipient@example.test"
        assert principal.email_verified is True
        assert principal.display_name == "Recip"
        assert principal.assurance_floor is InteractionAssuranceFloor.AUTHENTICATED

    @pytest.mark.parametrize("subject", [f" {_SUBJECT}", f"{_SUBJECT} ", f"\t{_SUBJECT}\n"])
    async def test_signed_subject_is_an_opaque_identity_key(
        self, issuer: Any, subject: str
    ) -> None:
        verifier = _verifier(issuer)
        principal = await verifier.verify_external_principal(issuer.mint(subject=subject))
        assert principal.subject == subject
        assert principal.binding == canonical_binding("test-issuer", subject)
        assert principal.binding != canonical_binding("test-issuer", _SUBJECT)

    @pytest.mark.parametrize("claim", ["false", "true", 0, 1, ["true"], {"verified": True}])
    async def test_non_boolean_email_verification_cannot_satisfy_policy(
        self, issuer: Any, claim: Any
    ) -> None:
        token = issuer.mint(claims={"email": "recipient@example.test", "email_verified": claim})
        principal = await _verifier(issuer).verify_external_principal(token)
        assert principal.email_verified is False
        message = await _refusal(_verifier(issuer, require_email_verified=True), token)
        assert message == "external principal credential is not verifiable"

    async def test_token_without_email_carries_none_not_a_guess(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        principal = await verifier.verify_external_principal(issuer.mint())
        assert principal.email is None
        assert principal.email_verified is False

    async def test_unverified_email_is_carried_as_unverified(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        principal = await verifier.verify_external_principal(
            issuer.mint(claims={"email": "recipient@example.test", "email_verified": False})
        )
        assert principal.email == "recipient@example.test"
        assert principal.email_verified is False

    async def test_amr_mfa_vouches_step_up(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        principal = await verifier.verify_external_principal(
            issuer.mint(claims={"amr": ["pwd", "mfa"]})
        )
        assert principal.assurance_floor is InteractionAssuranceFloor.STEP_UP

    async def test_amr_without_a_step_up_method_stays_authenticated(self, issuer: Any) -> None:
        verifier = _verifier(issuer, step_up_amr=frozenset({"hwk"}))
        principal = await verifier.verify_external_principal(
            issuer.mint(claims={"amr": ["pwd", "mfa"]})
        )
        assert principal.assurance_floor is InteractionAssuranceFloor.AUTHENTICATED

    async def test_require_email_verified_accepts_a_verified_email(self, issuer: Any) -> None:
        verifier = _verifier(issuer, require_email_verified=True)
        principal = await verifier.verify_external_principal(
            issuer.mint(claims={"email": "recipient@example.test", "email_verified": True})
        )
        assert principal.subject == _SUBJECT

    async def test_two_configured_issuers_route_by_their_own_contract(self, issuer: Any) -> None:
        """A token from issuer B vouches issuer B's binding, never issuer A's."""
        other = _OidcIssuer()
        try:
            verifier = OidcExternalPrincipalVerifier(
                [
                    OidcProvider(
                        provider="primary",
                        issuer=issuer.issuer,
                        audience=_AUDIENCE,
                        jwks_url=issuer.jwks_url,
                    ),
                    OidcProvider(
                        provider="secondary",
                        issuer=other.issuer,
                        audience=_AUDIENCE,
                        jwks_url=other.jwks_url,
                    ),
                ]
            )
            principal = await verifier.verify_external_principal(other.mint(subject="from-b"))
            assert principal.provider == "secondary"
            assert principal.binding == canonical_binding("secondary", "from-b")
        finally:
            other.close()


class TestAdversarialCredentialRefusal:
    """Every malformed or hostile credential gets the same uniform refusal."""

    async def test_refusals_are_uniform(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        attacker_key = _generate_key()
        tampered = issuer.mint()
        head, payload_b64, _ = tampered.split(".")
        tampered = f"{head}.{payload_b64[:-1]}{'A' if payload_b64[-1] != 'A' else 'B'}.{tampered.split('.')[2]}"
        expired = issuer.mint(expires_at=int(time.time()) - 60)
        unsigned = pyjwt.encode(
            {
                "iss": issuer.issuer,
                "aud": _AUDIENCE,
                "sub": _SUBJECT,
                "exp": int(time.time()) + 600,
            },
            None,
            algorithm="none",
            headers={"kid": "issuer-key-1"},
        )
        credentials = [
            None,
            "",
            "   ",
            "not-a-jwt",
            issuer.mint(key=attacker_key),
            issuer.mint(audience="other-client"),
            issuer.mint(issuer="https://malicious.example/realm"),
            expired,
            unsigned,
            tampered,
            issuer.mint(headers={"kid": "rogue-key"}),
        ]
        messages = []
        for credential in credentials:
            messages.append(await _refusal(verifier, credential))
        assert messages[0] == "external principal credential is not verifiable"
        assert set(messages) == {messages[0]}, "refusals must not become an oracle"

    async def test_missing_subject_claim_is_refused(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        now = int(time.time())
        payload = {
            "iss": issuer.issuer,
            "aud": _AUDIENCE,
            "exp": now + 600,
            "iat": now,
        }
        token = pyjwt.encode(
            payload,
            issuer._keys["issuer-key-1"],
            algorithm="RS256",
            headers={"kid": "issuer-key-1"},
        )
        with pytest.raises(ExternalPrincipalUnverified):
            await verifier.verify_external_principal(token)

    async def test_oversized_subject_is_refused_not_an_error(self, issuer: Any) -> None:
        verifier = _verifier(issuer)
        token = issuer.mint(subject="s" * 600)
        with pytest.raises(ExternalPrincipalUnverified):
            await verifier.verify_external_principal(token)

    async def test_require_email_verified_refuses_unverified_email(self, issuer: Any) -> None:
        verifier = _verifier(issuer, require_email_verified=True)
        token = issuer.mint(claims={"email": "recipient@example.test", "email_verified": False})
        with pytest.raises(ExternalPrincipalUnverified):
            await verifier.verify_external_principal(token)

    async def test_require_email_verified_refuses_missing_email(self, issuer: Any) -> None:
        verifier = _verifier(issuer, require_email_verified=True)
        with pytest.raises(ExternalPrincipalUnverified):
            await verifier.verify_external_principal(issuer.mint())


class TestProviderConfigurationContract:
    """The configuration itself fails closed before any token is verified."""

    def test_google_preset_pins_the_documented_endpoints(self) -> None:
        spec = google_provider("client-123")
        assert spec.issuer == GOOGLE_ISSUER
        assert spec.jwks_url == GOOGLE_JWKS_URL
        assert spec.audience == "client-123"
        assert spec.provider == "google"

    def test_entra_preset_pins_the_tenant_scoped_endpoints(self) -> None:
        spec = entra_provider("contoso.onmicrosoft.com", "client-123")
        assert spec.issuer == ENTRA_ISSUER_TEMPLATE.format(tenant="contoso.onmicrosoft.com")
        assert spec.jwks_url == ENTRA_JWKS_TEMPLATE.format(tenant="contoso.onmicrosoft.com")
        assert spec.audience == "client-123"

    def test_entra_tenant_cannot_change_the_url_structure(self) -> None:
        with pytest.raises(ValueError):
            entra_provider("../common/v2.0", "client-123")
        with pytest.raises(ValueError):
            entra_provider("tenant?q=1", "client-123")

    def test_preset_requires_a_client_id(self) -> None:
        with pytest.raises(ValueError):
            google_provider("")
        with pytest.raises(ValueError):
            entra_provider("tenant", "")

    def test_empty_provider_list_is_refused_at_construction(self) -> None:
        with pytest.raises(ValueError):
            OidcExternalPrincipalVerifier([])

    def test_non_loopback_plain_http_issuer_is_refused(self) -> None:
        with pytest.raises(ValueError):
            OidcProvider(
                provider="p",
                issuer="http://provider.example/realm",
                audience="a",
                jwks_url="http://provider.example/jwks",
            )

    def test_loopback_http_is_the_one_plain_http_exception(self, issuer: Any) -> None:
        spec = OidcProvider(
            provider="p", issuer=issuer.issuer, audience="a", jwks_url=issuer.jwks_url
        )
        assert spec.issuer == issuer.issuer

    def test_https_issuer_is_accepted(self) -> None:
        spec = OidcProvider(
            provider="p",
            issuer="https://issuer.example/realm",
            audience="a",
            jwks_url="https://issuer.example/jwks.json",
        )
        assert spec.provider == "p"

    def test_unpadded_provider_name_is_refused(self) -> None:
        with pytest.raises(ValueError):
            OidcProvider(
                provider=" padded ",
                issuer="https://issuer.example",
                audience="a",
                jwks_url="https://issuer.example/jwks.json",
            )

    def test_resolve_settings_google_preset_and_missing_client_id(self) -> None:
        spec = resolve_oidc_provider_settings(
            ExternalOidcProviderSettings(
                provider="google",
                preset="google",
                client_id="apps-client",
                require_email_verified=True,
                step_up_amr=["mfa", "hwk"],
            )
        )
        assert spec.issuer == GOOGLE_ISSUER
        assert spec.jwks_url == GOOGLE_JWKS_URL
        assert spec.audience == "apps-client"
        assert spec.require_email_verified is True
        assert spec.step_up_amr == frozenset({"mfa", "hwk"})

        with pytest.raises(ValueError, match="client_id"):
            resolve_oidc_provider_settings(
                ExternalOidcProviderSettings(provider="google", preset="google")
            )

    def test_resolve_settings_entra_preset_and_missing_components(self) -> None:
        spec = resolve_oidc_provider_settings(
            ExternalOidcProviderSettings(
                provider="entra",
                preset="entra",
                tenant_id="contoso.onmicrosoft.com",
                client_id="entra-client",
            )
        )
        assert spec.issuer == ENTRA_ISSUER_TEMPLATE.format(tenant="contoso.onmicrosoft.com")
        assert spec.jwks_url == ENTRA_JWKS_TEMPLATE.format(tenant="contoso.onmicrosoft.com")
        assert spec.audience == "entra-client"

        with pytest.raises(ValueError, match="tenant_id and client_id"):
            resolve_oidc_provider_settings(
                ExternalOidcProviderSettings(
                    provider="entra", preset="entra", tenant_id="contoso.onmicrosoft.com"
                )
            )
        with pytest.raises(ValueError, match="tenant_id and client_id"):
            resolve_oidc_provider_settings(
                ExternalOidcProviderSettings(
                    provider="entra", preset="entra", client_id="entra-client"
                )
            )

    def test_resolve_settings_explicit_contract_and_missing_fields(self) -> None:
        spec = resolve_oidc_provider_settings(
            ExternalOidcProviderSettings(
                provider="custom",
                issuer="https://issuer.example/realm",
                audience="aud-1",
                jwks_url="https://issuer.example/jwks.json",
                require_email_verified=True,
            )
        )
        assert spec.provider == "custom"
        assert spec.issuer == "https://issuer.example/realm"
        assert spec.audience == "aud-1"
        assert spec.jwks_url == "https://issuer.example/jwks.json"
        assert spec.require_email_verified is True

        with pytest.raises(ValueError, match="preset or an explicit"):
            resolve_oidc_provider_settings(
                ExternalOidcProviderSettings(
                    provider="custom",
                    issuer="https://issuer.example/realm",
                    audience="aud-1",
                )
            )

    def test_config_settings_keeps_interactions_off_promotion_surface(self) -> None:
        tree = ast.parse(inspect.getsource(settings_module))
        interaction_imports: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                interaction_imports.extend(
                    alias.name
                    for alias in node.names
                    if alias.name == "maistro.interactions"
                    or alias.name.startswith("maistro.interactions.")
                )
            elif (
                isinstance(node, ast.ImportFrom)
                and node.module
                and (
                    node.module == "maistro.interactions"
                    or node.module.startswith("maistro.interactions.")
                )
            ):
                interaction_imports.append(node.module)
        assert interaction_imports == []
