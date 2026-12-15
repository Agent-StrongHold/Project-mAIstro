"""The latching hands-free native audio session authority (#2810).

Live voice is a *mode of the chat composer*, not a second agent. Everything a
spoken turn executes runs through the canonical chat admission the typed
composer uses (`services.chat_runs.admit_turn` → one canonical Run, #1037) —
this module owns only what the mode itself needs: the consent-gated session
lifecycle, the scoped expiring credentials, and the mode's telemetry ledger.
It never admits a turn, never stores a transcript, and never authorizes a
tool; a finalized audio transcript enters the session exactly where a typed
message does.

Three properties make the credential a control rather than a decoration:

**Unset means closed.** With no registered native audio provider the mode does
not exist: the manifest answers 409 and the UI shows an explicit
"unavailable", because "chained transcription + TTS is a different mode, never
a silent fallback" (#2810). There is no configuration of this file that makes
an unregistered provider start.

**The server key never leaves the process.** The provider's long-lived key
resolves per call (`services.secrets.resolve_secret`, SPEC-003) and is used
only server-side to mint a provider-issued *ephemeral, scoped* client
credential. The browser receives that ephemeral value plus the control-plane
token — both expire — never the provider key.

**Release is explicit and audited.** The credential hash is dropped on End,
on expiry, on the idle timeout, and on the hidden/disconnected default stop
(#2810: "Default stop when hidden or disconnected; deliberate restart only").
The plaintext token is never stored — only its SHA-256 — so nothing in the
store can replay a released session.
"""

from __future__ import annotations

import hashlib
import secrets as _secrets
import uuid as _uuid
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from maistro.http import shared_client
from maistro.security.outbound import configure_outbound_policy


#: Shape of one consent-sheet acknowledgment (#2810: "Offer an explicit consent
#: sheet naming provider, audio destination, retention, optional transcript
#: policy, metering and active Project"). Every field must be affirmatively
#: true; a missing or false field is a refusal, not a default.
class VoiceLiveConsent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    provider: str = ""
    acknowledges_destination: bool = False
    acknowledges_retention: bool = False
    acknowledges_transcript_policy: bool = False
    acknowledges_metering: bool = False


class LiveUnavailable(Exception):
    """No native audio provider is registered; the mode does not exist."""


class ConsentRequired(Exception):
    """The consent sheet was not affirmatively acknowledged."""


class SessionNotFound(Exception):
    """The live session does not exist — or belongs to someone else.

    Same answer for both, so a foreign identifier is not an oracle about
    which live sessions exist.
    """


class SessionAlreadyActive(Exception):
    """A live session is already latched for this chat session.

    Deliberate restart only (#2810): the client must End first, and rapid
    double-clicks cannot silently rotate a live credential.
    """


class SessionExpired(Exception):
    """The credential expired, idled out, or was already released."""


class UnknownEventKind(Exception):
    """A telemetry event this authority does not define was sent."""


class ProviderFailure(Exception):
    """The registered provider refused or failed to mint an ephemeral session."""


class ProviderEphemeral(BaseModel):
    """What the provider minted for one browser session."""

    credential: str
    expires_at: datetime | None = None
    endpoint: str | None = None


class NativeAudioProvider(Protocol):
    """A registered native duplex audio provider (#2810: no provider commitment).

    `native-duplex` is the only admissible kind: audio in and audio out with
    interruption. A transcription-then-TTS chain is a different mode and is
    deliberately unrepresentable here — a provider that cannot speak this
    shape cannot be registered, which is what keeps "never a silent fallback"
    a type-level fact instead of a promise.
    """

    name: str
    kind: Literal["native-duplex"]
    display_name: str
    #: Where the browser opens its media/realtime transport.
    endpoint: str | None
    model: str
    supports_barge_in: bool
    #: Consent-sheet copy (#2810), shown verbatim before capture.
    destination: str
    retention: str
    transcript_policy: str
    metering: str

    async def create_ephemeral_session(self) -> ProviderEphemeral: ...


