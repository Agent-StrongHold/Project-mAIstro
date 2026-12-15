"""Server-computed display tier for actions awaiting (or not needing) a human (D4).

One place decides the tier a row shows — *acts alone*, *needs approval*, or
*urgent* — from canonical inputs only:

- the capability policy verdict (:class:`maistro.policy.types.PolicyVerdict`
  decision and ``approval_window_seconds``), or the canonical fact that an
  owner is already blocked on a human (a HITL pause, a pending approval);
- the host-owned tool reversibility label (``maistro.tools.reversibility``);
- canonical deadlines (a persisted HITL deadline, a durable approval's
  ``expires_at``, or the end of a verdict's approval window).

The tier is a read-only projection. Nothing an agent writes can set it: no
payload field named ``tier`` is read, and reversibility is resolved from the
host tool registry by name rather than from a label riding in a request body.
Every result carries the inputs that produced it so the UI can show
"why this tier" without inferring anything client-side.

Reversibility conflict. ``maistro.tools.reversibility.default_for_external``
classifies an undeclared external effect as IRREVERSIBLE, while
``maistro.extensions.tool_skill.contracts`` maps the ``external-side-effect``
effect class to REVERSIBLE as a policy *floor*. For display we take the
stricter of the two (IRREVERSIBLE): a tier that says "acts alone" is a promise
the effect can be undone, and an outbound call to a system we do not own has
no host-verified compensator. Over-stating risk costs a click; under-stating
it hides an effect the user cannot take back.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from maistro.policy.types import Decision
from maistro.tools.reversibility import ToolReversibility, default_for_external

ACTS_ALONE = "acts_alone"
NEEDS_APPROVAL = "needs_approval"
URGENT = "urgent"
DISPLAY_TIERS: tuple[str, ...] = (ACTS_ALONE, NEEDS_APPROVAL, URGENT)

#: Default window before a canonical deadline in which a pending approval is urgent.
DEFAULT_URGENT_THRESHOLD = timedelta(hours=1)
URGENT_THRESHOLD_ENV = "HIVE_TIER_URGENT_THRESHOLD_SECONDS"

#: Effect classes (extension manifest vocabulary) that reach outside the host.
_EXTERNAL_EFFECTS = frozenset({"external-side-effect", "external"})

_REVERSIBILITY_RANK: dict[ToolReversibility, int] = {
    ToolReversibility.INTERNAL: 0,
    ToolReversibility.REVERSIBLE: 1,
    ToolReversibility.IRREVERSIBLE: 2,
}


class DecisionSource(StrEnum):
    """Which canonical owner supplied the policy decision."""

    POLICY_VERDICT = "policy_verdict"
    HITL_PAUSE = "hitl_pause"
    PENDING_APPROVAL = "pending_approval"
    PENDING_PROPOSAL = "pending_proposal"


def urgent_threshold() -> timedelta:
    """Configured urgency threshold; malformed or non-positive values use the default."""
    raw = os.environ.get(URGENT_THRESHOLD_ENV, "").strip()
    if not raw:
        return DEFAULT_URGENT_THRESHOLD
    try:
        seconds = int(raw)
    except ValueError:
        return DEFAULT_URGENT_THRESHOLD
    return timedelta(seconds=seconds) if seconds > 0 else DEFAULT_URGENT_THRESHOLD


def stricter_reversibility(*labels: ToolReversibility | None) -> ToolReversibility | None:
    """The harder-to-undo of the known labels, or None when none is known."""
    known = [label for label in labels if label is not None]
    if not known:
        return None
    return max(known, key=_REVERSIBILITY_RANK.__getitem__)


def resolve_reversibility(
    label: str | ToolReversibility | None,
    *,
    effect_class: str | None = None,
) -> ToolReversibility | None:
    """Normalize a host label, applying the stricter external-effect default.

    An unknown label resolves to None (unknown), never to a lower tier.
    """
    parsed: ToolReversibility | None
    try:
        parsed = ToolReversibility(str(label)) if label is not None else None
    except ValueError:
        parsed = None
    external = (
        default_for_external()
        if effect_class is not None and effect_class in _EXTERNAL_EFFECTS
        else None
    )
    return stricter_reversibility(parsed, external)


def _deadline_from_window(
    window_seconds: int | None, window_started_at: datetime | None
) -> datetime | None:
    if window_seconds is None or window_started_at is None:
        return None
    return window_started_at + timedelta(seconds=int(window_seconds))


def compute_display_tier(
    *,
    decision: Decision | str,
    decision_source: DecisionSource | str,
    now: datetime,
    reversibility: ToolReversibility | None = None,
    reversibility_source: str | None = None,
    deadline: datetime | None = None,
    deadline_source: str | None = None,
    approval_window_seconds: int | None = None,
    window_started_at: datetime | None = None,
    threshold: timedelta | None = None,
) -> dict[str, Any] | None:
    """The display tier plus the inputs that produced it, or None when DENY.

    - ``acts_alone``: the verdict allows without approval and the effect is
      INTERNAL or REVERSIBLE.
    - ``urgent``: approval is required and a canonical deadline (or the end of
      the verdict's approval window) is still ahead but within ``threshold``.
    - ``needs_approval``: approval is required otherwise, and also an allowed
      effect that is IRREVERSIBLE or of unknown reversibility (the stricter
      display: the row is never shown as safe to act alone without evidence).

    A denied action has no display tier: nothing will run and nothing waits.
    """
    decision = Decision(str(decision))
    if decision is Decision.DENY:
        return None
    limit = threshold if threshold is not None else urgent_threshold()
    window_end = _deadline_from_window(approval_window_seconds, window_started_at)
    effective_deadline = deadline
    effective_deadline_source = deadline_source if deadline is not None else None
    if window_end is not None and (effective_deadline is None or window_end < effective_deadline):
        effective_deadline = window_end
        effective_deadline_source = "approval_window"
    reasons: list[str] = []
    if decision is Decision.ALLOW:
        if reversibility in (ToolReversibility.INTERNAL, ToolReversibility.REVERSIBLE):
            tier = ACTS_ALONE
            reasons.append(f"Policy allows without approval and the effect is {reversibility}.")
        else:
            tier = NEEDS_APPROVAL
            described = reversibility.value if reversibility is not None else "of unknown"
            reasons.append(
                f"Policy allows, but the effect is {described} reversibility, so it is "
                "not shown as acting alone."
            )
    else:
        reasons.append(f"Approval is required ({decision_source}).")
        if effective_deadline is not None and now < effective_deadline <= now + limit:
            tier = URGENT
            reasons.append(
                f"{effective_deadline_source or 'deadline'} ends at "
                f"{effective_deadline.isoformat()}, within {int(limit.total_seconds())}s."
            )
        else:
            tier = NEEDS_APPROVAL
            if effective_deadline is None:
                reasons.append("No canonical deadline.")
            elif effective_deadline <= now:
                reasons.append(f"Deadline passed at {effective_deadline.isoformat()}.")
            else:
                reasons.append(
                    f"Deadline {effective_deadline.isoformat()} is beyond the "
                    f"{int(limit.total_seconds())}s urgency threshold."
                )
    return {
        "tier": tier,
        "inputs": {
            "policy_decision": decision.value,
            "decision_source": str(decision_source),
            "reversibility": reversibility.value if reversibility is not None else None,
            "reversibility_source": reversibility_source if reversibility is not None else None,
            "deadline": effective_deadline.isoformat() if effective_deadline else None,
            "deadline_source": effective_deadline_source,
            "approval_window_seconds": approval_window_seconds,
            "urgent_threshold_seconds": int(limit.total_seconds()),
        },
        "reasons": reasons,
    }


# --- Attention ---------------------------------------------------------------

#: Attention sources whose canonical owner is blocked on a human decision.
_HUMAN_DECISION_SOURCES: dict[str, DecisionSource] = {
    "hitl_node_run": DecisionSource.HITL_PAUSE,
    "optimizer_proposal": DecisionSource.PENDING_PROPOSAL,
    "evolve_pack_promotion": DecisionSource.PENDING_PROPOSAL,
}


def attention_display_tier(
    source_kind: str,
    evidence: Mapping[str, Any],
    deadline: datetime | None,
    *,
    now: datetime,
    threshold: timedelta | None = None,
) -> dict[str, Any] | None:
    """Tier for one Attention item, or None when the item is not an action.

    Failed Runs, messages, and discoveries carry no policy decision, so they
    get no tier rather than an invented one. A stacked dependent-Run decision
    has a tier only while a member decision is pending.
    """
    source: DecisionSource | None = _HUMAN_DECISION_SOURCES.get(source_kind)
    if source_kind == "stacked_run_decision" and evidence.get("pending_count"):
        source = DecisionSource.HITL_PAUSE
    if source is None:
        return None
    return compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source=source,
        now=now,
        deadline=deadline,
        deadline_source="hitl_deadline" if deadline is not None else None,
        threshold=threshold,
    )


def tier_counts(tiers: Iterable[Mapping[str, Any] | None]) -> dict[str, int]:
    """Count of each display tier (omitting zero and untiered items)."""
    counts = Counter(str(t["tier"]) for t in tiers if t)
    return {name: counts[name] for name in DISPLAY_TIERS if counts[name]}


# --- Capability approval inbox -------------------------------------------------


def _host_tool_reversibility(action: str, params: Mapping[str, Any]) -> ToolReversibility | None:
    """Reversibility of a governed tool call, resolved from the host registry.

    Only ``invoke:`` approvals are built by the host governed-invocation seam;
    for any other action the request body is caller-shaped, so no label is
    read from it. Even for ``invoke:``, the label is looked up by tool name in
    the host registry rather than trusted from the payload.
    """
    if not action.startswith("invoke:"):
        return None
    request = params.get("request")
    if not isinstance(request, Mapping):
        return None
    name = request.get("_tool_name")
    if not isinstance(name, str) or not name:
        return None
    try:
        from services.governed_tools import hive_tool_reversibility

        return hive_tool_reversibility(name)
    except Exception:
        # Unregistered tool or registry unavailable: unknown, never downgraded.
        return None


def approval_display_tier(
    req: Any,
    *,
    now: datetime,
    expires_at: datetime | None = None,
    threshold: timedelta | None = None,
) -> dict[str, Any] | None:
    """Tier for one pending capability approval (approval is required by definition)."""
    params = req.params if isinstance(getattr(req, "params", None), Mapping) else {}
    reversibility = _host_tool_reversibility(str(getattr(req, "action", "")), params)
    return compute_display_tier(
        decision=Decision.REQUIRE_APPROVAL,
        decision_source=DecisionSource.PENDING_APPROVAL,
        now=now,
        reversibility=reversibility,
        reversibility_source="host_tool_registry" if reversibility is not None else None,
        deadline=expires_at,
        deadline_source="approval_expires_at" if expires_at is not None else None,
        threshold=threshold,
    )
