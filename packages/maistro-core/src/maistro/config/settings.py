"""Application settings loaded from environment variables and optional YAML config."""

from __future__ import annotations

import functools
import logging
from typing import Any, Literal, Self
from urllib.parse import SplitResult, urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from maistro.quota.rate_profile import LimitUnit, LimitWindow
from maistro.security.resource_policy import (
    BASELINE_CIRCUIT_FAILURE_THRESHOLD,
    BASELINE_CIRCUIT_RECOVERY_TIMEOUT_S,
    BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL,
    BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE,
    BASELINE_MAX_REQUEST_BODY_BYTES,
    BASELINE_MAX_WEBHOOK_BODY_BYTES,
    BASELINE_RATE_LIMIT_BURST,
    BASELINE_RATE_LIMIT_PER_MINUTE,
    MAX_CIRCUIT_DOMAINS,
    EffectiveResourcePolicy,
    validate_resource_policy,
)
from maistro.types.config import ModelBindingConfig

logger = logging.getLogger(__name__)


def validate_permission_preset(value: str) -> str:
    """Reject a preset name that the permission policy does not define."""
    from maistro.security.permission_policy import VALID_PRESETS

    if value not in VALID_PRESETS:
        valid = ", ".join(sorted(VALID_PRESETS))
        msg = f"Unknown permission preset '{value}'. Valid values: {valid}."
        raise ValueError(msg)
    return value


def validate_task_policy_denials(entries: list[str]) -> list[str]:
    """Reject a task-acceptance denial entry that names no (user, agent) pair.

    ``TASK_POLICY_DENIED_PAIRS`` is a security control, so an entry that cannot
    be parsed must fail the boot rather than be dropped: a denial list that
    silently ignored ``artificer`` would read as enforced while admitting every
    submission. The syntax lives with the policy that reads it (#2315).
    """
    from maistro.security.task_policy import DENIED_PAIR_ENTRY_DOC, parse_denied_pair

    for position, entry in enumerate(entries, start=1):
        if parse_denied_pair(str(entry)) is None:
            msg = (
                f"TASK_POLICY_DENIED_PAIRS entry {position} is not a "
                f"{DENIED_PAIR_ENTRY_DOC.split(', e.g.', 1)[0]} pair"
            )
            raise ValueError(msg)
    return entries


def _has_http_origin_authority(parsed: SplitResult) -> bool:
    """Require a plain HTTP authority, without userinfo or URL components."""
    port = parsed.port  # May raise for malformed/out-of-range ports.
    return (
        parsed.scheme == "http"
        and parsed.username is None
        and parsed.password is None
        and not parsed.netloc.endswith(":")
        and not any((parsed.path, parsed.query, parsed.fragment))
        and (port is None or port > 0)
    )


def _is_http_loopback_origin(origin: str) -> bool:
    """Classify the local HTTP warning exception without trusting URL prefixes."""
    if any(char in origin for char in "\\?#") or any(
        ord(char) <= 32 or ord(char) == 127 for char in origin
    ):
        return False
    try:
        parsed = urlsplit(origin)
        return _has_http_origin_authority(parsed) and parsed.hostname in {
            "localhost",  # DevSkim: ignore DS162092 until 2027-12-31
            "127.0.0.1",  # DevSkim: ignore DS162092 until 2027-12-31
            "::1",  # DevSkim: ignore DS162092 until 2027-12-31
        }
    except ValueError:
        return False


def validate_cors_origins(origins: list[str]) -> list[str]:
    """Reject CORS origins that would defeat the browser's same-origin policy.

    Lives here rather than in ``config.loader`` because the loader is only one
    of two config paths, and not the one the servers read. Both paths call
    this so the guard cannot again end up on the door nobody uses.

    ``"*"`` is refused outright: every app pairs its origin list with
    ``allow_credentials=True``, and Starlette responds to a wildcard-plus-
    credentials config by echoing the request's ``Origin`` header back with
    ``Access-Control-Allow-Credentials: true`` — which lets any site on the
    internet make credentialed cross-origin requests.
    """
    cleaned: list[str] = []
    for raw in origins:
        origin = raw.strip()
        if not origin:
            continue
        if origin == "*":
            msg = (
                "CORS origins must not contain '*' — use exact origins. "
                "The apps send allow_credentials=True, so a wildcard makes every "
                "site a permitted credentialed origin."
            )
            raise ValueError(msg)
        if origin.lower() == "null":
            # Browsers serialize *opaque* origins as the literal string
            # "null": sandboxed iframes, file: pages, data: documents, and
            # some redirect chains all send `Origin: null`. Allowing it with
            # credentials grants every one of them credentialed access, and
            # they are mutually indistinguishable — there is no such thing as
            # trusting one opaque origin.
            msg = (
                "CORS origins must not contain 'null' — every sandboxed frame, "
                "file: page and data: document shares that origin, so allowing "
                "it grants them all credentialed access."
            )
            raise ValueError(msg)
        if origin.startswith("javascript:") or origin.startswith("data:"):
            msg = f"CORS origins contains unsafe origin: {origin!r}"
            raise ValueError(msg)
        if not origin.startswith("https://") and not _is_http_loopback_origin(origin):
            logger.warning("CORS origin %r is not HTTPS — use HTTPS in production", origin)
        cleaned.append(origin)
    return cleaned


