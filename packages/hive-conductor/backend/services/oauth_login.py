"""Secure product wiring for OIDC login through Hive's existing session model."""

from __future__ import annotations

import base64
import hmac
import json
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

import httpx
import stores
from config import (
    OAuthProviderSettings,
    Settings,
    get_settings,
    is_valid_oauth_provider_name,
)
from models.schemas import HiveAccount
from routes.audit import log_audit

from maistro.auth.entra import build_entra_provider_config
from maistro.auth.google import build_google_provider_config
from maistro.auth.oauth import (
    IdentityLinker,
    InMemoryStateStore,
    OAuth2Client,
    OAuthError,
    OAuthExchange,
    OAuthExchangeError,
    OAuthIdentity,
    OAuthProviderConfig,
    OAuthStateError,
    OAuthTokenValidationError,
    StateStore,
    complete_login,
)
from maistro.http import get_shared_client
from services import registration_policy, username_registry
from services.default_workspace import resolve_default_workspace
from services.entra_jit import EntraJitProvisioner, _candidate_username, build_entra_jit_provisioner
from services.entra_oauth import ProductIdTokenVerifier
from services.model_store import JsonStore
from services.secrets import resolve_secret

OAUTH_CALLBACK_BASE_PATH = "/v1/auth/oauth"
OAUTH_STATE_COOKIE_PREFIX = "__Host-hive_oauth_state_"
OAUTH_STATE_TTL_SECONDS = 300
OAUTH_STATE_MAX_LENGTH = 256
OAUTH_MAX_PENDING_STATES = 1024

# Explicit progressive account conversion (M7/B1 #2714).
#
# A conversion ticket is the server-side half of a callback whose identity
# verified but maps to no local account. The verified identity stays in this
# process; the browser receives only an opaque handle (in the callback body and
# in an HttpOnly cookie) and presents it back to consent to an isolated
# account. Nothing about the identity is ever accepted from the client, so a
# client can neither assert a subject it did not prove nor pre-link one.
OAUTH_CONVERSION_COOKIE_PREFIX = "__Host-hive_oauth_convert_"
#: The person is answering a consent prompt right after the callback; the same
#: short window as the login state is enough and keeps the exposure bounded.
OAUTH_CONVERSION_TTL_SECONDS = OAUTH_STATE_TTL_SECONDS
OAUTH_CONVERSION_TICKET_MAX_LENGTH = 128
OAUTH_CONVERSION_MAX_PENDING = OAUTH_MAX_PENDING_STATES
#: Same fail-closed contract as ``ENTRA_JIT_UNUSABLE_PASSWORD_HASH``: it carries
#: no Argon2id or bcrypt prefix, so ``verify_password`` refuses it. A converted
#: account signs in through its linked provider identity only; an operator can
#: still set a password hash through the ordinary account surface.
EXTERNAL_CONVERSION_PASSWORD_HASH = "!external-conversion"

OAuthFailureStage = Literal[
    "browser_state",
    "configuration",
    "exchange",
    "identity",
    "provider",
    "state",
    "token_validation",
]
OAuthFailureReason = Literal[
    "inactive_user",
    "invalid",
    "link_conflict",
    "missing",
    "provider_rejected",
    "secret_unavailable",
    "unknown_provider",
    "unknown_user",
    "unlinked_identity",
    "registration_refused",
    "username_allocation_failed",
    "workspace_creation_failed",
]

_IDENTITY_LINK_LOCK = threading.RLock()


@dataclass(frozen=True)
class PendingConversion:
    """A verified identity held for one consent decision."""

    provider: str
    identity: OAuthIdentity
    expires_at: float


