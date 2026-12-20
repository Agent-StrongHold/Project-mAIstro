"""Security subsystem type definitions.

Ported from Stronghold types/security.py and types/auth.py. ``AuditEntry`` is
imported from the canonical persisted security types module so Sentinel and
both durable audit stores exchange the same record shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol, runtime_checkable

from maistro.types.security import AuditEntry as AuditEntry
from maistro.types.security import Violation as Violation


class IdentityKind(StrEnum):
    USER = "user"
    SYSTEM = "system"
    SERVICE_ACCOUNT = "service_account"
    INTERACTIVE_AGENT = "interactive_agent"


@dataclass
class AuthContext:
    user_id: str = ""
    username: str = ""
    roles: frozenset[str] = field(default_factory=frozenset)
    # Soft scope carried with the authenticated principal. These are optional
    # for legacy callers, but scoped prompt reads never use an absent value.
    org_id: str = ""
    team_id: str = ""
    project_id: str = ""
    kind: IdentityKind = IdentityKind.USER
    auth_method: str = ""
    on_behalf_of: str = ""
    # A delegated invocation carries the host-authorized subset separately
    # from the owner's roles. ``None`` means this is not a delegated call.
    delegated_actions: frozenset[str] | None = None
    # The host grant reference the delegated envelope was issued from. It is
    # recorded on the call audit so a delegated action names the decision it
    # rests on, not just the principal it runs as.
    delegation_grant_ref: str = ""
    # The expiry the host stamped on the delegation decision. Carried so
    # authority is re-checked on every tool call, not only when the
    # delegation begins: a grant that lapses mid-run must stop authorizing.
    # ``None`` means this is not a delegated call (or the host set no expiry).
    delegation_expires_at: datetime | None = None

    def can_use_tool(self, tool_name: str, permission_table: PermissionTable) -> bool:
        """Fail-closed permission lookup (ADR-072726-0d6b, implemented for #1165).

        An absent entry DENIES: absence of an explicit permission decision must
        not grant tool authority, so an omitted or empty deployment table can
        never authorize every tool. The permissive compatibility mode (allow on
        miss) is not reachable through this primitive -- it exists only as an
        explicit ``Sentinel(allow_on_miss=True)`` construction, intended for
        non-production/test/demo wiring, and no configuration surface arms it.
        """
        if self.delegated_actions is not None and tool_name not in self.delegated_actions:
            return False
        allowed_roles = permission_table.get(tool_name)
        if allowed_roles is None:
            return False
        return bool(self.roles & allowed_roles)


SYSTEM_AUTH = AuthContext(
    user_id="system",
    username="system",
    roles=frozenset({"admin", "user"}),
    kind=IdentityKind.SYSTEM,
    auth_method="system",
)

#: The identity a request that carried none is evaluated as (#1165 review).
#:
#: Role-less, so a fail-closed permission table denies it every tool: an
#: absent identity is not a grant. The Agent tool seam denies ``auth=None``
#: outright, so routing an identity-free turn as this principal lets the
#: operator's table decide instead. ``user_id`` stays empty on purpose -- the strike paths key on
#: it and skip when it is empty, exactly as they did for ``auth=None``, and
#: `Container.route_request` refuses to arm strike tracking without a real
#: identity in the first place.
ANONYMOUS_AUTH = AuthContext(username="anonymous", auth_method="anonymous")

PermissionTable = dict[str, frozenset[str]]


@dataclass
class WardenVerdict:
    """Outcome of a Warden scan.

    ``blocked`` is a severity tier, not a duplicate of ``not clean``: it is
    True whenever any reject-pattern flag hits (detector sets it; heuristic/
    semantic/LLM layers never do -- those return ``blocked=False`` even
    though they are also non-clean). ``blocked=True`` therefore implies
    ``clean=False``, never the reverse. Consumers choose the threshold their
    boundary warrants: the Gate refuses user input on ANY non-clean verdict
    (strictest boundary), while dag-shape evaluation now also hard-blocks a
    proposed DAG on ANY non-clean verdict (a single-pattern injection is not
    "fine" for a DAG that will run unattended). Both behaviors are asserted
    by tests -- do not repurpose the field without updating both consumers.
    """

    clean: bool = True
    blocked: bool = False
    flags: tuple[str, ...] = ()
    confidence: float = 0.0
    reasoning_trace: str | None = None


@dataclass(frozen=True)
class SequenceFinding:
    """One aggregate finding over a tool-result window (epic #906, #2985).

    ``view`` names the reading of the window the canonical detector was handed
    (``joined``, ``spaced`` or ``compact``); ``source`` is the shipped detector
    that produced it (``warden`` or ``pii``); ``flag`` is that detector's own
    flag description or PII type -- the sequence scanner mints none. ``blocked``
    mirrors :class:`WardenVerdict.blocked`: only a Warden reject-pattern hit sets
    it. ``contributing`` indexes the scanned fragments (in window order) whose
    text the finding touches; a Warden finding carries no offsets, so it names
    every fragment it was shown.
    """

    view: str
    source: str
    flag: str
    confidence: float
    blocked: bool = False
    contributing: tuple[int, ...] = ()


@dataclass(frozen=True)
class SequenceVerdict:
    """Outcome of one sequence scan: what the canonical detectors saw in aggregate.

    It records verdicts and fragment indexes only -- never content -- for the
    same reason ``AuditEntry`` bars scanned text: a finding must not become a
    second copy of the secret it reports. ``policy_version`` is the canonical
    Warden mechanism version, because every finding is produced by it or by the
    canonical PII scanner; the sequence layer is a reading of the window, not a
    second policy.
    """

    clean: bool = True
    blocked: bool = False
    findings: tuple[SequenceFinding, ...] = ()
    fragment_count: int = 0
    scanned_bytes: int = 0
    truncated: bool = False
    policy_version: str = ""


@dataclass
class SentinelVerdict:
    allowed: bool = True
    repaired: bool = False
    repaired_data: dict[str, Any] | None = None
    violations: tuple[Violation, ...] = ()


@dataclass
class ClarifyingQuestion:
    question: str
    options: tuple[str, ...] = ()
    allow_freetext: bool = True


@dataclass
class GateResult:
    sanitized_text: str = ""
    warden_verdict: WardenVerdict | None = None
    blocked: bool = False
    block_reason: str = ""
    strike_number: int = 0
    scrutiny_level: str = "normal"
    locked_until: str = ""
    account_disabled: bool = False
    clarifying_questions: tuple[ClarifyingQuestion, ...] = ()
    # Observe-only aggregate verdict over the caller's tool-result window. Set
    # only when the Sentinel was built with a sequence scanner; it never
    # changes ``blocked`` or the sanitized text (epic #906, #2985).
    sequence_verdict: SequenceVerdict | None = None


@dataclass
class RateLimitConfig:
    requests_per_minute: int = 60
    burst_limit: int = 10
    enabled: bool = True


@runtime_checkable
class AuditLog(Protocol):
    async def log(self, entry: AuditEntry) -> None: ...


@runtime_checkable
class LLMClient(Protocol):
    async def complete(
        self,
        messages: list[dict[str, str]],
        model: str,
    ) -> dict[str, Any]: ...