def validate_circuit_max_domains(value: int) -> int:
    """Bound the LLM circuit bank's failure-domain cardinality (#1203).

    ``MAX_CIRCUIT_DOMAINS`` caps breaker bookkeeping for dynamically
    discovered providers, not exposure — so unlike the resource floors this
    needs no unsafe override to tune. Validated at the Settings boundary so
    a bad value fails at config load, before any breaker exists.
    """
    if isinstance(value, bool) or not 0 < value <= MAX_CIRCUIT_DOMAINS:
        raise ValueError(
            f"circuit_breaker_max_domains must be a positive integer <= {MAX_CIRCUIT_DOMAINS}"
        )
    return value


class RateConstraintConfig(BaseModel):
    """YAML-config counterpart of `quota.rate_profile.RateConstraint`."""

    unit: LimitUnit
    window: LimitWindow
    limit: int


class ModelRateProfileConfig(BaseModel):
    """YAML-config counterpart of `quota.rate_profile.ModelRateProfile`.

    `model` is matched against a model alias string (`models.toml`'s `alias`
    field, e.g. `"cerebras-qwen-3-235b-a22b-2507"`) by `config.rate_limits`'s
    resolver -- not a display name.
    """

    provider: str
    model: str
    constraints: list[RateConstraintConfig] = Field(default_factory=list)
    scope_key_fields: list[str] = Field(default_factory=lambda: ["provider", "model"])


class DatabaseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DB_")

    host: str = "localhost"  # DevSkim: ignore DS162092 until 2027-12-31
    port: int = 5432
    name: str = "maistro"
    user: str = "maistro"
    password: str = "maistro"

    pool_size: int = 5
    max_overflow: int = 10
    pool_recycle: int = 1800

    # asyncpg pool bounds, applied by `persistence.get_pool`. Distinct from
    # pool_size/max_overflow above, which are SQLAlchemy-shaped and unused by
    # the asyncpg path.
    asyncpg_min_size: int = 2
    asyncpg_max_size: int = 50

    @property
    def url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.user}:{self.password}@{self.host}:{self.port}/{self.name}"
        )

    @property
    def sync_url(self) -> str:
        """Synchronous URL, used by Alembic (`alembic/env.py`).

        The driver is named explicitly. Bare `postgresql://` makes SQLAlchemy
        reach for psycopg2, which this project has never declared as a
        dependency — so `alembic upgrade head`, the schema-evolution path
        ADR-087 documents, failed with ModuleNotFoundError on any clean install.
        psycopg 3 is the maintained driver and is what the lock now carries.
        """
        return (
            f"postgresql+psycopg://{self.user}:{self.password}@{self.host}:{self.port}/{self.name}"
        )


class LiteLLMSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LITELLM_")

    base_url: str = "http://localhost:4000"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31
    master_key: str = ""


class MistralSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="MISTRAL_")

    # A separate Admin Console credential -- NOT the regular completions key
    # used for chat requests -- required by MistralAdminApiVerifier
    # (quota/verifiers/mistral.py). Optional: unset means that verifier is
    # unavailable/skipped rather than an error, since not every deployment
    # needs standalone balance verification. Nothing wires that verifier yet:
    # it also requires a confirmed response-schema contract
    # (MistralRateLimitSchema, #1205) before it may be connected.
    admin_api_key: str = ""


class LangfuseSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LANGFUSE_")

    host: str = "http://localhost:3000"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31
    public_key: str = ""
    secret_key: str = ""
    enabled: bool = True


class SandboxSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SANDBOX_")

    image: str = "python:3.12-slim"
    memory_limit: str = "512m"
    cpu_count: int = 2
    timeout: int = 300
    network_disabled: bool = True
    readiness_required: bool = False
    # Host-selected bound (#1197) on command output a sandbox retains per
    # exec. Numeric default on purpose: `maistro.config` sits *below*
    # `maistro.sandbox` (fence -> runs -> config), so importing the protocol
    # constant here would be a cycle. The equality with
    # `DEFAULT_MAX_OUTPUT_BYTES` is pinned by a test; the backends clamp this
    # to `MAX_OUTPUT_BYTES_CEILING`, so an env source can lower the bound per
    # deployment but cannot raise it past the ceiling.
    max_output_bytes: int = 1024 * 1024
    # microVM backend (SPEC-190): Firecracker / Cloud-Hypervisor boot a kernel +
    # ext4 rootfs, NOT an OCI image, so these are separate from `image` (the
    # Docker ref). Using `image` as a VM rootfs would fail to boot.
    vm_kernel_image: str = "vmlinux"
    vm_rootfs_image: str = "rootfs.ext4"


class OllamaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OLLAMA_")

    base_url: str = "http://localhost:11434/v1"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31


class NtfySettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="NTFY_")

    base_url: str = ""
    default_topic: str = ""
    access_token: str = ""


