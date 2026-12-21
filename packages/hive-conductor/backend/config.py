"""Environment-backed settings for Hive Conductor backend."""

from __future__ import annotations

import json
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import (
    AliasChoices,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from maistro.config.settings import validate_cors_origins
from maistro.types.config import ModelBindingConfig

#: Hard bounds the schedule floor/cap settings cannot be configured outside of
#: (#1200). See the field comments on the ``Settings`` fields for why these
#: fail at startup instead of clamping. The maximum is the substrate's own
#: definition-time ceiling (``maistro.scheduling.model.MAX_CATCHUP_WINDOW_SECONDS``):
#: a product cap above it would let a create through the route and then always
#: fail at the canonical write, an error the operator config caused and could
#: not see.
SCHEDULE_FLOOR_HARD_MINIMUM_S = 300
SCHEDULE_WINDOW_HARD_MINIMUM_S = 3_600
SCHEDULE_WINDOW_HARD_MAXIMUM_S = 604_800

_BACKEND_DIR = Path(__file__).resolve().parent
# Repo root `.env` (PM POC flags) — uvicorn cwd is usually `backend/`.
_ENV_FILES: tuple[str, ...] = tuple(
    str(p)
    for p in (
        _BACKEND_DIR / ".env",
        _BACKEND_DIR.parent.parent.parent / ".env",
        Path.cwd() / ".env",
    )
    if p.is_file()
)

_OAUTH_PROVIDER_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
_OAUTH_SCOPE_RE = re.compile(r"^[A-Za-z0-9._:/-]{1,128}$")

# MAIstro permission tokens as routed through `principal_has_permission`:
# lowercase dotted names like `dags.write`, `approvals.resolve`, `hitl.answer`.
_JIT_PERMISSION_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,127}$")


def parse_provider_gateway_keys(raw: str) -> dict[str, str]:
    """Decode ``MAISTRO_PROVIDER_GATEWAY_KEYS`` (#2614).

    The variable is JSON (credential reference id -> pool key) but reaches
    this backend as a raw string, because compose must hand it over
    optional-and-empty (#367) and pydantic-settings cannot json-decode an
    empty value into a dict field. Empty means no pools configured; anything
    else must parse as an object of strings or startup stops -- a typo'd
    credential blob fails here, never per call.
    """

    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        msg = f"MAISTRO_PROVIDER_GATEWAY_KEYS must be a JSON object: {exc}"
        raise ValueError(msg) from exc
    if not isinstance(parsed, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()
    ):
        msg = "MAISTRO_PROVIDER_GATEWAY_KEYS must be a JSON object of string to string"
        raise ValueError(msg)
    return parsed


def is_valid_oauth_provider_name(value: str) -> bool:
    """Return whether ``value`` is the canonical provider URL slug."""
    return bool(_OAUTH_PROVIDER_RE.fullmatch(value))


def _https_url(value: str, *, field_name: str, origin_only: bool = False) -> str:
    candidate = value.strip()
    if len(candidate) > 2048 or any(ord(char) < 32 or ord(char) == 127 for char in candidate):
        raise ValueError(f"{field_name} has an invalid length or control character")
    try:
        parsed = urlsplit(candidate)
        _ = parsed.port
    except ValueError as exc:
        raise ValueError(f"{field_name} is not a valid URL") from exc
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"{field_name} must be an absolute HTTPS URL")
    if parsed.username is not None or parsed.password is not None or parsed.fragment:
        raise ValueError(f"{field_name} must not contain credentials or a fragment")
    if parsed.query:
        raise ValueError(f"{field_name} must not contain a query")
    if origin_only and parsed.path not in ("", "/"):
        raise ValueError(f"{field_name} must be an HTTPS origin without a path or query")
    return candidate.rstrip("/") if origin_only else candidate