class OpenAICompatibleRealtimeProvider:
    """The shipped adapter for OpenAI-compatible realtime endpoints.

    Registered only when every setting it needs is present
    (`voice_live_provider == "openai-realtime"`, a base URL, and a resolvable
    key): a half-configured provider must read as "mode unavailable", not as
    a start that fails at first audio. The long-lived key is used server-side
    only, to POST one ephemeral client credential per live session.
    """

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        endpoint: str | None,
        model: str,
        api_key: str,
        retention: str,
        transcript_policy: str,
        metering: str,
    ) -> None:
        self.name = name
        self.kind: Literal["native-duplex"] = "native-duplex"
        self.display_name = "OpenAI-compatible realtime"
        self.endpoint = endpoint
        self.model = model
        self.supports_barge_in = True
        self.destination = (
            f"Microphone audio is streamed over a live duplex connection to "
            f"{base_url} while the session is active."
        )
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.retention = retention
        self.transcript_policy = transcript_policy
        self.metering = metering

    def current_api_key(self) -> str:
        """The credential currently held, for rotation comparison."""

        return self._api_key

    def set_api_key(self, api_key: str) -> None:
        """Swap in a rotated credential (registered_provider re-resolution)."""

        self._api_key = api_key

    async def create_ephemeral_session(self) -> ProviderEphemeral:
        import httpx

        try:
            # The shared pool, not a private client (#155): every outbound
            # request this process makes rides the transport the outbound
            # policy guards, redirect hops included. The provider origin was
            # registered at construction (`_configured_openai_realtime`), so
            # an operator-configured endpoint is an allowance, not a bypass.
            async with shared_client(timeout=10.0) as client:
                resp = await client.post(
                    f"{self._base_url}/v1/realtime/sessions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={"model": self.model},
                )
        except httpx.HTTPError as exc:
            raise ProviderFailure(f"provider session endpoint unreachable: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderFailure(
                f"provider refused the ephemeral session (HTTP {resp.status_code})"
            )
        try:
            body: dict[str, Any] = resp.json()
        except ValueError as exc:
            raise ProviderFailure("provider returned a non-JSON session body") from exc
        secret = body.get("client_secret")
        value = (
            secret.get("value")
            if isinstance(secret, dict)
            else (secret if isinstance(secret, str) else None)
        )
        if not value:
            raise ProviderFailure("provider session body carried no scoped client credential")
        expires_at: datetime | None = None
        raw_expires = (
            secret.get("expires_at") if isinstance(secret, dict) else body.get("expires_at")
        )
        if isinstance(raw_expires, (int, float)):
            expires_at = datetime.fromtimestamp(raw_expires, tz=UTC)
        return ProviderEphemeral(credential=value, expires_at=expires_at, endpoint=self.endpoint)


_PROVIDERS: dict[str, NativeAudioProvider] = {}
#: Chat session → live session, while latched. The single-active rule (#2810:
#: "Handle double clicks … deliberate restart only") is enforced here, not in
#: the route, so nothing else can mint a second credential for one chat
#: session by calling the service directly.
_ACTIVE_BY_CHAT: dict[str, str] = {}
#: Live session id → the session row, while the credential is outstanding.
#: Ended and expired rows move to `_ARCHIVE` (bounded), which is what makes
#: End observable (the view answers "ended", not 404) and End idempotent.
_LIVE: dict[str, VoiceLiveSession] = {}
_ARCHIVE: dict[str, VoiceLiveSession] = {}
_ARCHIVE_LIMIT = 500

#: Control-plane event kinds. Anything else is a 422: an unknown kind must
#: not be banked silently, because a report that cannot say what it dropped
#: is not evidence (#31's completion-claim rule).
EVENT_KINDS = frozenset(
    {
        "listening",
        "speaking",
        "muted",
        "resumed",
        "first_audio",
        "interrupted",
        "turn_committed",
        "turn_failed",
        "placement",
        "duplicate_action",
        "user_correction",
        "provider_usage",
        "hidden",
        "disconnected",
        "ended",
    }
)
#: Events that default-stop the session (#2810).
TERMINAL_EVENT_KINDS = frozenset({"hidden", "disconnected", "ended"})