class ExternalOidcProviderSettings(BaseModel):
    """One identity issuer the shipped external-door verifier vouches for (#2724).

    Compose the shipped OIDC verifier (``maistro.interactions.oidc``) by
    naming issuers here; the deployment flow (the browser callback that makes
    Entra ID or Google mint an ID token for this client) stays with the host.
    Either name a ``preset`` or give the full contract explicitly; a config
    that names neither fails at resolve time rather than composing a verifier
    that vouches for nothing.
    """

    provider: str = Field(
        description="Canonical binding name verified principals carry (e.g. 'google')",
    )
    preset: Literal["google", "entra"] | None = Field(
        default=None,
        description=(
            "Fill issuer/jwks/audience from a known provider: 'google' needs "
            "client_id; 'entra' needs tenant_id and client_id"
        ),
    )
    tenant_id: str | None = Field(
        default=None,
        description="Entra tenant (guid or domain) the app registration serves",
    )
    client_id: str | None = Field(
        default=None,
        description="OAuth client id; the default audience for preset providers",
    )
    issuer: str | None = Field(
        default=None,
        description="Exact expected `iss` claim (preset providers set this; https only "
        "outside loopback)",
    )
    audience: str | None = Field(
        default=None,
        description="Exact expected `aud` claim (defaults to client_id for presets)",
    )
    jwks_url: str | None = Field(
        default=None,
        description="Issuer JWKS endpoint (preset providers set this; https only outside loopback)",
    )
    require_email_verified: bool = Field(
        default=False,
        description="Refuse tokens whose `email_verified` claim is not true",
    )
    step_up_amr: list[str] = Field(
        default_factory=lambda: ["mfa"],
        description="`amr` values that vouch the STEP_UP assurance floor",
    )

    def resolve(self) -> Any:
        """Build the verifier's frozen provider spec from this configuration.

        Returns the ``maistro.interactions.oidc.OidcProvider``; import is
        lazy so config stays import-light. A config that names neither a
        preset nor a full explicit contract raises instead of resolving to a
        spec that would vouch for nothing.
        """
        from maistro.interactions.oidc import OidcProvider, entra_provider, google_provider

        step_up = frozenset(self.step_up_amr)
        if self.preset == "google":
            if not self.client_id:
                raise ValueError("external_oidc provider 'google' preset requires client_id")
            return google_provider(
                self.client_id,
                provider=self.provider,
                require_email_verified=self.require_email_verified,
                step_up_amr=step_up,
            )
        if self.preset == "entra":
            if not (self.tenant_id and self.client_id):
                raise ValueError(
                    "external_oidc provider 'entra' preset requires tenant_id and client_id"
                )
            return entra_provider(
                self.tenant_id,
                self.client_id,
                provider=self.provider,
                require_email_verified=self.require_email_verified,
                step_up_amr=step_up,
            )
        if not (self.issuer and self.audience and self.jwks_url):
            raise ValueError(
                f"external_oidc provider {self.provider!r} needs a preset or an explicit "
                "issuer, audience and jwks_url"
            )
        return OidcProvider(
            provider=self.provider,
            issuer=self.issuer,
            audience=self.audience,
            jwks_url=self.jwks_url,
            require_email_verified=self.require_email_verified,
            step_up_amr=step_up,
        )


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "maistro-engine"
    debug: bool = False
    # The Workspace this instance admits work into (#41), mirroring
    # AgentConfig.workspace_id. One instance is one Workspace; hard tenancy is
    # Stronghold's (ADR-019/ADR-068).
    workspace_id: str = "default"
    # This is intentionally separate from ``debug``. Weakening a security
    # resource limit requires an explicit operator statement, not an incidental
    # development flag that another subsystem may set for unrelated reasons.
    allow_unsafe_resource_overrides: bool = False
    # Default to loopback so a careless dev-server start doesn't expose the
    # API on every interface. Container deployments override this via the
    # HOST env var (e.g. HOST=0.0.0.0 in docker-compose for the server svc).  # DevSkim: ignore DS162092 until 2027-12-31
    host: str = "127.0.0.1"  # DevSkim: ignore DS162092 until 2027-12-31
    port: int = 8000

    api_keys: list[str] = Field(
        default_factory=list,
        description="Valid API bearer tokens (principal:secret entries)",
    )
    admin_api_keys: list[str] = Field(
        default_factory=list,
        description=(
            "Explicit administrator bearer tokens (principal:secret entries); "
            "authority is selected by this separate configuration list"
        ),
    )
    require_auth: bool = Field(
        default=True,
        description="Refuse to start without API keys. Set REQUIRE_AUTH=false for local dev only.",
    )
    # OIDC bearer-token backend (#2315). When all three are configured the
    # server's canonical auth dependency validates JWTs through
    # ``maistro.security.auth_jwt.JWTAuthProvider`` (optionally via the
    # HttpOnly session cookie wrapper). The API-key index classifies its own
    # credentials first; every other bearer is judged by the issuer, and a
    # credential the issuer rejects fails its request. The demo cookie
    # backend is NOT selectable here: a session cookie names a browser BFF
    # deployment, and this server ships none.
    auth_jwks_url: str = Field(
        default="",
        description="JWKS endpoint of the OIDC issuer whose JWTs authenticate API callers",
    )
    auth_jwt_issuer: str = Field(default="", description="Expected JWT `iss` claim")
    auth_jwt_audience: str = Field(default="", description="Expected JWT `aud` claim")
    auth_jwt_role_claim: str = Field(
        default="realm_access.roles",
        description="Claim (dotted path) carrying the caller's roles",
    )
    auth_session_cookie: str = Field(
        default="",
        description=(
            "HttpOnly session cookie carrying the OIDC JWT (BFF deployments). "
            "Empty keeps auth bearer-only; the demo cookie backend is never selected."
        ),
    )
    # Verified external principals at the interaction door (#2724/A10). Empty
    # (the default) composes the refusing verifier, so the external routes
    # answer the uniform unverified refusal. Naming issuers here composes the
    # shipped OIDC verifier (maistro.interactions.oidc), which verifies ID
    # tokens those issuers minted for this client against their published
    # JWKS. The producer flow that makes a provider mint the token stays with
    # the deployment; this setting only decides whose cryptographic judgment
    # the door trusts. EXTERNAL_OIDC_PROVIDERS carries the JSON list form.
    external_oidc_providers: list[ExternalOidcProviderSettings] = Field(
        default_factory=list,
        description="OIDC issuers whose ID tokens the external interaction door vouches",
    )
    # Task acceptance policy (#2315). The admission gate runs on every
    # ``TaskQueue.submit``; this is what lets it say no in a deployed process.
    # The Container installs these pairs on the policy instance it hands the
    # queue, so a denial needs no code change and no caller holding the object.
    task_policy_denied_pairs: list[str] = Field(
        default_factory=list,
        description=(
            "'user:agent' pairs whose task submissions the acceptance policy "
            "refuses at admission (403 from /tasks, no receipt minted). Empty "
            "means the gate is wired and admits everything it is not told to deny."
        ),
    )
    github_webhook_secret: str = ""
    ci_webhook_secret: str = ""
    # Post-settlement adoption surface (#2725). All three fail closed when
    # empty: the participant routes answer 503 instead of deriving unkeyed
    # (guessable) receipt tokens, and settlement registration rejects every
    # request. The pseudonym salt additionally gates conversion-event
    # pseudonyms: without it, events carry no participant identifier at all.
    adoption_receipt_token_secret: str = Field(
        default="",
        description="HMAC key for adoption receipt capability tokens (#2725).",
    )
    adoption_settlement_secret: str = Field(
        default="",
        description=(
            "Shared secret for adopting settlements from the canonical "
            "settlement path (#2725; the webhook-secret precedent)."
        ),
    )
    adoption_pseudonym_salt: str = Field(
        default="",
        description=(
            "Salt for the HMAC pseudonym in adoption conversion events. Empty "
            "means conversion events carry no participant identifier."
        ),
    )
    require_webhook_secrets: bool = Field(
        default=False,
        description="Refuse to start unless both webhook secrets are set. Off by "
        "default because the webhook routes already reject unsigned requests; "
        "turn it on to convert a runtime 503 into a boot failure.",
    )
    # The shipped server starts a built-in Canvas job consumer when a durable
    # spine and Canvas store exist (#2311). A deployment that runs the
    # supported ``maistro-canvas-worker`` service instead must be able to turn
    # that in-process consumer off: the server's governed image egress cannot
    # execute ``refine``, so a competing claim would burn attempts and
    # terminalize jobs the external worker could have completed.
    canvas_server_consumer_enabled: bool = Field(
        default=True,
        description=(
            "Start the built-in Canvas job consumer in the server process "
            "(#2311). Set CANVAS_SERVER_CONSUMER_ENABLED=false when a "
            "maistro-canvas-worker service owns the generation_jobs queue, so "
            "the server never claims (and cannot execute, e.g. refine) jobs "
            "destined for the external worker."
        ),
    )

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3080",  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31
        ],
        description="Allowed CORS origins. This is the field the FastAPI apps "
        "actually pass to CORSMiddleware — validated here, at the boundary "
        "that is read.",
    )

    _check_cors_origins = field_validator("cors_origins")(validate_cors_origins)

    _check_circuit_max_domains = field_validator("circuit_breaker_max_domains")(
        validate_circuit_max_domains
    )

    _check_task_policy_denials = field_validator("task_policy_denied_pairs")(
        validate_task_policy_denials
    )

    default_model: str = "anthropic/claude-sonnet-4-20250514"

    max_tokens_per_task: int = Field(default=100_000, description="Max LLM tokens per task")

    ollama_base_url: str = "http://localhost:11434/v1"  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31
    maistro_dry_run: bool = False
    poc_mode: str = Field(
        default="",
        description="POC mode: empty=engineering, pm=project-management fleet",
        validation_alias="MAISTRO_POC_MODE",
    )

    tier_1_model: str = ""
    tier_2_model: str = ""
    tier_3_model: str = ""
    tier_4_model: str = ""

    max_webhook_body_bytes: int = BASELINE_MAX_WEBHOOK_BODY_BYTES
    max_request_body_bytes: int = Field(
        default=BASELINE_MAX_REQUEST_BODY_BYTES,
        description="Global HTTP request body size limit enforced by PayloadSizeLimitMiddleware "
        "(distinct from max_webhook_body_bytes, which the webhook routes enforce specifically).",
    )

    rate_limit_per_minute: int = BASELINE_RATE_LIMIT_PER_MINUTE
    rate_limit_burst: int = BASELINE_RATE_LIMIT_BURST
    circuit_breaker_failure_threshold: int = BASELINE_CIRCUIT_FAILURE_THRESHOLD
    circuit_breaker_recovery_timeout_s: float = BASELINE_CIRCUIT_RECOVERY_TIMEOUT_S
    # Upper bound on distinct LLM failure domains tracked by the per-provider
    # circuit bank (#1203): memory stays bounded for dynamically discovered
    # providers. Not a resource-security floor — it bounds breaker bookkeeping,
    # not exposure — so it needs no unsafe override to tune.
    circuit_breaker_max_domains: int = 64
    # Governed ceilings on concurrently active root Runs (#1182), enforced by
    # every RunStore at admission. Tighten freely; loosening needs the override.
    max_active_root_runs_per_principal: int = BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_PRINCIPAL
    max_active_root_runs_per_workspace: int = BASELINE_MAX_ACTIVE_ROOT_RUNS_PER_WORKSPACE
    # The opt-in system-wide ceiling (#1182 "an explicit system/global ceiling
    # where needed"). The owner-decided baseline is that no global ceiling
    # exists, so unset cannot weaken anything and any configured value only
    # tightens admission at the same RunStore authority. Not a resource-policy
    # floor: there is no numeric baseline to weaken against.
    max_active_root_runs_system: int | None = Field(
        default=None,
        ge=1,
        description="Optional system-wide ceiling on concurrently active root Runs across "
        "every Workspace and principal. Unset means no explicit global ceiling.",
    )

    # Shared outbound HTTP pool (see maistro.http). Ceilings against fd
    # exhaustion, NOT a load throttle — a small cap here was measured as the
    # worst option for interactive latency (chat p50 24.14s vs 2.03s).
    http_max_connections: int = 100
    http_max_keepalive_connections: int = 50
    http_keepalive_expiry_s: float = 30.0

    task_progress_webhook_url: str = Field(
        default="",
        description="Full URL for optional task progress POST (legacy conductor-router). Empty disables.",
    )
    task_progress_webhook_api_key: str = Field(
        default="",
        description="Bearer token sent with progress webhook requests when non-empty.",
    )

    db: DatabaseSettings = Field(default_factory=DatabaseSettings)
    litellm: LiteLLMSettings = Field(default_factory=LiteLLMSettings)
    mistral: MistralSettings = Field(default_factory=MistralSettings)
    langfuse: LangfuseSettings = Field(default_factory=LangfuseSettings)
    sandbox: SandboxSettings = Field(default_factory=SandboxSettings)
    ntfy: NtfySettings = Field(default_factory=NtfySettings)

    @model_validator(mode="after")
    def _enforce_resource_security_floors(self) -> Self:
        validate_resource_policy(self.effective_resource_policy())
        return self

    def effective_resource_policy(self) -> EffectiveResourcePolicy:
        """Expose the exact values enforced by runtime resource boundaries."""
        return EffectiveResourcePolicy(
            max_request_body_bytes=self.max_request_body_bytes,
            max_webhook_body_bytes=self.max_webhook_body_bytes,
            rate_limit_per_minute=self.rate_limit_per_minute,
            rate_limit_burst=self.rate_limit_burst,
            circuit_breaker_failure_threshold=self.circuit_breaker_failure_threshold,
            circuit_breaker_recovery_timeout_s=self.circuit_breaker_recovery_timeout_s,
            max_active_root_runs_per_principal=self.max_active_root_runs_per_principal,
            max_active_root_runs_per_workspace=self.max_active_root_runs_per_workspace,
            unsafe_overrides_enabled=self.allow_unsafe_resource_overrides,
        )