class PendingConversionStore:
    """Server-side, single-use, TTL-bound conversion tickets.

    ``issue`` returns an opaque 256-bit handle and keeps the identity here;
    ``consume`` removes the entry, so a ticket converts at most once and an
    expired one is gone either way. Like the login state store it is bounded,
    so pending conversions cannot grow without limit, and it is process-local
    for the same reason: a restart asks the person to sign in again rather
    than persisting verified identities on disk.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        *,
        max_entries: int = OAUTH_CONVERSION_MAX_PENDING,
    ) -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._entries: dict[str, PendingConversion] = {}
        self._clock = clock
        self._max_entries = max_entries
        self._lock = threading.Lock()

    def issue(self, provider: str, identity: OAuthIdentity) -> str:
        now = self._clock()
        with self._lock:
            self._entries = {
                key: value for key, value in self._entries.items() if now < value.expires_at
            }
            if len(self._entries) >= self._max_entries:
                oldest = min(self._entries, key=lambda key: self._entries[key].expires_at)
                del self._entries[oldest]
            ticket = secrets.token_urlsafe(32)
            self._entries[ticket] = PendingConversion(
                provider=provider,
                identity=identity,
                expires_at=now + OAUTH_CONVERSION_TTL_SECONDS,
            )
            return ticket

    def consume(self, ticket: str, provider: str) -> OAuthIdentity | None:
        """The verified identity for ``ticket``, once, for the same provider only."""
        if not ticket or len(ticket) > OAUTH_CONVERSION_TICKET_MAX_LENGTH:
            return None
        with self._lock:
            entry = self._entries.pop(ticket, None)
        if entry is None or entry.provider != provider or self._clock() >= entry.expires_at:
            return None
        return entry.identity

    def pending_count(self) -> int:
        now = self._clock()
        with self._lock:
            return sum(1 for value in self._entries.values() if now < value.expires_at)


class IdentityLinkConflictError(Exception):
    """A link is corrupt or an existing identity would be overwritten."""


class OAuthClientSecretUnavailableError(Exception):
    """A configured confidential client has no resolvable vault secret."""


class OAuthLoginDenied(Exception):
    """Sanitized product failure safe to classify in an audit record."""

    def __init__(
        self,
        *,
        stage: OAuthFailureStage,
        reason: OAuthFailureReason,
        subject: str | None = None,
        local_user_id: str | None = None,
        conversion_ticket: str | None = None,
    ) -> None:
        super().__init__("OAuth authentication failed")
        self.stage = stage
        self.reason = reason
        self.subject = subject
        self.local_user_id = local_user_id
        # M7/B1 #2714: an opaque handle, never identity material. Set only for
        # an ``unlinked_identity`` refusal whose verified identity is held
        # server-side pending an explicit conversion decision.
        self.conversion_ticket = conversion_ticket


def oauth_callback_path(provider: str) -> str:
    return f"{OAUTH_CALLBACK_BASE_PATH}/{provider}/callback"


def oauth_state_cookie_name(provider: str) -> str:
    return f"{OAUTH_STATE_COOKIE_PREFIX}{provider}"


def oauth_conversion_cookie_name(provider: str) -> str:
    return f"{OAUTH_CONVERSION_COOKIE_PREFIX}{provider}"


def _validate_link_component(value: str, *, name: str, max_length: int) -> str:
    if not value or len(value) > max_length or any(ord(char) < 32 for char in value):
        raise IdentityLinkConflictError(f"invalid {name}")
    return value


def _validate_provider_name(value: str) -> str:
    if not is_valid_oauth_provider_name(value):
        raise IdentityLinkConflictError("invalid provider")
    return value


def _is_google_provider(provider: OAuthProviderSettings) -> bool:
    """Whether a provider is opted into the Google OIDC specialization.

    The specialization is selected only by the explicit settings flags
    (``google_provider`` / ``google_allowed_hosted_domain``), never by the
    provider's name: an existing generic OIDC provider that happens to be
    named ``google`` keeps its explicit endpoints, its generic verification
    and its already-linked subjects. Both the endpoint builder and the claim
    verifier dispatch must agree on this predicate, because Google's issuer is
    one constant for every Workspace and the hosted-domain check the verifier
    performs is the deployment's only permitted-tenant control.
    """
    return provider.google_provider or provider.google_allowed_hosted_domain is not None


def _identity_link_key(provider: str, subject: str) -> str:
    encoded = json.dumps(
        [provider, subject],
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(encoded).rstrip(b"=").decode("ascii")


class HiveIdentityLinkStore:
    """Conflict-safe identity links backed by Hive's selected JsonStore."""

    def __init__(self, store: JsonStore | None = None) -> None:
        self._store = store if store is not None else stores.oauth_identity_links

    @staticmethod
    def _local_user_id(record: object, provider: str, sub: str) -> str:
        local_user_id = record.get("local_user_id") if isinstance(record, dict) else None
        if (
            not isinstance(record, dict)
            or set(record) != {"provider", "subject", "local_user_id"}
            or record.get("provider") != provider
            or record.get("subject") != sub
            or not isinstance(local_user_id, str)
        ):
            raise IdentityLinkConflictError("identity link record is invalid")
        return local_user_id

    async def resolve(self, provider: str, sub: str) -> str | None:
        provider = _validate_provider_name(provider)
        sub = _validate_link_component(sub, name="subject", max_length=512)
        key = _identity_link_key(provider, sub)
        with _IDENTITY_LINK_LOCK:
            record = self._store.get(key)
            if record is None:
                return None
            return self._local_user_id(record, provider, sub)

    async def link(self, provider: str, sub: str, user_id: str) -> None:
        """Create an idempotent link; never overwrite a different local user."""
        provider = _validate_provider_name(provider)
        sub = _validate_link_component(sub, name="subject", max_length=512)
        user_id = _validate_link_component(user_id, name="local user id", max_length=128)
        key = _identity_link_key(provider, sub)

        # SECURITY-REVIEW: The provider subject is untrusted identity data.
        # The injective key and locked compare-before-write reject collisions.
        with _IDENTITY_LINK_LOCK:
            existing = self._store.get(key)
            if existing is not None:
                resolved = self._local_user_id(existing, provider, sub)
                if resolved != user_id:
                    raise IdentityLinkConflictError("identity is already linked")
                return
            user = stores.users.get(user_id)
            if user is None or not user.is_active:
                raise IdentityLinkConflictError("identity target must be an active local user")
            record = {
                "provider": provider,
                "subject": sub,
                "local_user_id": user_id,
            }
            if self._store.put_if_absent(key, record):
                log_audit(
                    "auth.oauth.link",
                    user_id,
                    target=provider,
                    detail={
                        "provider": provider,
                        "stage": "identity",
                        "reason": "linked",
                        "subject": sub,
                        "local_user_id": user_id,
                    },
                )
                return
            durable_winner = self._store.get(key)
            resolved = self._local_user_id(durable_winner, provider, sub)
            if resolved != user_id:
                raise IdentityLinkConflictError("identity is already linked")

    def identities_for_user(self, user_id: str) -> tuple[tuple[str, str], ...]:
        """Every verified ``(provider, subject)`` link naming ``user_id``.

        The reverse of `resolve`, and read-only. Interaction invitations
        (#2713) need the stable identity keys a session was verified with, so
        a link check cannot be satisfied by a mutable contact address: an
        invitation's recipient is bound to one of these, never to an email.

        Corrupt records are skipped rather than raised on — the caller then
        has no verified identity and fails closed, which is the correct
        outcome for a link nobody can read. Results are sorted and deduped so
        callers make the same decision whichever store iteration order they
        get.
        """
        if not user_id:
            return ()
        with _IDENTITY_LINK_LOCK:
            records = tuple(self._store.items())
        found: set[tuple[str, str]] = set()
        for _key, record in records:
            if not isinstance(record, dict):
                continue
            if set(record) != {"provider", "subject", "local_user_id"}:
                continue
            if record.get("local_user_id") != user_id:
                continue
            provider = record.get("provider")
            subject = record.get("subject")
            if not isinstance(provider, str) or not isinstance(subject, str):
                continue
            try:
                provider = _validate_provider_name(provider)
                subject = _validate_link_component(subject, name="subject", max_length=512)
            except IdentityLinkConflictError:
                continue
            found.add((provider, subject))
        return tuple(sorted(found))

    async def unlink(self, provider: str, sub: str, user_id: str) -> bool:
        """Remove a link only while it still points at ``user_id``.

        Exists for a transaction that created the link in this same call and
        now has to unwind (the M7/B1 #2714 conversion rollback). The
        compare-before-delete runs under the same lock as ``link``, so it can
        never remove a link another account won, and a corrupt record is left
        for the operator rather than deleted.
        """
        key = _identity_link_key(provider, sub)
        with _IDENTITY_LINK_LOCK:
            record = self._store.get(key)
            if record is None:
                return False
            try:
                resolved = self._local_user_id(record, provider, sub)
            except IdentityLinkConflictError:
                return False
            if resolved != user_id:
                return False
            self._store.pop(key, None)
        log_audit(
            "auth.oauth.link",
            user_id,
            target=provider,
            detail={
                "provider": provider,
                "stage": "identity",
                "reason": "unlinked",
                "subject": sub,
                "local_user_id": user_id,
            },
        )
        return True


