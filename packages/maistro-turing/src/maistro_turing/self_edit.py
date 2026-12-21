"""Turing's self-edit expansion of the same root Agent (M4 #783).

Turing is an optional extension of the #804 persistent Workspace Agent —
not a replacement Agent and not a second orchestrator. When installed, it
expands what the *same* envelope may self-edit: more graph mutation depth per
edit and additional explicitly-editable prompt sections, reflecting Turing's
expanded reflection, self-modeling, planning depth and self-modification
(#27/#451).

What installation can never do, by construction:

* **no second authority** — the expansion binds the caller's existing
  ``GraphEditor``/``SelfEditGate`` instances, reconfigured in place to the
  expanded envelope and depth bound: same objects, activated expansion. It
  composes over #804's Goal/reconciliation substrate and the canonical
  ``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine; it creates no Goal
  store, no reconciler, no Run system, no event bus, no Persona, no memory
  authority and no promotion path.
* **no implicit authorization** — additional capability bindings enter only
  through the explicit ``additional_authorized_binding_ids`` argument a
  human operator supplies at install time.
* **no gate removal** — the Persona-confirmation and Warden-scan gates live
  in ``maistro.agents.self_edit``'s per-request checks and remain in force
  for the expanded envelope; ``PERSONA`` stays un-openable as an envelope
  domain in every tier.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum

from maistro.agents.self_edit import BASE_DOMAINS, SelfEditEnvelope, SelfEditGate
from maistro.graph.editing import GraphEditor


def _require_aware(value: datetime, what: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{what} must be timezone-aware, got a naive datetime")


class TuringCapability(StrEnum):
    """What installing Turing adds to the same root Agent's cognition.

    These describe expanded *depth of self-modification*, never new
    authorities: every capability maps onto edits the canonical boundaries
    already accept.
    """

    COGNITIVE_PERSISTENCE = "cognitive_persistence"
    ENDOGENOUS_INITIATIVE = "endogenous_initiative"
    REFLECTION = "reflection"
    SELF_MODELING = "self_modeling"
    PLANNING_DEPTH = "planning_depth"
    SELF_MODIFICATION_EXPANSION = "self_modification_expansion"


#: The expanded bound for graph edits per request. Deliberately a constant,
#: not caller-tunable here: raising it further is a deliberate envelope
#: decision, not a Turing default someone forgets about.
TURING_MAX_GRAPH_OPS = 32


#: The audit-facing meaning of each capability. ``capability_notes`` turns an
#: install's capability set into the record an operator or auditor reads, so
#: an install can always say what was switched on and why it exists — the
#: enum is a closed vocabulary, and every member is named here exactly once.
_CAPABILITY_NOTES: dict[TuringCapability, str] = {
    TuringCapability.COGNITIVE_PERSISTENCE: (
        "the agent's control loop persists across sessions through the #804 "
        "reconciliation substrate"
    ),
    TuringCapability.ENDOGENOUS_INITIATIVE: (
        "self-initiated wakes stay inside the canonical Goal wake/wakeup "
        "mechanics; no second scheduler is created"
    ),
    TuringCapability.REFLECTION: (
        "post-outcome reflection writes through the canonical memory bridge, clamped to tier bounds"
    ),
    TuringCapability.SELF_MODELING: (
        "self-model facets are maintained in maistro_turing.self_model over the same episodic store"
    ),
    TuringCapability.PLANNING_DEPTH: (
        "planning decisions may use deeper horizons when policies ask the #805 decide-half for them"
    ),
    TuringCapability.SELF_MODIFICATION_EXPANSION: (
        "the expanded self-edit envelope: deeper bounded graph edits and "
        "operator-declared extra prompt sections"
    ),
}


def capability_notes(
    capabilities: frozenset[TuringCapability],
) -> dict[str, str]:
    """The audit-facing meaning of each enabled capability, keyed by value."""
    unknown = sorted(cap.value for cap in capabilities if cap not in _CAPABILITY_NOTES)
    if unknown:
        raise ValueError(f"unknown Turing capability: {', '.join(unknown)}")
    return {
        cap.value: _CAPABILITY_NOTES[cap] for cap in sorted(capabilities, key=lambda c: c.value)
    }


@dataclass(frozen=True)
class TuringSelfEditUninstall:
    """The record of one operator reversal of a Turing self-edit expansion.

    Reversibility is part of the Turing envelope (#27 slice
    ``turing-activation-budget-sandbox-controls``): what an install switched
    on, an operator can switch off — recorded with the same discipline as the
    install itself (who, why, when). The record carries the install it
    reverted, so an auditor can read the closed capability set without
    reconstructing it.
    """

    install: TuringSelfEditInstall
    uninstalled_by: str
    reason: str
    uninstalled_at: datetime

    def __post_init__(self) -> None:
        # Audit timestamps are unambiguous: the same discipline the activation
        # envelope applies to every datetime it records. A naive timestamp
        # cannot round-trip its instant across timezones.
        _require_aware(self.uninstalled_at, "uninstalled_at")


@dataclass(frozen=True)
class TuringSelfEditInstall:
    """The record of one Turing self-edit installation.

    Keeps the exact base envelope, the capabilities enabled, and the
    canonical boundaries the expansion binds to — the *same* instances the
    Workspace Agent already uses, so consumers can assert
    ``install.graph_editor is workspace_editor`` rather than trusting a claim.
    """

    base: SelfEditEnvelope
    expanded: SelfEditEnvelope
    capabilities: frozenset[TuringCapability]
    #: The audit-facing meaning of each enabled capability (from
    #: :func:`capability_notes`), so the install record can be read without
    #: this module open.
    notes: dict[str, str]
    #: The canonical GraphEditor already owned by the #804 root Agent —
    #: the same instance, reconfigured in place to the expanded depth bound;
    #: never a second editor.
    graph_editor: GraphEditor
    #: The canonical SelfEditGate over the expanded envelope — same gate
    #: object identity the base wiring used, reconfigured in place so the
    #: expanded sections and operator grants are live on it.
    gate: SelfEditGate

    def __post_init__(self) -> None:
        if not self.capabilities:
            raise ValueError("a Turing install with no capabilities is not an install")

    # --- reversibility ------------------------------------------------------

    def uninstall(
        self,
        *,
        uninstalled_by: str,
        reason: str,
        at: datetime | None = None,
    ) -> TuringSelfEditUninstall:
        """Restore the base envelope on the *same* gate instance; record it.

        The operator's reversal of the expansion: the gate this install
        reconfigured is reconfigured back to the base envelope — same object,
        so every self-edit request the root Agent routes through it is
        evaluated against the base policy again. Expanded prompt sections and
        operator-granted additional bindings are refused from here on, and
        the Persona-confirmation and Warden-scan gates were never touched to
        begin with.

        Recorded like the install: an uninstall without operator facts is not
        constructed. Idempotent at the policy level — uninstalling an already
        uninstalled install re-configures the same base envelope and returns
        a fresh record.

        Known residual, by canonical ruling: the graph editor's expanded
        *depth bound* is not lowered here. ``GraphEditor.expand_operation_bound``
        can only ever raise a bound — an install must never silently tighten
        what the wiring granted — and this module honors that ruling rather
        than reaching into editor internals. A strict reversal rewires a
        fresh editor at the base bound; the gate-level policy reversal here
        is complete regardless, because the base envelope's own checks are
        what decide which self-edits pass at all.
        """
        operator = uninstalled_by.strip()
        why = reason.strip()
        if not operator or not why:
            raise ValueError("an uninstall must name the reversing operator and the reason")
        moment = at if at is not None else datetime.now(UTC)
        self.gate.configure(self.base)
        return TuringSelfEditUninstall(
            install=self,
            uninstalled_by=operator,
            reason=why,
            uninstalled_at=moment,
        )


def uninstall_turing_self_edit(
    install: TuringSelfEditInstall,
    *,
    uninstalled_by: str,
    reason: str,
    at: datetime | None = None,
) -> TuringSelfEditUninstall:
    """Record the operator's reversal of a Turing self-edit expansion.

    The module-level counterpart of :func:`install_turing_self_edit`, for the
    surfaces that hold an install record rather than the install object's
    internals. The reversal itself — restoring the base envelope on the same
    gate instance — is the install's :meth:`TuringSelfEditInstall.uninstall`;
    this wrapper adds no policy of its own and refuses nothing the method
    would not.
    """
    return install.uninstall(uninstalled_by=uninstalled_by, reason=reason, at=at)


def install_turing_self_edit(
    base: SelfEditEnvelope,
    *,
    capabilities: frozenset[TuringCapability],
    graph_editor: GraphEditor,
    gate: SelfEditGate,
    expanded_prompt_sections: frozenset[str] = frozenset(),
    additional_authorized_binding_ids: frozenset[str] = frozenset(),
    max_graph_ops: int = TURING_MAX_GRAPH_OPS,
) -> TuringSelfEditInstall:
    """Expand the base envelope for the same root Agent; add no authority.

    ``expanded_prompt_sections`` and ``additional_authorized_binding_ids``
    are explicit operator inputs, not side effects of installing Turing:
    Turing cannot discover prompt sections or bindings on its own.

    The ``graph_editor`` and ``gate`` are the boundaries the root Agent
    already holds; this install reconfigures *those same instances* — gate
    to the expanded envelope, editor to the expanded depth bound — so the
    expansion is active where the root Agent actually goes, not only on a
    copy nobody uses. No second gate or editor is created.
    """
    expanded = SelfEditEnvelope(
        domains=BASE_DOMAINS,
        editable_prompt_sections=base.editable_prompt_sections
        | frozenset(expanded_prompt_sections),
        authorized_binding_ids=base.authorized_binding_ids,
        memory_retrieval_strategies=base.memory_retrieval_strategies,
        max_graph_ops=max_graph_ops,
        additional_authorized_binding_ids=frozenset(additional_authorized_binding_ids),
    )
    if expanded.max_graph_ops > base.max_graph_ops and (
        TuringCapability.SELF_MODIFICATION_EXPANSION not in capabilities
    ):
        raise ValueError(
            "raising the graph-edit depth bound requires the "
            "SELF_MODIFICATION_EXPANSION capability: self-modification may not "
            "silently deepen while remaining observational"
        )
    # Activate the expansion on the very instances the root Agent already
    # uses. Skipping this would leave ``install.gate`` refusing the expanded
    # prompt sections and operator-granted bindings, and the editor holding
    # the base operation limit — an expansion that exists only on paper.
    gate.configure(expanded)
    graph_editor.expand_operation_bound(expanded.max_graph_ops)
    return TuringSelfEditInstall(
        base=base,
        expanded=expanded,
        capabilities=frozenset(capabilities),
        notes=capability_notes(frozenset(capabilities)),
        graph_editor=graph_editor,
        gate=gate,
    )


__all__ = [
    "TURING_MAX_GRAPH_OPS",
    "TuringCapability",
    "TuringSelfEditInstall",
    "TuringSelfEditUninstall",
    "capability_notes",
    "install_turing_self_edit",
    "uninstall_turing_self_edit",
]