class RoutingConfig(BaseModel):
    quality_weight: float = 0.6
    cost_weight: float = 0.4
    reserve_pct: float = 0.05
    priority_multipliers: dict[str, float] = Field(
        default_factory=lambda: {
            "P0": 1.5,
            "P1": 1.2,
            "P2": 1.0,
            "P3": 0.9,
            "P4": 0.8,
            "P5": 0.7,
        }
    )


class TaskTypeConfig(BaseModel):
    keywords: list[str] = Field(default_factory=list)
    min_tier: str = "small"
    preferred_strengths: list[str] = Field(default_factory=lambda: ["chat"])


class SessionsConfig(BaseModel):
    max_messages: int = 20
    ttl_seconds: int = 86400


class LearningsConfig(BaseModel):
    rca_enabled: bool = True
    rca_model: str = ""
    promotion_threshold: int = 5


class SecurityConfig(BaseModel):
    warden_enabled: bool = True
    sentinel_enabled: bool = True
    gate_query_improve: bool = True
    gate_model: str = "auto"

    @field_validator("warden_enabled", "sentinel_enabled")
    @classmethod
    def _refuse_to_pretend_to_disable(cls, value: bool, info: Any) -> bool:
        """These read as off-switches but nothing consults them.

        Leaving that silent is the dangerous direction: an operator sets
        ``warden_enabled: false``, sees no error, and reasonably concludes
        scanning is off — while every trust boundary is still scanning. The
        opposite mistake is worse still, if someone later wires the field up
        as a real disable path. Refusing the weakening value keeps the config
        honest until the knob is actually implemented.
        """
        if not value:
            msg = (
                f"{info.field_name}=false is not implemented — nothing reads this field, "
                "and the subsystem stays on regardless. Remove the setting rather than "
                "relying on it to turn protection off."
            )
            raise ValueError(msg)
        return value

    # The Sentinel permission table (ADR-072726-0d6b, #1165). Fail-closed: at
    # the shipped defaults the table is empty and denies every tool, so a
    # deployment that wants tool authority states it here. `maistro-server`
    # copies both onto `AgentConfig.security`, which is what
    # `create_container` builds the table from -- unlike the four knobs above,
    # these two are read. `strike_tracking_enabled` is deliberately still not
    # mirrored: it has no unlock path and would lock an operator out.
    permission_preset: str = "none"
    permissions: dict[str, list[str]] = Field(default_factory=dict)

    _check_permission_preset = field_validator("permission_preset")(validate_permission_preset)