class VoiceLiveSession(BaseModel):
    model_config = ConfigDict(extra="ignore")

    live_session_id: str
    user_id: str
    workspace_id: str
    chat_session_id: str
    project_id: str | None = None
    provider_name: str
    #: SHA-256 of the control-plane token. The token itself never lands here.
    credential_hash: str | None
    created_at: datetime
    expires_at: datetime
    last_event_at: datetime
    status: Literal["connecting", "active", "paused", "ended", "expired"] = "connecting"
    end_reason: str | None = None
    consent: VoiceLiveConsent
    #: Bounded per-session event ledger, newest last.
    events: list[dict[str, Any]] = Field(default_factory=list, max_length=200)


def _now() -> datetime:
    return datetime.now(UTC)


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _resolve_settings() -> dict[str, Any]:
    from config import get_settings

    return {
        "provider": get_settings().voice_live_provider,
        "base_url": get_settings().voice_live_provider_base_url,
        "endpoint": get_settings().voice_live_provider_endpoint,
        "model": get_settings().voice_live_provider_model,
        "ttl": get_settings().voice_live_session_ttl_seconds,
        "idle": get_settings().voice_live_idle_timeout_seconds,
        "retention": get_settings().voice_live_retention_statement,
        "transcript": get_settings().voice_live_transcript_policy,
        "metering": get_settings().voice_live_metering_statement,
        "key": get_settings().voice_live_provider_api_key,
    }


def registered_provider() -> NativeAudioProvider | None:
    """The provider this deployment registered, or `None`.

    Reads settings on every call: a provider key rotated through the vault
    (SPEC-003) takes effect on the next live-session start, and a deployment
    that unsets the provider stops answering at the next manifest read rather
    than at the next restart.
    """
    provider_name = _resolve_settings()["provider"]
    if not provider_name:
        return None
    if provider_name in _PROVIDERS:
        provider = _PROVIDERS[provider_name]
        # Re-resolve the credential on every issuance so a vault rotation or
        # removal of VOICE_LIVE_PROVIDER_API_KEY takes effect on the next
        # session start (SPEC-003) instead of at process restart.
        from services.secrets import resolve_secret

        key = resolve_secret(
            "VOICE_LIVE_PROVIDER_API_KEY",
            config_value=_resolve_settings()["key"],
            env_var="VOICE_LIVE_PROVIDER_API_KEY",
        )
        if key != provider.current_api_key():
            if not key:
                del _PROVIDERS[provider_name]
                return None
            provider.set_api_key(key)
        return provider
    if provider_name != "openai-realtime":
        return None
    return _configured_openai_realtime()


def _configured_openai_realtime() -> NativeAudioProvider | None:
    from services.secrets import resolve_secret

    s = _resolve_settings()
    base_url = (s["base_url"] or "").strip()
    model = (s["model"] or "").strip()
    if not base_url or not model:
        return None
    key = resolve_secret(
        "VOICE_LIVE_PROVIDER_API_KEY",
        config_value=s["key"],
        env_var="VOICE_LIVE_PROVIDER_API_KEY",
    )
    if not key:
        return None
    # The provider base URL is operator-configured, so its origin must be
    # allowed by name (the HomeAssistantIntegration precedent): a pooled
    # client refuses any origin the policy has not signed off on, and the
    # ephemeral-session POST would otherwise be refused at first use.
    configure_outbound_policy(base_url)
    provider = OpenAICompatibleRealtimeProvider(
        name="openai-realtime",
        base_url=base_url,
        endpoint=(s["endpoint"] or "").strip() or None,
        model=model,
        api_key=key,
        retention=s["retention"] or "Audio is not retained after the session ends.",
        transcript_policy=s["transcript"]
        or "Final transcripts only; partial transcripts never execute.",
        metering=s["metering"] or "Provider audio usage is metered per completed task.",
    )
    _PROVIDERS[provider.name] = provider
    return provider