def verified_identity_links(user_id: str) -> tuple[tuple[str, str], ...]:
    """Verified OIDC identity keys for ``user_id``, from the live link store.

    Module-level convenience for callers that hold a session principal rather
    than an `OAuthLoginService` instance (which requires configured providers).
    It is still the same store and the same validation: no second identity
    authority is introduced.
    """
    return HiveIdentityLinkStore().identities_for_user(user_id)


@dataclass(frozen=True)
class OAuthLoginResult:
    user: HiveAccount
    provider: str
    subject: str
    #: Set by explicit conversion (M7/B1 #2714): the isolated personal default
    #: Workspace the converted account was given.
    workspace_id: str | None = None


@dataclass(frozen=True)
class VerifiedExternalPrincipal:
    """Verified OIDC identity with no local account, membership, or session.

    This is the only product-safe representation for a non-member external
    principal: it proves identity (issuer/audience/signature/nonce/state/PKCE/
    expiry were verified by the OAuth client) but grants no Hive session, no
    account, no Workspace membership, and no entitlement. Callers may use it
    only for interaction-scoped authorization decisions bound to the stable
    ``subject`` (Entra tid:oid / Google iss|sub) — never to email.
    """

    provider: str
    subject: str
    email: str | None = None
    email_verified: bool = False
    display_name: str | None = None


