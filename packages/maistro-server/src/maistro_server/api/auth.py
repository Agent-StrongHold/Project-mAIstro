"""Bearer token authentication for API endpoints.

Every configured API key names an explicit canonical principal (#843):
entries are ``principal:secret``. Administrator authority is selected only by
placing the same entry shape in the separate ``ADMIN_API_KEYS`` setting; it is
never inferred from secret text. A plain secret-only entry is the legacy form
that authenticated everything as the invented user ``default``; it no longer
authenticates at all and the server refuses to start while one is configured
(see ``_validate_startup``). API keys authenticate into the same canonical
``Principal`` model used by every other identity provider — there is no
API-key-only user store or authorization path (#843 stop condition).

#2315 adds the live OIDC backend selector: when ``AUTH_JWKS_URL`` (with
issuer and audience) is configured, bearer JWTs are validated through
``maistro.security.auth_jwt.JWTAuthProvider`` — optionally via the HttpOnly
session cookie wrapper for BFF deployments — and the resulting identity maps
onto the same canonical ``Principal``. Resolution order is the selection
contract: the API-key index classifies credentials it knows first (an OIDC
provider reads any Bearer string as a JWT attempt), and everything else is
judged by the issuer — a credential the issuer rejects fails its request
rather than re-entering the index it already missed. A presented bearer is
never reinterpreted as the ambient session cookie: the cookie backend is
consulted only for a caller that named no bearer of its own, so an
issuer-rejected credential gets 401 instead of somebody else's identity. The
demo cookie backend is never selected: ``build_auth_providers`` has no
construction path to it.

The cookie surface carries ADR-077's CSRF mandate (and ports ADR-070426-e9da's
defense-in-depth variant to this server, see ADR-113026-c5ef): a mutating
request that arrives riding only the session cookie — no ``Authorization``
header — must carry the ``X-Maistro-Request`` header, which a cross-site page
cannot attach without passing this server's CORS preflight. The check is
independent of authority resolution and runs before it.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from maistro.config.settings import Settings, get_settings
from maistro.protocols.auth import AuthError, CredentialNotApplicable
from maistro.security.auth_cookie import CookieAuthProvider
from maistro.security.auth_jwt import JWTAuthProvider
from maistro.security.secret_equal import secret_equal
from maistro.users import UsernameTaken, UserStore
from maistro_server.api.principal import Principal

security_scheme = HTTPBearer(auto_error=False)

#: The auth-off sentinel identity. It is a real canonical User row (the
#: ``dev`` admin), created on first use — never an invented credential.
_DEV_USER_ID = "dev"

#: The CSRF header a cookie-riding mutating request must carry
#: (ADR-113026-c5ef). Presence — not a secret value — is the contract: a
#: cross-site form or ``fetch`` cannot set a custom header without surviving
#: this server's CORS preflight, so presence is the same-origin proof.
CSRF_HEADER_NAME = "X-Maistro-Request"

#: Providers that authenticate *ambient* browser state rather than the
#: credential the caller presented. A presented bearer suppresses them (#2315).
AMBIENT_CREDENTIAL_SCHEMES = frozenset({"session_cookie"})

#: Methods the CSRF gate covers — ADR-077's state-changing set. Safe methods
#: carry no authority to abuse, so they stay ungated.
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _check_cookie_csrf(request: Request, settings: Settings, *, bearer_presented: bool) -> None:
    """Reject a cookie-riding mutating request without the CSRF header.

    The gate fires only on the shape that is actually attackable (a BFF
    deployment configured a session cookie, the request mutates, the cookie
    is the credential in play, and no custom header proves same-origin
    intent): a caller that presented its own bearer is not riding the cookie —
    and cannot ride it, because :func:`_authenticate_via_providers` suppresses
    the ambient backend for exactly that request — safe methods carry nothing
    to forge, and a bearer-only deployment has no ambient credential a foreign
    page could ride. ADR-077 requires the CSRF check to be independent of
    authority resolution and to run before it, so this raises 403 without
    consulting any provider.

    ``bearer_presented`` is the parsed scheme's answer to "did the caller name a
    bearer credential", not a truthiness test on the header: a request carrying
    ``Authorization: Basic …`` (any scheme this server does not read) still has
    the cookie as its effective credential, so it stays gated.
    """
    cookie_name = settings.auth_session_cookie
    if not cookie_name:
        return
    # A hand-built ASGI scope (tests) may omit ``method``; a real server scope
    # always carries it. Absent reads as GET — the safe-method path, which the
    # gate never covers.
    if request.scope.get("method", "GET") not in _MUTATING_METHODS:
        return
    if cookie_name not in request.cookies:
        return
    if bearer_presented:
        return
    if request.headers.get(CSRF_HEADER_NAME.lower()) is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Missing {CSRF_HEADER_NAME} header: a request authenticated "
                "by the session cookie must carry it on state-changing methods "
                "(cross-site CSRF defense, ADR-113026-c5ef)"
            ),
        )


#: The accepted API_KEYS entry syntax, stated once so the parser, the
#: startup gate, and every error message agree on it (#843).
API_KEY_ENTRY_DOC = 'principal:secret, e.g. API_KEYS=["ops:<secret>"]'


def _parse_api_key_entry(entry: str) -> tuple[str, str, frozenset[str]] | None:
    """Parse one entry into ``(principal, secret, roles)``.

    The wire format is deliberately only ``principal:secret``. Splitting at
    the first colon preserves every later colon as secret material, so a
    secret can never turn into an authority marker. Administrator authority is
    supplied by the caller for entries in ``ADMIN_API_KEYS`` rather than
    inferred from a reserved token.

    The one rejected legacy-looking shape ``principal:admin:`` is kept as an
    invalid configuration instead of being accepted with a different meaning:
    it was the old role spelling with an empty effective secret.
    """
    entry = entry.strip()
    if not entry or entry.startswith("sk-"):
        return None
    principal, separator, secret = entry.partition(":")
    if not separator or not principal.strip() or not secret.strip():
        return None
    parts = entry.split(":")
    if len(parts) == 3 and parts[1].strip().lower() == "admin" and not parts[2].strip():
        return None
    return principal.strip(), secret, frozenset({"user"})


def _entry_defect(entry: str) -> str:
    """Classify why ``entry`` fails canonical parsing, without echoing secrets."""
    stripped = entry.strip()
    if not stripped:
        return "empty"
    if stripped.startswith("sk-"):
        return "secret-shaped key with no principal prefix"
    if ":" not in stripped:
        return "plain secret-only key"
    parts = stripped.split(":")
    if not parts[0].strip():
        return "missing principal before ':'"
    if len(parts) == 3 and parts[1].strip().lower() == "admin" and not parts[2].strip():
        return "empty secret after legacy admin marker"
    return "missing secret after ':'"


def invalid_api_key_entries(settings: Settings) -> list[str]:
    """Describe invalid entries using the canonical parser, without secrets."""
    problems: list[str] = []
    for setting_name, entries in (
        ("entry", settings.api_keys),
        ("admin entry", settings.admin_api_keys),
    ):
        for position, entry in enumerate(entries, start=1):
            if _parse_api_key_entry(entry) is not None:
                continue
            problems.append(f"{setting_name} {position}: {_entry_defect(entry)}")
    return problems


def ambiguous_api_key_entries(settings: Settings) -> list[str]:
    """Describe credentials that would authenticate as more than one identity.

    A configured entry admits two bearer credentials: its bare secret and the
    full ``principal:secret`` entry. Either can collide with another entry's
    credential — the same secret under two principals, the same secret with
    different authority in the two lists, or one principal's full entry being
    another principal's bare secret. A collision must not be resolved by
    configuration order, so it is configuration invalidity instead, described
    without echoing key material (principal names and positions only).
    """
    # credential -> identity -> the entries that admit it under that identity
    admissions: dict[str, dict[tuple[str, str], list[str]]] = {}
    for label, entries in (
        ("entry", settings.api_keys),
        ("admin entry", settings.admin_api_keys),
    ):
        authority = "admin" if label == "admin entry" else "user"
        for position, entry in enumerate(entries, start=1):
            parsed = _parse_api_key_entry(entry)
            if parsed is None:
                continue
            user_id, secret, _ = parsed
            for credential in (secret, entry.strip()):
                admissions.setdefault(credential, {}).setdefault((user_id, authority), []).append(
                    f"{label} {position}"
                )

    problems: list[str] = []
    for identities in admissions.values():
        if len(identities) < 2:
            continue
        refs: list[str] = []
        described: list[str] = []
        for (user_id, authority), identity_refs in identities.items():
            described.append(f"'{user_id}' ({authority})")
            refs.extend(identity_refs)
        problems.append(
            " and ".join(refs)
            + " admit one credential as "
            + " and ".join(described)
            + "; one credential must resolve to exactly one principal"
        )
    return problems


def _configured_entries(settings: Settings) -> tuple[tuple[str, bool], ...]:
    """Return entries with authority sourced from configuration, not text."""
    return tuple((entry, False) for entry in settings.api_keys) + tuple(
        (entry, True) for entry in settings.admin_api_keys
    )


#: Cached provider chains keyed by the settings that built them. The JWT
#: provider owns the JWKS client cache, so one process must hold one provider
#: per configuration — a per-request construction would re-fetch the JWKS on
#: every call and turn auth into an availability dependency on the issuer.
_PROVIDER_CHAINS: dict[tuple[str, str, str, str, str], list[Any]] = {}


def build_auth_providers(settings: Settings) -> list[Any]:
    """Return the live OIDC provider chain, or [] when auth is key-index only.

    Selection is configuration-driven: a fully configured issuer wires the
    JWT backend, and naming ``auth_session_cookie`` wraps it in the HttpOnly
    cookie backend for BFF deployments. The demo cookie provider is
    deliberately unreachable from here — a demo session backend is not a
    production selector outcome (#2315), so no configuration can construct
    one.
    """
    if not (settings.auth_jwks_url and settings.auth_jwt_issuer and settings.auth_jwt_audience):
        return []
    key = (
        settings.auth_jwks_url,
        settings.auth_jwt_issuer,
        settings.auth_jwt_audience,
        settings.auth_jwt_role_claim,
        settings.auth_session_cookie,
    )
    chain = _PROVIDER_CHAINS.get(key)
    if chain is not None:
        return chain
    jwt_provider = JWTAuthProvider(
        jwks_url=settings.auth_jwks_url,
        issuer=settings.auth_jwt_issuer,
        audience=settings.auth_jwt_audience,
        role_claim=settings.auth_jwt_role_claim,
    )
    chain = (
        [
            CookieAuthProvider(
                jwt_provider=jwt_provider,
                cookie_name=settings.auth_session_cookie,
            )
        ]
        if settings.auth_session_cookie
        else []
    ) + [jwt_provider]
    _PROVIDER_CHAINS[key] = chain
    return chain


def auth_enabled(settings: Settings) -> bool:
    """Whether any production backend can authenticate a caller.

    True for the key index (any configured entry) or a configured OIDC
    issuer. The single place the "auth is disabled" sentinel is decided, so
    WS, health diagnostics and rate limiting cannot disagree with the REST
    dependency about whether an identity exists.
    """
    return bool(settings.api_keys or settings.admin_api_keys or build_auth_providers(settings))


def _principal_from_identity(user_id: str, username: str, roles: frozenset[str]) -> Principal:
    """Project a provider identity onto the canonical principal.

    Roles come from the issuer's signed role claim — structured authority
    from a configured trust source, not inferred from secret text (#843). The
    implicit ``user`` role keeps the every-authenticated-caller baseline the
    key index grants, and ``admin`` only ever arrives because the issuer said
    so.
    """
    return Principal(user_id=user_id, username=username, roles=frozenset(roles | {"user"}))


async def _authenticate_via_providers(
    authorization: str | None,
    headers: dict[str, str] | None,
    settings: Settings,
) -> Principal | None:
    """Run the OIDC chain; None means "no provider answered".

    ``AuthError`` is "recognized but rejected" (or the issuer was
    unreachable): it fails the request rather than degrading into another
    backend's interpretation of a credential the issuer already judged. The
    key index is consulted by the caller BEFORE this function — an OIDC
    provider regards every Bearer string as a JWT attempt, so the reverse
    order would make an API-key deployment with an issuer configured unable
    to authenticate its own keys.

    A presented bearer also suppresses the ambient cookie backend (#2315).
    ``CookieAuthProvider`` reads the session cookie and ignores its
    ``authorization`` argument — by design, since the point of the BFF surface
    is that the browser holds the token — so consulting it after a bearer had
    been judged would turn "this credential was rejected" into "authenticated
    as whoever the cookie names", with no ``X-Maistro-Request`` required (the
    CSRF gate stands down for callers presenting their own credential). One
    presented credential, one judgement: garbage gets 401, not an admin.
    """
    providers = build_auth_providers(settings)
    if not providers:
        return None
    headers_map = dict(headers) if headers else None
    ambient_suppressed = bool(authorization and authorization.strip())
    for provider in providers:
        if ambient_suppressed and getattr(provider, "scheme", "") in AMBIENT_CREDENTIAL_SCHEMES:
            continue
        try:
            identity = await provider.authenticate(authorization, headers=headers_map)
        except CredentialNotApplicable:
            continue
        except AuthError:
            raise
        return _principal_from_identity(
            identity.user_id, identity.username, frozenset(identity.roles)
        )
    return None


async def resolve_principal(
    token: str,
    settings: Settings,
    *,
    headers: dict[str, str] | None = None,
) -> Principal | None:
    """Resolve a bearer credential to a principal, or None if invalid.

    Resolution order is the selection contract (#2315): a credential the
    API-key index knows is a key-index credential — OIDC backends treat every
    Bearer string as a JWT attempt, so they run only for credentials the
    index does not recognize. An issuer-issued credential that fails
    validation fails here (None), never as a different identity.
    """
    index_principal = resolve_token_principal(token, settings)
    if index_principal is not None:
        return index_principal
    # A non-empty token is a bearer the caller named for itself: the ambient
    # session cookie is not consulted, and the issuer's refusal is the answer
    # (None) rather than a second opinion from another backend (#2315).
    try:
        return await _authenticate_via_providers(
            f"Bearer {token}" if token else None,
            headers,
            settings,
        )
    except AuthError:
        return None


def resolve_token_principal(token: str, settings: Settings) -> Principal | None:
    """Resolve a bearer secret against the API-key index, or None if invalid.

    This is the static half of resolution — the OIDC providers (#2315) run in
    :func:`resolve_principal` before callers reach here. The dev-principal
    sentinel exists only when no backend at all is configured.
    """
    if not auth_enabled(settings):
        # nosec B106 — auth is DISABLED (no keys, no OIDC issuer), so we
        # construct a dev principal. Auth-off is a sentinel path, not a
        # hardcoded credential.
        return Principal(user_id="dev", roles=frozenset({"admin", "user"}))  # nosec B106
    index = _build_token_index(settings)
    for secret, principal in index.items():
        if principal is not None and secret_equal(token, secret):
            return principal
    return None


def _build_token_index(settings: Settings) -> dict[str, Principal | None]:
    """Map bearer secret -> principal for configured key entries.

    Legacy plain secret-only entries are deliberately absent from the index
    (#843): even if the startup gate is bypassed, presenting one must fail
    closed rather than authenticate as an invented ``default`` user.

    Both the bare secret and the full configured entry authenticate. The
    bare secret is the credential clients send (the principal prefix is
    server-side configuration), which is what lets an installation rewrite
    a legacy plain key ``<secret>`` as ``principal:<secret>`` and keep every
    existing client working — the #843 migration path. Administrator roles
    come only from the list that supplied the entry.

    A credential admitted by two entries as two different identities is
    mapped to ``None`` here and so authenticates nobody (#1095): which
    identity wins must never be a question of list order. The startup gate
    (`ambiguous_api_key_entries`) rejects the configuration outright; this is
    the fail-closed half for a gate that is bypassed.
    """
    index: dict[str, Principal | None] = {}
    for entry, is_admin in _configured_entries(settings):
        parsed = _parse_api_key_entry(entry)
        if parsed is None:
            continue
        user_id, secret, _ = parsed
        roles = frozenset({"admin", "user"}) if is_admin else frozenset({"user"})
        principal = Principal(user_id=user_id, roles=roles)
        for credential in (secret, entry.strip()):
            if credential not in index:
                index[credential] = principal
                continue
            existing = index[credential]
            if existing is None or existing.user_id != user_id or existing.roles != roles:
                index[credential] = None
    return index


def _user_store_from_app(app: Any) -> UserStore | None:
    """The canonical User store wired on the app container, if any."""
    state = getattr(app, "state", None)
    store = getattr(state, "user_store", None)
    return store if store is not None else None


def _request_user_store(request: Request) -> UserStore | None:
    return _user_store_from_app(request.scope.get("app"))


async def ensure_canonical_user(store: UserStore, user_id: str, *, admin: bool) -> None:
    """Guarantee a canonical ``maistro.users`` row exists for ``user_id``.

    Users are the identity owner (``maistro.users``): every principal that
    crosses the HTTP boundary must resolve to one. The auth-off ``dev``
    sentinel maps to the ``dev`` admin account; API-key principals map to
    credential-less service accounts with the same id, so downstream
    owner_id columns stay stable across restarts. Creation is idempotent:
    a concurrent request winning the race just leaves the row in place.
    """
    if await store.get(user_id) is not None:
        return
    try:
        await store.create(
            username=user_id,
            role="admin" if admin else "member",
            display_name="Development admin" if admin and user_id == _DEV_USER_ID else "",
            user_id=user_id,
        )
    except UsernameTaken:
        await store.get(user_id)


async def _canonicalize_principal(request: Request, principal: Principal) -> Principal:
    """Resolve a static principal onto its canonical User row, fail-closed.

    A deployment with no User store has no identity owner, so nothing
    downstream (sessions, preferences, memories, ownership) can work: 503
    rather than authenticating as an account that does not exist.
    """
    store = _request_user_store(request)
    if store is None:
        raise HTTPException(status_code=503, detail="User store is not configured")
    await ensure_canonical_user(store, principal.user_id, admin=principal.is_admin)
    return principal


async def verify_api_key(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(security_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Principal:
    """Verify bearer credential (or session cookie) and return its principal.

    Resolution order is the selection contract: the key index classifies
    credentials it knows first (an OIDC provider reads any Bearer string as a
    JWT attempt), and everything else is judged by the issuer — a credential
    the issuer rejected fails here rather than being reinterpreted by the
    index. A caller that named no bearer is the only one the session cookie can
    authenticate (#2315). Before any of that, a cookie-riding mutating request
    without the CSRF header is refused (ADR-113026-c5ef): the check is
    independent of authority resolution and runs before it (ADR-077).

    The returned principal always resolves to a canonical ``maistro.users``
    User row — including the auth-disabled ``dev`` admin — so callers may
    treat ``user_id`` as a durable identity without a second lookup.
    """
    bearer_presented = credentials is not None
    _check_cookie_csrf(request, settings, bearer_presented=bearer_presented)
    if not auth_enabled(settings):
        # nosec B106 — auth is DISABLED (both key lists empty, no OIDC issuer),
        # so we resolve the dev principal. Auth-off is a sentinel path, not a
        # hardcoded credential; the canonical ``dev`` admin User row backs it.
        return await _canonicalize_principal(
            request,
            Principal(user_id=_DEV_USER_ID, roles=frozenset({"admin", "user"})),  # nosec B106
        )

    headers = dict(request.headers)
    # Index credentials resolve first: an OIDC provider reads any Bearer
    # string as a JWT attempt, so the key index must classify its own
    # credentials before the issuer sees them (see resolve_principal).
    if credentials is not None:
        index_principal = resolve_token_principal(credentials.credentials, settings)
        if index_principal is not None:
            return await _canonicalize_principal(request, index_principal)

    authorization = (
        f"{credentials.scheme} {credentials.credentials}" if credentials is not None else None
    )
    try:
        principal = await _authenticate_via_providers(authorization, headers, settings)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credential rejected by authentication provider",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    if principal is not None:
        # OIDC-issued identities are canonicalized the same way: the User
        # row carries the issuer's subject id, so sessions, preferences and
        # ownership all reference the same durable identity.
        return await _canonicalize_principal(request, principal)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid API key",
        headers={"WWW-Authenticate": "Bearer"},
    )


RequireAuth = Annotated[Principal, Depends(verify_api_key)]