def consent_policy(provider: NativeAudioProvider) -> dict[str, Any]:
    """The copy the consent sheet must show, verbatim from the provider."""
    return {
        "provider": provider.display_name,
        "kind": provider.kind,
        "destination": provider.destination,
        "retention": provider.retention,
        "transcript_policy": provider.transcript_policy,
        "metering": provider.metering,
    }


class VoiceLiveIssuance(BaseModel):
    """Everything one successful start hands the browser, exactly once."""

    session: VoiceLiveSession
    control_token: str
    ephemeral_credential: str
    ephemeral_expires_at: datetime | None = None


async def start_live_session(
    user_id: str,
    workspace_id: str,
    chat_session_id: str,
    consent: VoiceLiveConsent,
    project_id: str | None = None,
) -> VoiceLiveIssuance:
    """Mint one latched live session.

    Both credentials are returned exactly once and stored only as hashes (the
    control token) or not at all (the provider's ephemeral client secret,
    which the provider already scoped). Policy checks run before the provider
    is contacted, and a provider failure leaves no session row behind — a
    half-issued session is exactly the orphaned-mic state #2810 forbids.
    """
    provider = registered_provider()
    if provider is None:
        raise LiveUnavailable()
    if consent.provider != provider.name or not (
        consent.acknowledges_destination
        and consent.acknowledges_retention
        and consent.acknowledges_transcript_policy
        and consent.acknowledges_metering
    ):
        raise ConsentRequired()

    from services import conversation_sessions

    conversation_sessions.require_owned(user_id, chat_session_id, workspace_id=workspace_id)

    # Sweep any previous session for this chat before rejecting: after a
    # reload the client has lost the old live-session ID, so if nothing
    # terminal ever arrived the reservation would otherwise linger past its
    # idle timeout and TTL and block every restart with 409 forever.
    stale = _LIVE.get(_ACTIVE_BY_CHAT.get(chat_session_id, ""))
    if stale is not None:
        _sweep(stale)
    if chat_session_id in _ACTIVE_BY_CHAT:
        raise SessionAlreadyActive()

    # The consent sheet names the active Project (#2810). The scope binds only
    # if the session's owner can compose it — the same fail-closed refusal
    # `conversation_sessions.set_project_scope` gives (#2556) — so a live
    # session can never carry a Project its owner cannot see, and
    # "no cross-Project leakage" starts at issuance. An unauthorized Project
    # de-scopes the session to the chat session's Workspace scope instead of
    # failing the start; the route reports the effective scope so the client
    # never shows a binding that does not exist.
    bound_project: str | None = None
    if project_id and project_id.strip():
        from services import project_composition

        try:
            await project_composition.authorize_composition(
                user_id, workspace_id, project_id.strip()
            )
            bound_project = project_id.strip()
        except project_composition.ProjectCompositionDenied:
            bound_project = None

    try:
        ephemeral = await provider.create_ephemeral_session()
    except ProviderFailure:
        raise
    except Exception as exc:  # adapter contract violations fail closed
        raise ProviderFailure(f"provider adapter failed: {exc}") from exc

    token = _secrets.token_urlsafe(32)
    now = _now()
    ttl = int(_resolve_settings()["ttl"])
    session = VoiceLiveSession(
        live_session_id=str(_uuid.uuid4()),
        user_id=user_id,
        workspace_id=workspace_id,
        chat_session_id=chat_session_id,
        project_id=bound_project,
        provider_name=provider.name,
        credential_hash=_hash_token(token),
        created_at=now,
        expires_at=now + timedelta(seconds=ttl),
        last_event_at=now,
        status="connecting",
        consent=consent,
    )

    _LIVE[session.live_session_id] = session
    _ACTIVE_BY_CHAT[chat_session_id] = session.live_session_id
    return VoiceLiveIssuance(
        session=session,
        control_token=token,
        ephemeral_credential=ephemeral.credential,
        ephemeral_expires_at=ephemeral.expires_at,
    )