class OAuthLoginService:
    """Bind core OAuth authentication to durable links and active Hive users."""

    def __init__(
        self,
        settings: Settings,
        *,
        http: httpx.AsyncClient | None = None,
        state_store: StateStore | None = None,
        link_store: HiveIdentityLinkStore | None = None,
        clock: Callable[[], float] = time.monotonic,
        jit_provisioner: EntraJitProvisioner | None = None,
        conversions: PendingConversionStore | None = None,
    ) -> None:
        if not settings.oauth_providers or settings.oauth_public_origin is None:
            raise OAuthLoginDenied(stage="configuration", reason="missing")
        self._settings = settings
        self._provider_settings = dict(settings.oauth_providers)
        self._http = http or get_shared_client(
            timeout=10.0,
            follow_redirects=False,
        )
        self._owns_http = False
        self._states = (
            state_store
            if state_store is not None
            else InMemoryStateStore(
                clock=clock,
                max_entries=OAUTH_MAX_PENDING_STATES,
            )
        )
        self._links = link_store or HiveIdentityLinkStore()
        self._linker = IdentityLinker(store=self._links, open_registration=False)
        # M7/B1 #2714: verified-but-unlinked identities pending a consent
        # decision never leave the process, and only as opaque handles out.
        self._conversions = conversions or PendingConversionStore(clock)
        # #492: group-gated JIT admission for unlinked Entra identities.
        # None — the shipped default — keeps the pre-JIT behavior exactly:
        # an unknown identity is refused, never provisioned. The explicit
        # link flow never consults this; linking is a deliberate act by an
        # already-authenticated account, not an admission decision.
        self._jit = (
            jit_provisioner
            if jit_provisioner is not None
            else build_entra_jit_provisioner(settings, http=self._http, links=self._links)
        )

        providers = {
            name: self._core_provider(name, provider)
            for name, provider in self._provider_settings.items()
        }
        # SECURITY-REVIEW: OAuth2Client performs external provider I/O through
        # maistro.http's guarded transport; provider URLs are also registered
        # with core's outbound allowlist and JWKS verification is mandatory.
        google_allowed_hosted_domains = {
            name: provider.google_allowed_hosted_domain
            for name, provider in self._provider_settings.items()
            if _is_google_provider(provider)
        }
        # The Entra tenant mapping is the dispatch authority for a tenant
        # provider configured under any name, mirroring the Google mapping:
        # `_core_provider` derives tenant endpoints from `entra_tenant_id`
        # regardless of name, so verification must admit the same providers.
        entra_tenant_ids = {
            name: provider.entra_tenant_id
            for name, provider in self._provider_settings.items()
            if provider.entra_tenant_id is not None
        }
        # ProductIdTokenVerifier preserves the generic JWKS path for ordinary
        # OIDC providers and adds Entra/Google verified-identity normalization.
        # Its Google mapping keys are exactly the providers built by
        # `_core_provider` as Google, so verification cannot skip a provider
        # whose canonical endpoints were derived.
        self._client = OAuth2Client(
            providers=providers,
            state_store=self._states,
            http=self._http,
            secret_resolver=self._resolve_client_secret,
            id_token_verifier=ProductIdTokenVerifier(
                google_allowed_hosted_domains=google_allowed_hosted_domains,
                entra_tenant_ids=entra_tenant_ids,
            ),
            state_ttl_seconds=OAUTH_STATE_TTL_SECONDS,
            clock=clock,
        )

    @staticmethod
    def _core_provider(name: str, provider: OAuthProviderSettings) -> OAuthProviderConfig:
        if provider.entra_tenant_id is not None:
            # Tenant-specific Microsoft v2 endpoints, derived from the one
            # admitted directory UUID. `common`/`organizations` never reach
            # here: settings validation rejects them as non-UUID tenants.
            return build_entra_provider_config(
                tenant_id=provider.entra_tenant_id,
                client_id=provider.client_id,
                scopes=provider.scopes,
                name=name,
            )
        if _is_google_provider(provider):
            # Canonical Google endpoints. The hosted-domain admission constraint is
            # enforced by ProductIdTokenVerifier against the verified id_token.
            return build_google_provider_config(
                client_id=provider.client_id,
                scopes=provider.scopes,
                name=name,
                allowed_hosted_domain=provider.google_allowed_hosted_domain,
            )
        if (
            provider.authorization_url is None
            or provider.token_url is None
            or provider.jwks_url is None
            or provider.issuer is None
        ):
            raise OAuthLoginDenied(stage="configuration", reason="missing")
        return OAuthProviderConfig(
            name=name,
            authorization_url=provider.authorization_url,
            token_url=provider.token_url,
            client_id=provider.client_id,
            jwks_url=provider.jwks_url,
            userinfo_url=provider.userinfo_url,
            issuer=provider.issuer,
            scopes=provider.scopes,
            require_id_token=True,
        )

    def _provider(self, provider: str) -> OAuthProviderSettings:
        configured = self._provider_settings.get(provider)
        if configured is None:
            raise OAuthLoginDenied(stage="provider", reason="unknown_provider")
        return configured

    def _resolve_client_secret(self, provider: str) -> str | None:
        configured = self._provider(provider)
        vault_key = configured.client_secret_vault_key
        if vault_key is None:
            return None
        # SECURITY-REVIEW: Client secrets are resolved from the canonical vault
        # service for each exchange and are never retained on configuration.
        secret = resolve_secret(vault_key)
        if secret is None:
            raise OAuthClientSecretUnavailableError
        return secret

    def callback_uri(self, provider: str) -> str:
        self._provider(provider)
        origin = self._settings.oauth_public_origin
        if origin is None:
            raise OAuthLoginDenied(stage="configuration", reason="missing")
        return f"{origin}{oauth_callback_path(provider)}"

    @property
    def success_path(self) -> str:
        return self._settings.oauth_success_path

    async def start(self, provider: str) -> tuple[str, str]:
        redirect_uri = self.callback_uri(provider)
        try:
            return await self._client.authorize_url(provider, redirect_uri)
        except OAuthError as exc:
            raise OAuthLoginDenied(stage="provider", reason="unknown_provider") from exc

    async def authenticate(
        self,
        *,
        provider: str,
        code: str,
        state: str,
        browser_state: str | None,
    ) -> OAuthLoginResult:
        self._provider(provider)
        self._validate_browser_state(state, browser_state)

        user_id, exchange = await self._complete_login(provider, code, state)
        if user_id is None and self._jit is not None and self._jit.applies_to(provider):
            # The identity verified but no local account exists. Before the
            # uniform unlinked-identity refusal, give the deployment's JIT
            # policy (#492) its one product transaction: admission creates
            # the account; refusal returns None and falls through to the
            # same denial as before, with the decision already audited.
            provisioned = await self._jit.provision(exchange.identity, exchange)
            if provisioned is not None:
                user_id = provisioned.id
        if user_id is None:
            # M7/B1 #2714: the identity verified but maps to no account. Hold
            # it server-side and refuse with only an opaque handle, so the
            # person can consent to an isolated account without the browser
            # ever carrying — or being able to assert — the identity itself.
            raise OAuthLoginDenied(
                stage="identity",
                reason="unlinked_identity",
                subject=exchange.identity.sub,
                conversion_ticket=self._offer_conversion(provider, exchange.identity),
            )
        return self._resolve_active_user(provider, user_id, exchange)

    async def authenticate_external_principal(
        self,
        *,
        provider: str,
        code: str,
        state: str,
        browser_state: str | None,
    ) -> VerifiedExternalPrincipal:
        """Verify an external OIDC identity without creating any local authority.

        This performs the same cryptographic/state checks as ``authenticate`` but
        intentionally does NOT:
        - create a Hive account/user
        - create or mutate Workspace membership
        - grant admin or any entitlement
        - issue a Hive session
        - link the identity to a local account

        The returned principal is proof of identity only. It may be used by an
        interaction-scoped gateway to bind access to ``(provider, subject)`` for a
        single invited interaction. Email is carried as contact metadata and must
        never be used as the binding key.
        """
        self._provider(provider)
        self._validate_browser_state(state, browser_state)
        try:
            exchange = await self._client.exchange_code(
                provider,
                code,
                state,
                self.callback_uri(provider),
            )
        except OAuthClientSecretUnavailableError as exc:
            raise OAuthLoginDenied(stage="configuration", reason="secret_unavailable") from exc
        except OAuthStateError as exc:
            raise OAuthLoginDenied(stage="state", reason="invalid") from exc
        except OAuthTokenValidationError as exc:
            raise OAuthLoginDenied(stage="token_validation", reason="invalid") from exc
        except OAuthExchangeError as exc:
            raise OAuthLoginDenied(stage="exchange", reason="provider_rejected") from exc
        except OAuthError as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc
        except Exception as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc
        identity = exchange.identity
        return VerifiedExternalPrincipal(
            provider=identity.provider,
            subject=identity.sub,
            email=identity.email,
            email_verified=bool(identity.email_verified),
            display_name=identity.display_name,
        )

    async def link_authenticated_user(
        self,
        *,
        provider: str,
        code: str,
        state: str,
        browser_state: str | None,
        user_id: str,
    ) -> OAuthLoginResult:
        """Explicitly link a verified provider identity to the current Hive user."""
        self._provider(provider)
        self._validate_browser_state(state, browser_state)
        try:
            exchange = await self._client.exchange_code(
                provider,
                code,
                state,
                self.callback_uri(provider),
            )
            await self._links.link(provider, exchange.identity.sub, user_id)
        except OAuthClientSecretUnavailableError as exc:
            raise OAuthLoginDenied(
                stage="configuration",
                reason="secret_unavailable",
            ) from exc
        except OAuthStateError as exc:
            raise OAuthLoginDenied(stage="state", reason="invalid") from exc
        except OAuthTokenValidationError as exc:
            raise OAuthLoginDenied(stage="token_validation", reason="invalid") from exc
        except OAuthExchangeError as exc:
            raise OAuthLoginDenied(stage="exchange", reason="provider_rejected") from exc
        except IdentityLinkConflictError as exc:
            raise OAuthLoginDenied(stage="identity", reason="link_conflict") from exc
        except OAuthError as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc
        except Exception as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc
        return self._resolve_active_user(provider, user_id, exchange)

    @staticmethod
    def _validate_browser_state(state: str, browser_state: str | None) -> None:
        if browser_state is None:
            raise OAuthLoginDenied(stage="browser_state", reason="missing")
        if len(state) > OAUTH_STATE_MAX_LENGTH or len(browser_state) > OAUTH_STATE_MAX_LENGTH:
            raise OAuthLoginDenied(stage="browser_state", reason="invalid")
        if not hmac.compare_digest(browser_state, state):
            raise OAuthLoginDenied(stage="browser_state", reason="invalid")

    async def consume_failed_callback(
        self,
        *,
        provider: str,
        state: str,
        browser_state: str | None,
    ) -> None:
        """Consume a browser-bound state when the provider returns an error."""
        self._provider(provider)
        self._validate_browser_state(state, browser_state)
        entry = await self._states.consume(state)
        if (
            entry is None
            or entry.provider != provider
            or entry.redirect_uri != self.callback_uri(provider)
        ):
            raise OAuthLoginDenied(stage="state", reason="invalid")

    async def _complete_login(
        self,
        provider: str,
        code: str,
        state: str,
    ) -> tuple[str | None, OAuthExchange]:
        try:
            return await complete_login(
                self._client,
                self._linker,
                provider=provider,
                code=code,
                state=state,
                redirect_uri=self.callback_uri(provider),
            )
        except OAuthClientSecretUnavailableError as exc:
            raise OAuthLoginDenied(
                stage="configuration",
                reason="secret_unavailable",
            ) from exc
        except OAuthStateError as exc:
            raise OAuthLoginDenied(stage="state", reason="invalid") from exc
        except OAuthTokenValidationError as exc:
            raise OAuthLoginDenied(stage="token_validation", reason="invalid") from exc
        except OAuthExchangeError as exc:
            raise OAuthLoginDenied(stage="exchange", reason="provider_rejected") from exc
        except IdentityLinkConflictError as exc:
            raise OAuthLoginDenied(stage="identity", reason="link_conflict") from exc
        except OAuthError as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc
        except Exception as exc:
            raise OAuthLoginDenied(stage="provider", reason="provider_rejected") from exc

    @staticmethod
    def _resolve_active_user(
        provider: str,
        user_id: str | None,
        exchange: OAuthExchange,
    ) -> OAuthLoginResult:
        subject = exchange.identity.sub
        if user_id is None:
            raise OAuthLoginDenied(
                stage="identity",
                reason="unlinked_identity",
                subject=subject,
            )
        user = stores.users.get(user_id)
        if user is None:
            raise OAuthLoginDenied(
                stage="identity",
                reason="unknown_user",
                subject=subject,
                local_user_id=user_id,
            )
        if not user.is_active:
            raise OAuthLoginDenied(
                stage="identity",
                reason="inactive_user",
                subject=subject,
                local_user_id=user_id,
            )

        # The exchange's access/id/refresh tokens deliberately leave scope
        # here. Human login needs only the verified identity and Hive session.
        return OAuthLoginResult(user=user, provider=provider, subject=subject)

    def _offer_conversion(self, provider: str, identity: OAuthIdentity) -> str | None:
        """Hold ``identity`` for a consent decision; None when none can follow.

        Conversion is anonymous account creation, so it is admitted by the same
        durable registration policy as ``/register`` (#313). A closed hive has
        nothing to offer and the refusal stays exactly the pre-M7 one; an open
        hive may offer the conversion step, and a policy that tightened in the
        meantime still honours an invitation presented with the ticket.
        """
        if registration_policy.current_mode() == registration_policy.MODE_CLOSED:
            return None
        return self._conversions.issue(provider, identity)

    async def _linked_active_user(self, provider: str, subject: str) -> HiveAccount | None:
        """The active account ``subject`` is linked to, or None."""
        try:
            user_id = await self._links.resolve(provider, subject)
        except IdentityLinkConflictError:
            return None
        if user_id is None:
            return None
        user = username_registry.get_user(user_id)
        if user is None or not user.is_active:
            return None
        return user

    async def convert_external_principal(
        self,
        *,
        provider: str,
        ticket: str,
        invitation_token: str | None = None,
    ) -> OAuthLoginResult:
        """Explicit progressive account conversion for an external principal.

        ``ticket`` is the handle a callback issued for an identity that
        verified against the provider but mapped to no local account; the
        identity is read back from the server-side store here and is never
        taken from the caller. On consent this creates one ``role="user"``
        account with no permissions, links the verified identity to it, and
        gives it one isolated personal default Workspace through the canonical
        Workspace authority. Nothing from an originating tenant is read: no
        membership, role, or interaction is imported (M7/B1 #2714).

        Admission is the durable registration policy (#313): the same closed /
        invitation / open decision as ``/register``, with invitation tokens
        spent atomically. A principal whose identity is already linked to an
        active account is returned that account, which is what the next
        ordinary callback would resolve to as well.

        Raises:
            OAuthLoginDenied: ``stage="state"`` for an unknown, expired,
                replayed, or other-provider ticket; otherwise ``stage="identity"``
                with ``registration_refused``, ``username_allocation_failed``,
                ``link_conflict`` or ``workspace_creation_failed``.
        """
        self._provider(provider)
        identity = self._conversions.consume(ticket, provider)
        if identity is None:
            raise OAuthLoginDenied(stage="state", reason="invalid")
        subject = identity.sub

        existing = await self._linked_active_user(provider, subject)
        if existing is not None:
            log_audit(
                "auth.external.convert",
                existing.id,
                target=provider,
                detail={
                    "provider": provider,
                    "subject": subject,
                    "local_user_id": existing.id,
                    "reason": "already_linked",
                },
            )
            return OAuthLoginResult(user=existing, provider=provider, subject=subject)

        token = (invitation_token or "").strip() or None
        decision = registration_policy.evaluate_registration(token)
        if not decision.allowed:
            log_audit(
                "auth.external.convert.refused",
                subject,
                target=provider,
                detail={
                    "provider": provider,
                    "reason": "registration_refused",
                    "registration_mode": decision.mode,
                    "registration_reason": decision.reason,
                },
                severity="warning",
            )
            raise OAuthLoginDenied(stage="identity", reason="registration_refused", subject=subject)

        username = _candidate_username(identity)
        if decision.reason == "invitation" and not registration_policy.redeem_invitation(
            token or "", username=username
        ):
            log_audit(
                "auth.external.convert.refused",
                subject,
                target=provider,
                detail={
                    "provider": provider,
                    "reason": "registration_refused",
                    "registration_mode": decision.mode,
                    "registration_reason": "invitation_race",
                    "invitation_id": decision.invitation_id,
                },
                severity="warning",
            )
            raise OAuthLoginDenied(stage="identity", reason="registration_refused", subject=subject)

        user = HiveAccount(
            id=str(uuid.uuid4()),
            username=username,
            password_hash=EXTERNAL_CONVERSION_PASSWORD_HASH,
            role="user",
            is_active=True,
            permissions=[],
            did=None,
            created_at=datetime.now(UTC),
        )
        try:
            username_registry.create_users([user])
        except username_registry.UsernameAllocationError as exc:
            # Deterministic refusal, as the JIT provisioner does: guessing a
            # suffix would hand this person a differently-named second account
            # and the operator no signal. The claim index is casefolded, so a
            # case-variant of the name refuses here too (#1248).
            log_audit(
                "auth.external.convert",
                subject,
                target=provider,
                detail={
                    "provider": provider,
                    "subject": subject,
                    "username": username,
                    "reason": "username_allocation_failed",
                },
                severity="warning",
            )
            raise OAuthLoginDenied(
                stage="identity",
                reason="username_allocation_failed",
                subject=subject,
            ) from exc

        try:
            await self._links.link(provider, subject, user.id)
        except IdentityLinkConflictError as exc:
            # A concurrent login or conversion won the identity link. Keep the
            # canonical account it points at and roll this duplicate
            # allocation back, so one human never holds two accounts.
            username_registry.rollback_users([user])
            existing = await self._linked_active_user(provider, subject)
            if existing is not None:
                log_audit(
                    "auth.external.convert",
                    existing.id,
                    target=provider,
                    detail={
                        "provider": provider,
                        "subject": subject,
                        "local_user_id": existing.id,
                        "reason": "superseded_by_existing_link",
                    },
                )
                return OAuthLoginResult(user=existing, provider=provider, subject=subject)
            log_audit(
                "auth.external.convert",
                subject,
                target=provider,
                detail={
                    "provider": provider,
                    "subject": subject,
                    "local_user_id": None,
                    "reason": "link_conflict_without_account",
                },
                severity="warning",
            )
            raise OAuthLoginDenied(
                stage="identity", reason="link_conflict", subject=subject
            ) from exc

        try:
            # The caller's personal default Workspace, created exactly once
            # through the canonical authority with the new account as owner.
            # No other member is added and no source-tenant data is consulted.
            workspace = await resolve_default_workspace(user.id)
        except Exception as exc:
            # No partially converted principal: unwind the account and the link
            # this call created. ``unlink`` only removes a link that still
            # points at this account, so a concurrent winner is untouched.
            username_registry.rollback_users([user])
            await self._links.unlink(provider, subject, user.id)
            log_audit(
                "auth.external.convert",
                subject,
                target=provider,
                detail={
                    "provider": provider,
                    "subject": subject,
                    "local_user_id": user.id,
                    "reason": "workspace_creation_failed",
                },
                severity="warning",
            )
            raise OAuthLoginDenied(
                stage="identity",
                reason="workspace_creation_failed",
                subject=subject,
            ) from exc

        log_audit(
            "auth.external.convert",
            user.id,
            target=provider,
            detail={
                "provider": provider,
                "subject": subject,
                "username": username,
                "local_user_id": user.id,
                "workspace_id": workspace.id,
                "registration_mode": decision.mode,
                "reason": "converted",
            },
        )
        return OAuthLoginResult(
            user=user, provider=provider, subject=subject, workspace_id=workspace.id
        )

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()


_service: OAuthLoginService | None = None


def get_oauth_login_service() -> OAuthLoginService:
    global _service
    if _service is None:
        _service = OAuthLoginService(get_settings())
    return _service


async def close_oauth_login_service() -> None:
    global _service
    if _service is not None:
        await _service.close()
        _service = None