class OAuthProviderSettings(BaseModel):
    """Validated non-secret configuration for one OIDC login provider.

    A provider either names its four endpoint URLs explicitly (the generic
    OIDC contract), names exactly one ``entra_tenant_id`` and derives every
    endpoint from Microsoft's tenant-specific v2 endpoints, or marks itself as
    Google (``google_provider`` / ``google_allowed_hosted_domain``) and derives
    every endpoint from Google's canonical OIDC endpoints. Mixing a derived
    form with explicit URLs would let a drifted URL quietly disagree with the
    identity the verifier admits, so the combination is refused rather than
    resolved. The Google specialization is selected by these flags only, never
    by the provider's name.
    """

    # SECURITY-REVIEW: Environment JSON is an external deserialization
    # boundary; unknown fields and input-bearing validation errors are refused.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    authorization_url: str | None = None
    token_url: str | None = None
    client_id: str = Field(min_length=1, max_length=256)
    jwks_url: str | None = None
    issuer: str | None = None
    userinfo_url: str | None = None
    scopes: tuple[str, ...] = ("openid", "profile", "email")
    client_secret_vault_key: str | None = Field(
        default=None,
        pattern=r"^[A-Z][A-Z0-9_]{0,127}$",
    )
    # One concrete Entra directory UUID. ``common`` / ``organizations`` and
    # every other multi-tenant alias are non-UUID strings and are rejected
    # here, before any token is accepted (#491 tenant admission).
    entra_tenant_id: str | None = None
    # Optional Google Workspace hosted-domain admission (bare domain, e.g. example.com).
    # When set, the verified Google id_token must carry a matching `hd` claim.
    google_allowed_hosted_domain: str | None = Field(default=None, max_length=255)
    # Explicitly mark this provider as Google OIDC (canonical endpoints derived).
    # Required when using the Google specialization without a hosted-domain constraint.
    # The provider's name never selects the specialization.
    google_provider: bool = False

    @field_validator("authorization_url", "token_url", "jwks_url", "issuer", "userinfo_url")
    @classmethod
    def validate_provider_url(cls, value: str | None, info: ValidationInfo) -> str | None:
        if value is None:
            return None
        field_name = info.field_name or "OAuth provider URL"
        return _https_url(value, field_name=field_name)

    @field_validator("client_id")
    @classmethod
    def validate_client_id(cls, value: str) -> str:
        client_id = value.strip()
        if not client_id:
            raise ValueError("client_id must not be blank")
        return client_id

    @field_validator("scopes")
    @classmethod
    def validate_scopes(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if not value or len(value) > 16:
            raise ValueError("scopes must contain between 1 and 16 entries")
        if "openid" not in value:
            raise ValueError("scopes must include openid for verified OIDC login")
        if len(set(value)) != len(value) or any(not _OAUTH_SCOPE_RE.fullmatch(v) for v in value):
            raise ValueError("scopes must be unique OAuth scope tokens")
        return value

    @field_validator("entra_tenant_id")
    @classmethod
    def validate_entra_tenant_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            # Canonical lowercase: alternate spellings of one directory must
            # not configure (or link) as two different tenants.
            return str(uuid.UUID(value.strip()))
        except ValueError as exc:
            raise ValueError(
                "entra_tenant_id must be one concrete directory UUID; multi-tenant "
                "aliases such as 'common' or 'organizations' are not admitted"
            ) from exc

    @field_validator("google_allowed_hosted_domain")
    @classmethod
    def validate_google_allowed_hosted_domain(cls, value: str | None) -> str | None:
        if value is None:
            return None
        hd = value.strip().lower()
        if not hd or " " in hd or "/" in hd or "@" in hd or "." not in hd:
            raise ValueError("google_allowed_hosted_domain must be a bare domain")
        return hd

    @model_validator(mode="after")
    def endpoints_are_explicit_or_entra_derived(self) -> OAuthProviderSettings:
        explicit = (self.authorization_url, self.token_url, self.jwks_url, self.issuer)
        google = self.google_provider or self.google_allowed_hosted_domain is not None
        if self.entra_tenant_id is not None:
            if google:
                raise ValueError("Google provider options are not valid for Entra providers")
            if any(url is not None for url in explicit) or self.userinfo_url is not None:
                raise ValueError(
                    "entra_tenant_id derives all endpoints; do not also set "
                    "authorization_url, token_url, jwks_url, issuer, or userinfo_url"
                )
            return self
        if google:
            if any(url is not None for url in explicit) or self.userinfo_url is not None:
                raise ValueError(
                    "Google provider uses canonical Google endpoints; "
                    "do not also set authorization_url, token_url, jwks_url, issuer, or userinfo_url"
                )
            return self
        if any(url is None for url in explicit):
            raise ValueError(
                "authorization_url, token_url, jwks_url, and issuer are required "
                "unless entra_tenant_id, google_provider, or google_allowed_hosted_domain derives them"
            )
        return self


class EntraJitGroupSettings(BaseModel):
    """One administrator-configured JIT-eligible Entra group mapping (#492).

    Keys are immutable Entra group object IDs, validated where the field is
    declared; the grant itself is validated again by ``EntraJitPolicy`` at
    activation so the ceilings and the mapping can never disagree.
    """

    # SECURITY-REVIEW: Environment JSON is an external deserialization
    # boundary; unknown fields and input-bearing validation errors are refused.
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    role: Literal["user"] = "user"
    permissions: tuple[str, ...] = ()

    @field_validator("permissions")
    @classmethod
    def validate_permissions(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        if len(value) > 64 or len(set(value)) != len(value):
            raise ValueError("permissions must be at most 64 unique entries")
        for permission in value:
            if not _JIT_PERMISSION_RE.fullmatch(permission):
                raise ValueError(
                    "permissions must be lowercase tokens like 'dags.write' "
                    "(letters, digits, and one of . _ : -)"
                )
        return value


class Settings(BaseSettings):
    """Load from process env and `.env` (backend dir, then repo root)."""

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES or ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # One canonical gateway field, with every deployment spelling accepted at
    # the settings boundary. Code below this layer must not inspect the alias
    # environment variables independently or the outbound SSRF allowance and
    # the request destination can disagree (#285).
    litellm_api_base: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "litellm_api_base",
            "LITELLM_API_BASE",
            "LITELLM_PROXY_URL",
            "LITELLM_BASE_URL",
            "LITELLM_URL",
            "maistro_llm_base_url",
            "MAISTRO_LLM_BASE_URL",
        ),
    )
    litellm_api_key: SecretStr | None = None
    # Must exist in litellm_config.yaml; compose passes CHAT_DEFAULT_MODEL with
    # the same value. setup.py's first-run fallback reads this field — change it
    # here, not there. (The old cerebras- alias was not in the gateway config.)
    chat_default_model: str = "gemini/gemini-2.5-flash"
    llm_http_variant: Literal["auto", "responses", "chat_completions"] = "auto"

    # F3 (loud degraded modes): with no LLM gateway configured the graph runner
    # refuses to run rather than handing back a success-shaped stub answer.
    # Set ALLOW_STUB_LLM=true to opt in to stub responses — they are then
    # labelled `"stub": true` in the payload so nothing downstream can mistake
    # one for a real result (same noise flag maistro-evolve uses,
    # SPEC-202 signal honesty). Same vocabulary as `maistro-rsi --allow-stub-llm`.
    allow_stub_llm: bool = False

    maistro_router_api_key: str | None = None
    # Separate host key used to attest the authenticated Hive user across the
    # service hop. The bearer key identifies Conductor; this key identifies the
    # delegation context and must be shared only with maistro-server.
    maistro_delegation_key: SecretStr | None = None
    maistro_service_principal: str = "conductor"
    # Provider metadata is operator config, not inferred from the gateway URL.
    # The bridge passes it into the canonical Container so Canvas and graph
    # nodes share one provider registry. Model-Binding authorizations are
    # `maistro_model_bindings` below -- one canonical list, shared by Canvas
    # and every other `model.chat`-consuming node, not a second competing one.
    provider_config_path: str = ""
    # Per-pool gateway credentials (#2614): credential reference id -> key,
    # JSON in MAISTRO_PROVIDER_GATEWAY_KEYS. Compose hands the variable over
    # optional-and-empty (#367: a secret-shaped name never carries a non-empty
    # fallback), so this field is the raw string -- a `dict` field would make
    # pydantic-settings json.loads("") and refuse every unconfigured boot.
    # `parse_provider_gateway_keys` decodes it for the embedded Container's
    # `AgentConfig.provider_gateway_keys`; empty stays fail-closed.
    maistro_provider_gateway_keys: str = ""
    # Optional explicit binding selector for the server-side Canvas quality
    # route. If omitted, exactly one matching model binding is required.
    canvas_model_binding_id: str = ""
    # The Workspace a submission that names none lands in (#158). Passed
    # explicitly into `AgentConfig.workspace_id` rather than left to core's own
    # default, so "which Workspace did this Run go to" has one answer this
    # deployment states, not two that happen to agree.
    hive_default_workspace_id: str = "default"
    maistro_agents_dir: str = "agents"
    maistro_llm_api_key: SecretStr | None = None
    maistro_model: str = "mistral-large"
    # The embedded Container's Sentinel permission table (ADR-072726-0d6b,
    # #1165). Fail-closed: the shipped empty table denies every tool, so a
    # Conductor that wants its agents to hold tool authority states it here --
    # `MAISTRO_PERMISSION_PRESET=hive_conductor_tools` (the preset matching
    # services/tool_executor's executable registry; `dangerous_tools_admin`
    # grants only engine-side names this runtime cannot dispatch) and/or
    # `MAISTRO_PERMISSIONS='{"tool_name": ["admin", "user"]}'` (JSON).
    maistro_permission_preset: str = "none"
    maistro_permissions: dict[str, list[str]] = Field(default_factory=dict)
    # Operator-declared `model.chat` Binding authorizations (#1079). Fail-closed:
    # the shipped empty list authorizes no Binding, so `llm.summarize` (and any
    # other `model.chat`-consuming node) refuses everything until a Conductor
    # states its Bindings here -- JSON list of
    # `maistro.types.config.ModelBindingConfig` objects, e.g.
    # `MAISTRO_MODEL_BINDINGS='[{"binding_id": "b1", "project_id": "p1", "provider_name": "gpt-4"}]'`.
    maistro_model_bindings: list[ModelBindingConfig] = Field(default_factory=list)
    maistro_evaluator_binding: str = ""

    conductor_data_dir: str = "~/.conductor"
    conductor_vault_path: str | None = None
    conductor_identity_path: str | None = None
    conductor_state_db: str | None = None
    conductor_admin_public_key: str | None = None
    conductor_user_public_key: str | None = None

    # A voice satellite is a device, not a person, so it holds a service
    # credential rather than a session. Both fields are required before
    # /v1/voice/ answers at all: the prefix used to skip authentication
    # entirely, and an unset key must never be what makes a route public
    # (#316). The key resolves through the vault first (SPEC-003), so
    # rotating it takes effect on the next call rather than the next restart.
    voice_service_key: SecretStr | None = None
    voice_service_account: str | None = None

    # Latching hands-free native audio (#2810). No provider commitment: with
    # `voice_live_provider` unset (the shipped default) the mode does not
    # exist — /v1/voice/live answers 409 and the UI shows an explicit
    # "unavailable", never a fallback to chained transcription + TTS. The
    # only shipped adapter is `openai-realtime`; registering it requires a
    # base URL and model AND a resolvable key (vault first, SPEC-003). The
    # key is used server-side only, to mint provider-scoped ephemeral client
    # credentials; it never reaches the browser.
    voice_live_provider: str | None = None
    voice_live_provider_base_url: str | None = None
    voice_live_provider_endpoint: str | None = None
    voice_live_provider_api_key: SecretStr | None = None
    voice_live_provider_model: str | None = None
    voice_live_session_ttl_seconds: int = 600
    voice_live_idle_timeout_seconds: int = 120
    # Consent-sheet copy the UI shows verbatim (#2810). The defaults name the
    # honest shipped behaviour; a deployment may only make them stricter.
    voice_live_retention_statement: str | None = None
    voice_live_transcript_policy: str | None = None
    voice_live_metering_statement: str | None = None

    # Serve the Content-Security-Policy under the report-only header instead of
    # enforcing it (#310). The rollout instrument, not a weaker setting: the
    # browser evaluates the same policy and reports what it would have blocked.
    # Off by default, because a report-only policy nobody promotes is a header
    # that protects nothing while looking like it does.
    csp_report_only: bool = False

    # Open Design renderer plugin (SPEC-070426-6ea8). Off by default; when enabled the
    # design service registers the provider and /design/skills gains web/video skills.
    open_design_enabled: bool = False
    open_design_url: str = "http://127.0.0.1:7456"  # DevSkim: ignore DS162092 until 2027-12-31
    open_design_token: SecretStr | None = None

    # CORS allow-list. Defaults to local-dev origins; set CORS_ORIGINS (JSON list)
    # in deployment.
    #
    # This is the field `main.py` hands to CORSMiddleware — alongside
    # allow_credentials=True and allow_methods/allow_headers of ["*"] — so it
    # is the most exposed CORS surface in the repo, and it is validated by the
    # same `validate_cors_origins` the engine's own settings use. A comment
    # saying a wildcard "is rejected by browsers" used to stand in for that
    # check; it does not hold. Starlette answers wildcard-plus-credentials by
    # echoing the request's Origin back with
    # `Access-Control-Allow-Credentials: true`, so the browser accepts it and
    # any site can make credentialed cross-origin requests.
    cors_origins: list[str] = [
        "http://localhost:5173",  # DevSkim: ignore DS162092 until 2027-12-31
        "http://localhost:8101",  # DevSkim: ignore DS162092 until 2027-12-31
        "http://127.0.0.1:5173",  # DevSkim: ignore DS162092 until 2027-12-31
        "http://127.0.0.1:8101",  # DevSkim: ignore DS162092 until 2027-12-31
    ]

    _check_cors_origins = field_validator("cors_origins")(validate_cors_origins)

    # --- Perceived-load telemetry (RUM, #1420) ---------------------------------
    # The SPA reporter (frontend/src/lib/rum.ts) is separately off unless its
    # build set VITE_RUM_ENABLED=true; both sides must opt in before any
    # observation exists. Contract: packages/hive-conductor/docs/RUM.md.
    # Off by default: an operator who never hears about RUM gets no collector.
    rum_ingest_enabled: bool = False
    # Retention bound: the in-memory ring never holds more than this many
    # observations, oldest evicted first. Clamped by RumStore to
    # [50, 10_000]; the default keeps roughly a day of light browsing.
    rum_max_events: int = 500

    # Mark the session cookie Secure so browsers refuse to send it over plain
    # HTTP. **On by default** (#369). It used to default off, with the reason
    # given as the documented dev loop being http://localhost:8101 — where a
    # Secure cookie is silently dropped and login looks like it does nothing.
    #
    # That reason is real and it is an argument for a local-development escape,
    # not for the default. A default is the shape every deployment that did not
    # think about it takes, and "every deployment that did not think about it
    # sends its session cookie in the clear" is the wrong way round. The escape
    # is `allow_insecure_transport` below, which a local run sets deliberately
    # and a reviewer can grep for.
    session_cookie_secure: bool = True

    # `lax` lets the cookie ride a top-level navigation from another site,
    # which is what makes an emailed link to a Conductor page work. `strict`
    # would break that; `none` would send it on every cross-site subrequest and
    # is only meaningful with Secure, so it is not offered as a default.
    session_cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    # Explicit human-login front-door policy. `hybrid` is the compatibility
    # default for the generic OAuth feature that already shipped: with no OAuth
    # providers configured it behaves exactly like local-only, while a
    # deployment that already configured OAuth does not silently lose it.
    # `entra` is stricter: only the provider named `entra` may be configured and
    # ordinary password login is disabled at the route boundary.
    human_auth_mode: Literal["local", "entra", "hybrid"] = "hybrid"

    # OIDC human-login providers. This object contains public endpoints,
    # client ids, and an optional *vault key name* only. Client secrets are
    # deliberately not settings values and are resolved at exchange time.
    oauth_providers: dict[str, OAuthProviderSettings] = Field(default_factory=dict)
    oauth_public_origin: str | None = None
    oauth_success_path: str = "/"

    # Entra group-gated JIT account provisioning (#492). Fail-closed: the
    # default is off, and an unlinked Entra identity stays refused exactly as
    # before. Turning it on states *which* immutable group object IDs may be
    # admitted, under a named policy version, with an optional permission
    # ceiling; membership is resolved authoritatively per login, and only the
    # configured permissions are ever granted to the created account.
    entra_jit_enabled: bool = False
    entra_jit_policy_version: str = ""
    entra_jit_groups: dict[str, EntraJitGroupSettings] = Field(default_factory=dict)
    entra_jit_allowed_permissions: tuple[str, ...] | None = None

    # The single, explicit, greppable local-development escape. Startup refuses
    # a Secure-disabled session cookie unless this is set — see
    # `maistro.security.transport.assert_session_transport_is_safe`.
    #
    # Deliberately its own flag rather than another value of
    # `session_cookie_secure`: turning off a security control and declaring a
    # development run are different statements, and collapsing them into one
    # setting is how the first becomes invisible inside the second.
    allow_insecure_transport: bool = False

    # Addresses or CIDR blocks allowed to set `X-Forwarded-Proto`. Empty means
    # no forwarded header is believed from anyone, which is the safe default: a
    # deployment that forgets to name its proxy loses HSTS rather than gaining
    # a header any caller can forge (#369).
    trusted_proxy_ips: str = ""

    hardware_preset: Literal["potato", "laptop", "desktop", "beast"] = "laptop"
    poc_mode: str = ""
    maistro_base_url: str = "http://localhost:8000"  # DevSkim: ignore DS162092 until 2027-12-31
    # ADR-096: maistro-server is the canonical backend for production task
    # execution. "demo" is the only mode allowed to run an in-process
    # in-process LocalTaskBackend — see SPEC-226.
    hive_mode: Literal["production", "demo"] = "production"

    # Host-health API (:8150) backing the infra_monitor / infra_action capability
    # slots. Token is read from the vault (key HOST_HEALTH_TOKEN) with this env as
    # fallback. URL empty → infra providers are not wired (slots stay SAFE_NOOP).
    host_health_url: str | None = None
    host_health_token: SecretStr | None = None
    infra_autonomy: Literal["approve_all", "auto_safe", "detect_only"] = "auto_safe"
    # Directories an HTTP-initiated RSI run may target, os.pathsep-separated
    # (#305). Empty means no repository is authorized -- POST /v1/rsi/runs
    # refuses every path until an operator names one. The unset state has to be
    # the refusing one: this is the difference between "run the loop on our
    # checkout" and "run a command against any directory on the box".
    rsi_repo_roots: str = ""
    # Optional JSON file of extra RSI test profiles (name -> argv list). The
    # request names a profile; it never carries a command. A missing or
    # malformed file is an error rather than an empty overlay.
    rsi_test_profiles_file: str = ""
    # The operator-recorded RSI activation contract (epic #552, slice
    # rsi-activation-contract): the JSON file whose recorded decisions
    # (backend/topology, cancellation, restart, report trust, bounded expiry)
    # turn RSI on for this deployment. Unset means RSI is disabled — a green
    # Docker/runner-image probe proves only that containment is *available*,
    # never that this deployment has decided to run candidate code. The unset
    # state has to be the refusing one, like rsi_repo_roots above.
    rsi_activation_contract_file: str = ""

    # Container dispatch for HTTP-initiated RSI runs (#509). The loop runs
    # inside an ephemeral container built from Dockerfile.rsi-runner; these
    # name the image, the gateway endpoint reachable from the container's
    # network, the compose network to join (empty = auto-detect from the
    # maistro-litellm container), and an optional host root for the per-run
    # report directories (empty = the system temp dir). Nothing here is taken
    # from a request: output directories are always derived from the run id.
    rsi_runner_image: str = "maistro-rsi-runner:latest"
    # In-compose default: maistro-litellm is the gateway's service name on
    # the stack's private bridge network, so this is container-to-container
    # and never off-host; there is no CA to sign it (same disposition as
    # DEFAULT_GATEWAY_URL in services/rsi_container_dispatch.py). The marker
    # sits on the line itself because DevSkim only honors a suppression
    # comment on the flagged line — one in the preceding comment block left
    # the finding live in CI. Deployments override this via rsi_gateway_url,
    # whose scheme is whatever the operator gives it.
    rsi_gateway_url: str = (
        "http://maistro-litellm:4000"  # devskim: ignore DS137138 until 2027-12-31
    )
    rsi_container_network: str = ""
    rsi_work_root: str = ""
    # Resource ceilings for a dispatched runner container, mirroring
    # tools/run_rsi_isolated.sh's defaults (a runaway ceiling, not a squeeze).
    rsi_container_memory: str = "6g"
    rsi_container_cpus: str = "4"
    rsi_container_pids: str = "1024"

    # self_repair (SPEC-188) cadence; <=0 disables the periodic loop (API still works).
    self_repair_interval_s: int = 90

    # Schedule frequency floor (#1200). The product refuses `/v1/schedules`
    # create/update whose recurrence can fire more often than this — measured
    # with `maistro.scheduling.cron.minimum_gap` from real consecutive fire
    # times, so list/step/range forms are all honored. The ADR reference floor
    # is 15 minutes; an operator may raise it (quieter product) or lower it,
    # but never below SCHEDULE_FLOOR_HARD_MINIMUM_S: a recurrence finer than
    # that is a busy-loop the scheduler must not accept regardless of config,
    # which is what makes the floor "configurable only within safe operator
    # bounds". Out-of-range values fail at startup rather than being silently
    # clamped — a deployment that thinks it asked for a 60s floor must not
    # quietly get 300s and start admitting schedules the operator believed
    # forbidden.
    schedule_min_frequency_gap_s: int = 900

    # Largest catch-up window a client may request on `/v1/schedules` (#1200).
    # The canonical substrate refuses windows above seven days outright
    # (maistro.scheduling.model.MAX_CATCHUP_WINDOW_SECONDS); this is the
    # product's own, tighter, operator-selected bound, defaulting to one day.
    # After downtime the window is how much missed work one evaluation will
    # consider, so it — not just the frequency floor — is what bounds backlog
    # size. Same fail-loud rule: out-of-range startup config is an error, not
    # a clamp.
    schedule_max_catchup_window_s: int = 86_400

    # Episodic memory-decay cadence (SPEC-080126-9e42). This is what makes
    # README's "decays without reinforcement" and CLAUDE.md decision #5 true at
    # runtime — the decay primitives had no production caller before it (#344).
    # <=0 disables the driver, and per the F3 precedent that is a *loud* degraded
    # mode: startup logs a warning and /health reports `degraded: true` with
    # `memory_decay.state == "disabled"`. A silent off switch here would look
    # exactly like the bug this closes.
    memory_decay_interval_s: int = 3600

    @field_validator("oauth_providers")
    @classmethod
    def validate_oauth_provider_names(
        cls, value: dict[str, OAuthProviderSettings]
    ) -> dict[str, OAuthProviderSettings]:
        if len(value) > 16:
            raise ValueError("at most 16 OAuth providers may be configured")
        if any(not is_valid_oauth_provider_name(name) for name in value):
            raise ValueError("OAuth provider names must be lowercase URL-safe slugs")
        return value

    @field_validator("schedule_min_frequency_gap_s", "schedule_max_catchup_window_s")
    @classmethod
    def validate_schedule_bounds(cls, value: int, info: ValidationInfo) -> int:
        """Refuse floor/cap config outside the safe operator bounds (#1200)."""
        if info.field_name == "schedule_min_frequency_gap_s":
            low, high = SCHEDULE_FLOOR_HARD_MINIMUM_S, SCHEDULE_WINDOW_HARD_MAXIMUM_S
            label = "schedule_min_frequency_gap_s"
        else:
            low, high = SCHEDULE_WINDOW_HARD_MINIMUM_S, SCHEDULE_WINDOW_HARD_MAXIMUM_S
            label = "schedule_max_catchup_window_s"
        if not low <= value <= high:
            raise ValueError(f"{label} must be between {low} and {high} seconds, got {value}")
        return value

    @field_validator("oauth_public_origin", mode="before")
    @classmethod
    def empty_oauth_public_origin_is_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("oauth_public_origin")
    @classmethod
    def validate_oauth_public_origin(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _https_url(value, field_name="oauth_public_origin", origin_only=True)

    @field_validator("oauth_success_path")
    @classmethod
    def validate_oauth_success_path(cls, value: str) -> str:
        parsed = urlsplit(value)
        if (
            not value.startswith("/")
            or value.startswith("//")
            or "\\" in value
            or any(ord(char) < 32 for char in value)
            or parsed.scheme
            or parsed.netloc
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("oauth_success_path must be one fixed local path")
        return value

    @model_validator(mode="after")
    def validate_oauth_wiring(self) -> Settings:
        if self.oauth_providers and self.oauth_public_origin is None:
            raise ValueError("oauth_public_origin is required when OAuth providers are configured")
        if self.human_auth_mode == "entra":
            if set(self.oauth_providers) != {"entra"}:
                raise ValueError(
                    "human_auth_mode=entra requires exactly one OAuth provider named entra"
                )
            if self.oauth_public_origin is None:
                raise ValueError("human_auth_mode=entra requires oauth_public_origin")
        return self

    @field_validator("entra_jit_groups", mode="before")
    @classmethod
    def canonicalize_entra_jit_group_ids(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        canonical: dict[str, object] = {}
        for raw_group_id, grant in value.items():
            try:
                group_id = str(uuid.UUID(str(raw_group_id).strip()))
            except ValueError as exc:
                raise ValueError(
                    "entra_jit_groups keys must be immutable Entra group object UUIDs, "
                    "never display names"
                ) from exc
            if group_id in canonical:
                raise ValueError("duplicate Entra group object ID in entra_jit_groups")
            canonical[group_id] = grant
        return canonical

    @model_validator(mode="after")
    def validate_entra_jit_wiring(self) -> Settings:
        if not self.entra_jit_enabled:
            return self
        entra = self.oauth_providers.get("entra")
        if entra is None or entra.entra_tenant_id is None:
            raise ValueError(
                "entra_jit_enabled requires the provider named entra with an entra_tenant_id"
            )
        if not self.entra_jit_groups or not self.entra_jit_policy_version.strip():
            raise ValueError(
                "entra_jit_enabled requires entra_jit_groups and entra_jit_policy_version"
            )
        # Validate the whole mapping through the real policy engine at load
        # time, so a mapping above the ceiling or outside the admitted roles
        # fails configuration -- not the first login that tries to use it.
        from services.entra_entitlements import EntraGroupGrant, jit_policy_from_config

        jit_policy_from_config(
            enabled=True,
            policy_version=self.entra_jit_policy_version,
            groups={
                group_id: EntraGroupGrant(role=grant.role, permissions=frozenset(grant.permissions))
                for group_id, grant in self.entra_jit_groups.items()
            },
            allowed_permissions=self.entra_jit_allowed_permissions,
        )
        return self

    @property
    def maistro_llm_base_url(self) -> str | None:
        """Compatibility view of the canonical gateway endpoint.

        Older callers used a second settings field for the same OpenAI-
        compatible service. Keeping a read-only view avoids breaking those
        callers while ensuring every environment alias seeds one value.
        """
        return self.litellm_api_base


@lru_cache
def get_settings() -> Settings:
    return Settings()
