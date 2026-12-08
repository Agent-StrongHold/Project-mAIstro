"""Secure product wiring for OIDC login through Hive's existing session model."""

from __future__ import annotations

import base64
import hmac
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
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
from maistro.workspaces.authorization import WorkspaceAuthorizationDenied
from services.entra_jit import EntraJitProvisioner, _candidate_username, build_entra_jit_provisioner
from services.entra_oauth import ProductIdTokenVerifier
from services.model_store import JsonStore
from services.secrets import resolve_secret
from services.workspace_authority import create_workspace as create_canonical_workspace

OAUTH_CALLBACK_BASE_PATH = "/v1/auth/oauth"
OAUTH_STATE_COOKIE_PREFIX = "__Host-hive_oauth_state_"
OAUTH_STATE_TTL_SECONDS = 300
OAUTH_STATE_MAX_LENGTH = 256
OAUTH_MAX_PENDING_STATES = 1024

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
    "username_allocation_failed",
    "workspace_creation_failed",
]

_IDENTITY_LINK_LOCK = threading.RLock()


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
    ) -> None:
        super().__init__("OAuth authentication failed")
        self.stage = stage
        self.reason = reason
        self.subject = subject
        self.local_user_id = local_user_id


def oauth_callback_path(provider: str) -> str:
    return f"{OAUTH_CALLBACK_BASE_PATH}/{provider}/callback"


def oauth_state_cookie_name(provider: str) -> str:
    return f"{OAUTH_STATE_COOKIE_PREFIX}{provider}"


def _validate_link_component(value: str, *, name: str, max_length: int) -> str:
    if not value or len(value) > max_length or any(ord(char) < 32 for char in value):
        raise IdentityLinkConflictError(f"invalid {name}")
    return value


def _validate_provider_name(value: str) -> str:
    if not is_valid_oauth_provider_name(value):
        raise IdentityLinkConflictError("invalid provider")
    return value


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


@dataclass(frozen=True)
class OAuthLoginResult:
    user: HiveAccount
    provider: str
    subject: str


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
        # ProductIdTokenVerifier preserves the generic JWKS path for ordinary
        # OIDC providers and adds only Entra's verified tid/oid normalization.
        self._client = OAuth2Client(
            providers=providers,
            state_store=self._states,
            http=self._http,
            secret_resolver=self._resolve_client_secret,
            id_token_verifier=ProductIdTokenVerifier(),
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
        return self._resolve_active_user(provider, user_id, exchange)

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

    async def convert_external_principal(
        self,
        *,
        provider: str,
        subject: str,
        identity: OAuthIdentity,
    ) -> OAuthLoginResult:
        """Explicit progressive account conversion for an external principal.

        Creates a new isolated personal account and workspace for a previously
        verified external identity. This is a consent-based registration flow
        (M7/B1 #2714) — separate account, membership and entitlements with
        no source tenant membership or confidential interaction import.

        Args:
            provider: The OAuth provider name (e.g., "entra")
            subject: The verified external subject (provider-specific stable ID)
            identity: The verified OAuthIdentity with display_name, email, etc.

        Returns:
            OAuthLoginResult with the new user, provider, and subject.

        Raises:
            OAuthLoginDenied: If conversion cannot proceed.
        """
        self._provider(provider)
        # Validate the subject format
        _validate_link_component(subject, name="subject", max_length=512)
        _validate_provider_name(provider)

        # Derive a username from the verified identity
        username = _candidate_username(identity)

        # Create the new user account with atomic username allocation
        import uuid
        from datetime import UTC, datetime

        from models.schemas import HiveAccount

        from services import username_registry

        user_id = str(uuid.uuid4())
        # Conversion accounts use a marker that allows password login if the
        # user sets one later (unlike JIT which uses unusable password hash).
        password_hash = "!external-conversion"
        user = HiveAccount(
            id=user_id,
            username=username,
            password_hash=password_hash,
            role="user",
            is_active=True,
            permissions=[],
            did=None,
            created_at=datetime.now(UTC),
        )
        try:
            username_registry.create_users([user])
        except username_registry.UsernameTakenError as exc:
            # Username conflict — try with a suffix
            import re

            _JIT_USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{2,62}[A-Za-z0-9]$")
            for i in range(1, 100):
                suffixed = f"{username}-{i}"
                if _JIT_USERNAME_RE.fullmatch(suffixed):
                    user_id = str(uuid.uuid4())  # Update user_id for the new user
                    user = HiveAccount(
                        id=user_id,
                        username=suffixed,
                        password_hash=password_hash,
                        role="user",
                        is_active=True,
                        permissions=[],
                        did=None,
                        created_at=datetime.now(UTC),
                    )
                    try:
                        username_registry.create_users([user])
                        break
                    except username_registry.UsernameTakenError:
                        continue
            else:
                raise OAuthLoginDenied(
                    stage="identity",
                    reason="username_allocation_failed",
                    subject=subject,
                ) from exc
        except username_registry.UsernameAllocationError as exc:
            raise OAuthLoginDenied(
                stage="identity",
                reason="username_allocation_failed",
                subject=subject,
            ) from exc

        # Link the external identity to the new account
        try:
            await self._links.link(provider, subject, user_id)
        except IdentityLinkConflictError as exc:
            # Rollback the user creation
            username_registry.rollback_users([user])
            raise OAuthLoginDenied(
                stage="identity",
                reason="link_conflict",
                subject=subject,
            ) from exc

        # Create isolated personal workspace
        try:
            from maistro.personas.checklist import default_checklist_ids
            from services.persona_authoring import all_persona_templates

            templates = all_persona_templates()
            persona_template_id = (
                "default" if "default" in templates else next(iter(templates.keys()), "default")
            )
            template = templates.get(persona_template_id)
            checklist = default_checklist_ids(template) if template is not None else []
            workspace = await create_canonical_workspace(
                creator_user_id=user_id,
                name=f"{username}'s Workspace",
                persona_template_id=persona_template_id,
                checklist=checklist,
                theme_id="default",
                voice_tone_override=None,
            )
        except (WorkspaceAuthorizationDenied, Exception) as exc:
            # Rollback user and link on workspace creation failure
            username_registry.rollback_users([user])
            # Best effort link removal
            with _IDENTITY_LINK_LOCK:
                key = _identity_link_key(provider, subject)
                self._links._store.pop(key, None)
            raise OAuthLoginDenied(
                stage="identity",
                reason="workspace_creation_failed",
                subject=subject,
            ) from exc

        log_audit(
            "auth.external.convert",
            user_id,
            target=provider,
            detail={
                "provider": provider,
                "subject": subject,
                "username": username,
                "workspace_id": workspace.id,
                "reason": "converted",
            },
            severity="info",
        )

        return OAuthLoginResult(user=user, provider=provider, subject=subject)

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