def _get_owned(user_id: str, live_session_id: str) -> VoiceLiveSession:
    session = _LIVE.get(live_session_id) or _ARCHIVE.get(live_session_id)
    if session is None or session.user_id != user_id:
        raise SessionNotFound()
    return session


def _release(session: VoiceLiveSession, *, reason: str, status: str) -> None:
    session.status = status  # type: ignore[assignment]
    session.end_reason = reason
    session.credential_hash = None
    _LIVE.pop(session.live_session_id, None)
    if _ACTIVE_BY_CHAT.get(session.chat_session_id) == session.live_session_id:
        _ACTIVE_BY_CHAT.pop(session.chat_session_id, None)
    _ARCHIVE[session.live_session_id] = session
    while len(_ARCHIVE) > _ARCHIVE_LIMIT:
        _ARCHIVE.pop(next(iter(_ARCHIVE)))


def _sweep(session: VoiceLiveSession) -> None:
    """Expire an untouched or over-TTL session in place.

    Checked on every access: an expired credential must answer 410 the next
    time it is presented, without waiting for a sweeper task that a crashed
    worker would strand — an expired credential that still validates is the
    orphaned-mic state #2810 forbids.
    """
    if session.status in ("ended", "expired"):
        return
    now = _now()
    idle = int(_resolve_settings()["idle"])
    if now >= session.expires_at or now >= session.last_event_at + timedelta(seconds=idle):
        _release(
            session,
            reason="expired" if now >= session.expires_at else "idle_timeout",
            status="expired",
        )


def get_live_session(user_id: str, live_session_id: str) -> VoiceLiveSession:
    session = _get_owned(user_id, live_session_id)
    _sweep(session)
    return session


def apply_event(
    user_id: str,
    live_session_id: str,
    kind: str,
    payload: dict[str, Any] | None = None,
) -> VoiceLiveSession:
    """Record one control-plane event; returns the updated session.

    Terminal kinds (`hidden`, `disconnected`, `ended`) release the session —
    stopping when the tab hides is the default (#2810), so "End" from a
    background sheet can never race a credential that is still valid.
    """
    session = _get_owned(user_id, live_session_id)
    _sweep(session)
    if session.status in ("ended", "expired"):
        raise SessionExpired()
    if kind not in EVENT_KINDS:
        raise UnknownEventKind()
    if kind in TERMINAL_EVENT_KINDS:
        _release(session, reason=kind, status="ended")
        return session

    payload = dict(payload or {})
    now = _now()
    _apply_status(session, kind, payload)
    session.last_event_at = now
    payload["at"] = now.isoformat()
    payload["kind"] = kind
    session.events = [*session.events, payload][-200:]
    return session


def _apply_status(session: VoiceLiveSession, kind: str, payload: dict[str, Any]) -> None:
    """Validate the payload and fold the control-plate state for one event."""
    if kind in ("listening", "speaking", "resumed"):
        session.status = "active"
    elif kind == "muted":
        session.status = "paused"
        # Mute is the audio, not the visualizer (#2810): the row records that
        # outgoing capture is disabled, and the client must have disabled the
        # track before reporting it.
        payload.setdefault("outgoing_audio", "disabled")
    elif kind in ("first_audio", "interrupted"):
        _require_metric(payload, "latency_ms")
    elif kind == "turn_committed":
        run_id = payload.get("run_id")
        if not isinstance(run_id, str) or not run_id.strip():
            raise UnknownEventKind("turn_committed requires the canonical run_id")
        payload["run_id"] = run_id.strip()
    elif kind == "turn_failed":
        payload.setdefault("outcome", "failed")
    elif kind == "provider_usage":
        _require_metric(payload, "value_seconds")