class CORSConfig(BaseModel):
    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3200",  # DevSkim: ignore DS162092 until 2027-12-31; ignore DS137138 until 2027-12-31
        ]
    )
    allowed_methods: list[str] = Field(
        default_factory=lambda: ["GET", "POST", "PUT", "DELETE", "OPTIONS"]
    )
    allowed_headers: list[str] = Field(
        default_factory=lambda: [
            "Authorization",
            "Content-Type",
        ]
    )
    allow_credentials: bool = True


class RateLimitConfig(BaseModel):
    requests_per_minute: int = 300
    burst_limit: int = 50
    enabled: bool = True


class AuthConfig(BaseModel):
    jwt_secret: str = ""
    jwks_url: str = ""
    issuer: str = ""
    audience: str = ""
    client_id: str = ""
    client_secret: str = ""
    authorization_url: str = ""
    token_url: str = ""
    session_cookie_name: str = "maistro_session"
    session_max_age: int = 3600


class MaistroYamlConfig(BaseModel):
    providers: dict[str, dict[str, Any]] = Field(default_factory=dict)
    models: dict[str, dict[str, Any]] = Field(default_factory=dict)
    task_types: dict[str, TaskTypeConfig] = Field(default_factory=dict)
    routing: RoutingConfig = Field(default_factory=RoutingConfig)
    sessions: SessionsConfig = Field(default_factory=SessionsConfig)
    learnings: LearningsConfig = Field(default_factory=LearningsConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    cors: CORSConfig = Field(default_factory=CORSConfig)
    rate_limit: RateLimitConfig = Field(default_factory=RateLimitConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    model_groups: dict[str, dict[str, Any]] = Field(default_factory=dict)
    permissions: dict[str, list[str]] = Field(default_factory=dict)
    rate_profiles: list[ModelRateProfileConfig] = Field(default_factory=list)
    # Operator-declared `model.chat` Binding authorizations (#1079). Threaded
    # onto `AgentConfig.model_bindings` by whoever builds it from this loaded
    # YAML config, so `bootstrap_model_bindings()` has something to authorize
    # -- see `maistro.types.config.ModelBindingConfig` for the shape and the
    # fail-closed default (empty authorizes nothing).
    model_bindings: list[ModelBindingConfig] = Field(default_factory=list)
    # Where the provider catalog (tiers, fallback chains, cost rates, declared
    # quota allocations) is loaded from (#2614). Empty keeps the shipped
    # fail-closed default: an empty InMemoryProviderRegistry and a router
    # with nothing to select. Threaded onto `AgentConfig.provider_config_path`
    # by whoever builds that config from this loaded YAML.
    provider_config_path: str = ""
    # Per-pool gateway credentials (#2614): credential reference id -> key,
    # threaded onto `AgentConfig.provider_gateway_keys` (see the loader's
    # MAISTRO_PROVIDER_GATEWAY_KEYS override for the env form).
    provider_gateway_keys: dict[str, str] = Field(default_factory=dict)
    database_url: str = ""
    redis_url: str = ""
    agents_dir: str = ""
    litellm_url: str = "http://litellm:4000"  # DevSkim: ignore DS137138 until 2027-12-31
    litellm_key: str = ""
    router_api_key: str = ""
    jwt_secret: str = ""
    phoenix_endpoint: str = ""
    cors_origins: list[str] = Field(default_factory=list)
    max_request_body_bytes: int = 1_048_576
    webhook_secret: str = ""
    cache_breakpoints_enabled: bool = False


_yaml_config: MaistroYamlConfig | None = None


def get_yaml_config() -> MaistroYamlConfig | None:
    return _yaml_config


def set_yaml_config(cfg: MaistroYamlConfig | None) -> None:
    global _yaml_config
    _yaml_config = cfg


@functools.lru_cache
def get_settings() -> Settings:
    return Settings()
