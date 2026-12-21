"""Trial and promotional entitlement policy contracts (#2715).

This module is the mechanism, never the values. Every commercial parameter —
trial duration, granted credits, elevated limits, the expiry window — lives in
an explicitly registered :class:`EntitlementPolicy` that must name the ratified
decision record it implements in ``source_decision``. There is no default
policy anywhere in this module: an owner decision (#2708) that never ratifies
values leaves this code dormant, because an unregistered ``policy_id``
allocates nothing. That is the structural form of "only after ratified
decisions": the Fleet cannot guess a trial term by shipping one.

**No parallel commercial authority.** The entitlement layer owns allocation,
expiry and lifecycle only, and deliberately reuses the two existing
authoritative commercial services:

- **Elevated limits** materialize as canonical :class:`QuotaBudget` rows
  (``budgets_for_grant``) for the Invocation-quota store (#1196) — the quota
  ledger keeps enforcing every admission; this module never checks a limit.
- **Credits** are denominated in microchips, the CoinLedger's unit
  (ADR-100826-c0e1). A grant records how many credits its policy promises;
  spend settlement and the authoritative balance stay with the coin ledger.
  No balance is tracked here, so no second ledger exists to drift.

**Authorization is independent of allocation.** ``authorize`` re-derives the
truth from immutable timestamps (``starts_at``/``expires_at``) and lifecycle
transitions (``superseded_by``), never from a sweeper having run: an expired
grant is denied at read time even if its stored state still says
``allocated``. Allocation records a promise; authorization is the only thing
that honors one.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from maistro.quota.invocation_quota import (
    QuotaBudget,
    QuotaUnit,
    require_amount,
    require_identifier,
)

#: What a policy grants. The kind decides the idempotency scope: a trial is
#: unique per subject forever (concurrent signup and retry collapse to one
#: grant); a promotional grant is idempotent on its server-supplied
#: ``allocation_key``, so distinct ratified campaigns may each grant once.
EntitlementKind = Literal["trial", "promotional"]

#: Allocation bookkeeping only. Authorization never trusts this field alone:
#: expiry is re-derived from ``expires_at`` at read time, and ``superseded`` /
#: ``cancelled`` record who ended the grant. These are commercial lifecycle
#: states, not execution states — Run/NodeRun/Attempt remains the only
#: execution lifecycle (#36).
EntitlementState = Literal["allocated", "expired", "superseded", "cancelled"]


class EntitlementEvidenceConflict(RuntimeError):
    """An entitlement identity was reused with different facts.

    Raised when an ``allocation_key`` already banked for one subject is
    presented for another, or when a registered policy is redefined — the
    same direction :class:`QuotaEvidenceConflict` takes for quota identity.
    """


@dataclass(frozen=True)
class ElevatedLimit:
    """One elevated ceiling a policy grants, in a canonical quota unit.

    The limit is absolute for the whole entitlement window; materialization
    into the quota ledger is ``budgets_for_grant``. A policy may carry at most
    one limit per unit — two budgets for the same unit on the same window
    would be an ambiguous grant, so it is refused at construction.
    """

    unit: QuotaUnit
    limit: int

    def __post_init__(self) -> None:
        """Refuse an unknown unit and a non-amount ceiling at construction."""
        if self.unit not in {"tokens", "micro_usd", "requests"}:
            raise ValueError("unknown quota unit")
        require_amount(self.limit, "limit")


@dataclass(frozen=True)
class EntitlementPolicy:
    """A ratified trial/promotional parameterization.

    Every field is a decision, not a default: constructing this class without
    an explicit ``source_decision`` reference is impossible, and an
    unregistered ``policy_id`` allocates nothing. ``duration`` must be
    positive; ``credits_microchips`` may legitimately be zero (a
    duration-only trial) because zero is a decision too.
    """

    policy_id: str
    kind: EntitlementKind
    term_seconds: int
    credits_microchips: int
    elevated_limits: tuple[ElevatedLimit, ...] = field(default_factory=tuple)
    source_decision: str = ""

    def __post_init__(self) -> None:
        """Refuse an unratified or incoherent decision before it can register."""
        require_identifier(self.policy_id, "policy_id")
        if self.kind not in {"trial", "promotional"}:
            raise ValueError("unknown entitlement kind")
        require_amount(self.term_seconds, "term_seconds")
        if self.term_seconds <= 0:
            raise ValueError("term_seconds must be positive")
        require_amount(self.credits_microchips, "credits_microchips")
        require_identifier(self.source_decision, "source_decision")
        units = [limit.unit for limit in self.elevated_limits]
        if len(units) != len(set(units)):
            raise ValueError("elevated limits must not repeat a quota unit")


@dataclass(frozen=True)
class EntitlementGrant:
    """One allocated entitlement: an immutable receipt of what was promised.

    ``starts_at``/``expires_at`` are integer epoch seconds and never change
    after allocation — authorization re-derives liveness from them. ``state``
    is bookkeeping that may lag reality; ``superseded_by`` names the paid
    plan (or other authority) that ended the grant.
    """

    grant_id: str
    subject_id: str
    policy_id: str
    kind: EntitlementKind
    state: EntitlementState
    allocation_key: str
    starts_at: int
    expires_at: int
    credits_microchips: int
    elevated_limits: tuple[ElevatedLimit, ...]
    source_decision: str
    superseded_by: str = ""
    decided_at: int = 0

    def __post_init__(self) -> None:
        """Refuse an unidentifiable or non-chronological grant receipt."""
        for name in ("grant_id", "subject_id", "policy_id", "allocation_key", "source_decision"):
            require_identifier(getattr(self, name), name)
        if self.kind not in {"trial", "promotional"}:
            raise ValueError("unknown entitlement kind")
        if self.state not in {"allocated", "expired", "superseded", "cancelled"}:
            raise ValueError("unknown entitlement state")
        require_amount(self.starts_at, "starts_at")
        require_amount(self.expires_at, "expires_at")
        require_amount(self.credits_microchips, "credits_microchips")
        if self.expires_at <= self.starts_at:
            raise ValueError("expires_at must be after starts_at")
        if self.superseded_by:
            require_identifier(self.superseded_by, "superseded_by")
        require_amount(self.decided_at, "decided_at")

    def live_at(self, now: int) -> bool:
        """True when this grant authorizes at ``now``, by its own facts alone.

        The stored ``state`` is deliberately not consulted beyond the
        terminal overrides: a sweeper that never ran cannot keep an expired
        grant alive, and a superseded or cancelled grant never revives.
        """
        if self.state in {"cancelled", "expired", "superseded"}:
            return False
        return self.starts_at <= now < self.expires_at


@dataclass(frozen=True)
class GrantReceipt:
    """The outcome of one allocation call.

    ``created=False`` means the caller's attempt hit the grant that already
    existed — a retried signup, a concurrent signup, or a replayed key — and
    the returned grant is the original, unchanged. Exactly one allocation
    ever reports ``created=True`` per trial subject.
    """

    grant: EntitlementGrant
    created: bool


@dataclass(frozen=True)
class EntitlementDecision:
    """What authorization currently honors for one subject.

    ``allowed`` is derived, not stored. ``credits_microchips`` is the sum of
    currently live grants' promised credits — a policy receipt for the caller,
    never a balance: settlement authority remains the coin ledger.
    """

    subject_id: str
    evaluated_at: int
    active_grants: tuple[EntitlementGrant, ...]
    reason: str = ""

    @property
    def allowed(self) -> bool:
        """True when at least one grant is live at ``evaluated_at``."""
        return bool(self.active_grants)

    @property
    def credits_microchips(self) -> int:
        """Total promised credits across live grants; settlement stays with the ledger."""
        return sum(grant.credits_microchips for grant in self.active_grants)


def budgets_for_grant(grant: EntitlementGrant) -> tuple[QuotaBudget, ...]:
    """Materialize a grant's elevated limits as canonical quota budgets.

    The composition root registers these with the Invocation-quota store, so
    the existing quota ledger — not this module — enforces every admission
    under the entitlement. ``budget_id`` is deterministic per
    ``grant_id``/unit, so re-registration is the quota store's own identity
    check, and ``coverage_ref`` carries the ratified decision the grant came
    from.
    """
    return tuple(
        QuotaBudget(
            budget_id=f"entitlement:{grant.grant_id}:{limit.unit}",
            unit=limit.unit,
            limit=limit.limit,
            period_start=grant.starts_at,
            period_end=grant.expires_at,
            coverage_ref=grant.source_decision,
            opening_spend=0,
            principal_id=grant.subject_id,
        )
        for limit in grant.elevated_limits
    )


def budgets_for_exchange(
    receipt: dict[str, object], *, period_start: int, period_end: int
) -> tuple[QuotaBudget, ...]:
    """Materialize a coin-ledger exchange receipt as canonical quota budgets
    (#2889 slice `credit-exchange-loop`, #3086).

    The settlement half of the self-expansion loop: the sats an agent paid at
    the shadow price bought `provider_credits` tokens on one (model, tier);
    those credits are enforceable only through the canonical quota ledger,
    never through a parallel mechanism — the same rule ``budgets_for_grant``
    follows for entitlements. The composition root registers the returned
    budget with the Invocation-quota store, so model calls debit what the
    exchange actually funded, and `principal_id` scopes the budget to the
    principal that paid — a sibling principal's calls do not spend another
    principal's credits. The canonical quota vocabulary scopes budgets by
    principal/provider/workspace/capability, not by model id, so the
    materialized budget enforces the principal's bought token budget across
    its calls; the per-tier record stays with the ledger's
    `get_provider_credits`.

    ``budget_id`` is deterministic per `charge_key` (the exchange's
    ledger-wide idempotency identity), so re-registration is the quota
    store's own identity check, and `coverage_ref` names that key. A receipt
    without a server-controlled `charge_key` is refused: an unkeyed exchange
    has no identity to name the budget it funds, and a caller that mints its
    own would defeat the store's re-registration check. A receipt that
    credits nothing is refused too — registering an empty budget would
    attest a purchase that never happened.
    """
    charge_key = receipt.get("charge_key")
    if not isinstance(charge_key, str) or not charge_key.strip():
        raise ValueError(
            "an exchange receipt without a server-controlled charge_key cannot "
            "name the quota budget it funds"
        )
    credits = receipt.get("provider_credits")
    if not isinstance(credits, int) or isinstance(credits, bool) or credits <= 0:
        raise ValueError("an exchange receipt that credits nothing funds no budget")
    principal_id = receipt.get("principal_id")
    if not isinstance(principal_id, str) or not principal_id.strip():
        raise ValueError("an exchange receipt must name the principal that paid")
    return (
        QuotaBudget(
            budget_id=f"exchange:{charge_key}:tokens",
            unit="tokens",
            limit=credits,
            period_start=period_start,
            period_end=period_end,
            coverage_ref=charge_key,
            opening_spend=0,
            principal_id=principal_id,
        ),
    )