def _require_metric(payload: dict[str, Any], field: str) -> None:
    value = payload.get(field)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
        raise UnknownEventKind(f"{field} must be a non-negative number")


def end_live_session(user_id: str, live_session_id: str) -> VoiceLiveSession:
    """Release tracks/transport/credential; idempotent on already-ended rows.

    An unknown identifier still raises `SessionNotFound` — idempotence is for
    a repeated End the client already saw accepted, not for guessing ids.
    """
    session = _get_owned(user_id, live_session_id)
    _sweep(session)
    if session.status in ("ended", "expired"):
        return session
    _release(session, reason="ended", status="ended")
    return session


def usage_report(user_id: str) -> dict[str, Any]:
    """Aggregate AC2 telemetry over this caller's retained sessions.

    Reports the raw counts and the latency *distributions*, not only
    averages (#2810: "Report paired scenarios … and failures, not only
    averages"): every list is per-session, so a walkthrough can pair the
    scenario with its numbers.
    """
    sessions = [s for s in (*_LIVE.values(), *_ARCHIVE.values()) if s.user_id == user_id]
    sessions.sort(key=lambda s: s.created_at)

    def _metric(kind: str, field: str) -> list[dict[str, Any]]:
        rows = []
        for s in sessions:
            for evt in s.events:
                if evt.get("kind") == kind and isinstance(evt.get(field), (int, float)):
                    row = {
                        "live_session_id": s.live_session_id,
                        "chat_session_id": s.chat_session_id,
                        "value": evt[field],
                    }
                    if kind == "interrupted":
                        # Never silently mix legacy reply-age samples with
                        # client playback-stop measurements (#2810 AC2).
                        row["measurement_boundary"] = evt.get("measurement_boundary", "unspecified")
                    rows.append(row)
        return rows

    first_audio = _metric("first_audio", "latency_ms")
    interruptions = _metric("interrupted", "latency_ms")
    provider_usage = _metric("provider_usage", "value_seconds")

    def _count(kind: str) -> int:
        return sum(1 for s in sessions for evt in s.events if evt.get("kind") == kind)

    failures = [
        {
            "live_session_id": s.live_session_id,
            "end_reason": s.end_reason,
            "status": s.status,
            "created_at": s.created_at.isoformat(),
        }
        for s in sessions
        if s.end_reason not in (None, "ended")
    ]
    return {
        "sessions": len(sessions),
        # This caller's latched sessions, not the deployment's (#2810): the
        # report is per-user evidence, and a deployment-wide count would leak
        # other users' session activity into it.
        "active": sum(1 for s in _LIVE.values() if s.user_id == user_id),
        "completed": _count("turn_committed"),
        "failed_turns": _count("turn_failed"),
        "placements": _count("placement"),
        "duplicate_actions": _count("duplicate_action"),
        "user_corrections": _count("user_correction"),
        "interruptions": _count("interrupted"),
        "first_audio_ms_by_session": first_audio,
        "interruption_latency_ms_by_session": interruptions,
        "provider_usage_seconds_by_session": provider_usage,
        "failures": failures,
    }


def reset_for_tests() -> None:
    _PROVIDERS.clear()
    _ACTIVE_BY_CHAT.clear()
    _LIVE.clear()
    _ARCHIVE.clear()


def credential_matches(live_session_id: str, presented: str) -> str | None:
    """The owning user id when `presented` is the session's control token.

    The control token issued at start authorizes the session-scoped routes
    as an alternative to the browser session — constant-time compare against
    the stored hash, and a released session matches nothing because the hash
    is gone. Returns `None` for any mismatch (wrong token, unknown id,
    released session) so a caller cannot distinguish which.
    """
    session = _LIVE.get(live_session_id)
    if session is None or session.credential_hash is None:
        return None
    from maistro.security.secret_equal import secret_equal

    if not secret_equal(_hash_token(presented), session.credential_hash):
        return None
    return session.user_id
