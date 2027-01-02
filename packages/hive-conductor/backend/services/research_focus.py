"""Agent-composed Focus for the Research Lab (#3098).

**Focus** is the Research Lab's name for the adaptive rail slot the Agent
composes under the fixed/adaptive worksurface contract (#2806, #2555): the
most relevant *compatible* widget for the current exchange — or, when no
compatible widget improves it, the existing expanded chat, which keeps its
session and draft. The user's pinned (locked) widgets remain theirs; the
Agent composes only Focus.

What this module adds is a **policy** over the two authorities that already
exist, not a third one:

- *Which widget is compatible with an exchange* is derived from the hosted
  module registry (`services.composition_modules`), never hardcoded to module
  ids: a widget is Focus-compatible with an intent when it binds the
  capability's canonical resource type and declares the capability's config
  key as an array in its closed config schema. The Run ids therefore land in
  a typed field that has nowhere to hide a URL, an endpoint or an operation,
  and a Research Lab widget shipped later (#3100) becomes Focus-compatible by
  declaring that contract — no edit here.
- *How a widget reaches the screen* is the one layout service every other
  composition door uses: `services.home_layouts.place_adaptive_scope`, under
  the caller's already-resolved `CompositionScope`. Locked and fixed panels
  are refused (`PinnedRegionWriteError`), a panel with unsaved edits is never
  displaced (`DirtyRegionConflictError`), and a full rail answers with the
  explicit choices (`AdaptiveSlotsFullError`) so the caller can offer a
  switch instead of discarding anything.

Focus is presentation. Resolving or applying it never creates a Run, never
changes the turn's context scope and never triggers an external effect: the
intent carries no Workspace, Project or view identity (it is `extra="forbid"`),
the scope is always the caller's, and the only write is the layout row.

Chat fallback is a *decision*, not a layout write: `apply_focus` returns the
unchanged record so the host expands the chat it already holds — session,
draft and scroll position intact — rather than composing a chat widget that
would be a second copy of the conversation.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from services import composition_modules, home_layouts
from services.composition_modules import ModuleSpec
from services.home_layouts import AdaptivePlaceOutcome, CompositionScope, HomeLayoutRecord

FocusIntentKind = Literal["compare_runs", "plan_next_trial"]

#: Focus never shows a comparison or a plan wider than this; an intent naming
#: more Runs than a person can read side by side is a data export, not a Focus.
MAX_FOCUS_RUNS = 8
MAX_RUN_ID_LENGTH = 256


class FocusIntentError(ValueError):
    """The intent is not one Focus can resolve: unknown kind, too few Runs,
    or a payload trying to carry scope. Refused before any layout is read."""


@dataclass(frozen=True)
class FocusCapability:
    """What an exchange needs from a widget to earn Focus.

    `config_key` is the contract a Research Lab widget declares in its closed
    config schema (an array of Run ids); `resource_type` is the canonical
    resource it must bind. `min_runs` is how many Run ids the intent must
    carry before a widget would show anything honest.
    """

    kind: str
    title: str
    resource_type: str
    config_key: str
    min_runs: int
    default_reason: str
    chat_fallback_reason: str


#: The closed vocabulary of exchanges Focus knows how to answer. Anything
#: else is `FocusIntentError` — Focus does not guess what a widget is for.
FOCUS_CAPABILITIES: dict[str, FocusCapability] = {
    "compare_runs": FocusCapability(
        kind="compare_runs",
        title="Run comparison",
        resource_type="run",
        config_key="run_ids",
        min_runs=2,
        default_reason="Compare the Runs you asked about",
        chat_fallback_reason=(
            "no hosted widget compares Runs yet; the conversation keeps the comparison"
        ),
    ),
    "plan_next_trial": FocusCapability(
        kind="plan_next_trial",
        title="Experiment planner",
        resource_type="run",
        config_key="candidate_run_ids",
        min_runs=0,
        default_reason="Plan the next trial from the Runs so far",
        chat_fallback_reason=(
            "no hosted widget plans the next trial yet; the conversation keeps the decision"
        ),
    ),
}

#: Focus shows the widget the exchange is about, not a miniature of it.
FOCUS_REPRESENTATION = "expanded"


class FocusIntent(BaseModel):
    """One exchange the Agent wants Focus for.

    Closed on purpose: there is no Workspace, Project, view, pin or slot
    field, so neither a model nor a proxying client can aim Focus at a scope
    the caller did not already resolve, pin something, or evict a panel.
    """

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1, max_length=32)
    run_ids: list[str] = Field(default_factory=list, max_length=MAX_FOCUS_RUNS)
    goal_id: str | None = Field(default=None, min_length=1, max_length=MAX_RUN_ID_LENGTH)
    reason: str | None = Field(default=None, max_length=512)

    @field_validator("run_ids")
    @classmethod
    def _shape_run_ids(cls, value: list[str]) -> list[str]:
        cleaned: list[str] = []
        for run_id in value:
            if not isinstance(run_id, str) or not run_id.strip():
                raise ValueError("each run_id must be a non-empty string")
            if len(run_id) > MAX_RUN_ID_LENGTH or ":" in run_id:
                raise ValueError("run_id must be 1-256 characters without ':'")
            if run_id not in cleaned:
                cleaned.append(run_id)
        return cleaned


class FocusDecision(BaseModel):
    """What Focus resolved to: a hosted widget, or the existing chat.

    `candidates_considered` and `dismissed` are the audit trail of *why*:
    which hosted widgets were compatible and which of them the user had
    dismissed, so a chat fallback is an explained answer, not a silent one.
    """

    model_config = ConfigDict(extra="forbid")

    kind: str
    outcome: Literal["widget", "chat"]
    reason: str
    run_ids: list[str] = Field(default_factory=list)
    module: str | None = None
    module_version: str | None = None
    representation: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    resource_type: str = "none"
    resource_id: str | None = None
    candidates_considered: list[str] = Field(default_factory=list)
    dismissed: list[str] = Field(default_factory=list)
    fallback: dict[str, Any] | None = None


@dataclass(frozen=True)
class FocusOutcome:
    """The decision plus what (if anything) the layout service wrote."""

    decision: FocusDecision
    placement: AdaptivePlaceOutcome | None
    record: HomeLayoutRecord

    @property
    def outcome(self) -> str:
        """`widget` when a widget was placed/focused, else `chat`."""
        return self.decision.outcome if self.placement is None else "widget"


def _hosted_specs(modules: Iterable[ModuleSpec] | None) -> list[ModuleSpec]:
    """The hosted table, or an explicit one for tests and other hosts."""
    if modules is not None:
        return list(modules)
    return [
        composition_modules.resolve(entry["module_id"])
        for entry in composition_modules.list_modules()
    ]


def _declares_run_array(spec: ModuleSpec, config_key: str) -> bool:
    """Does the module's closed config schema declare `config_key` as an array?

    Read from the JSON schema Pydantic derives from the typed config model,
    so the check is the same closed vocabulary every write validates against.
    """
    if spec.config_model is None:
        return False
    schema = spec.config_model.model_json_schema()
    prop = schema.get("properties", {}).get(config_key)
    return isinstance(prop, dict) and prop.get("type") == "array"


def compatible_modules(
    kind: str,
    *,
    modules: Iterable[ModuleSpec] | None = None,
) -> list[ModuleSpec]:
    """Hosted widgets that can answer this exchange, in registry order.

    Compatibility is derived, not listed: the widget must bind the
    capability's resource type and declare the capability's config key as an
    array. A widget that cannot carry the Run ids has no honest way to show
    them, so it is not compatible however relevant its title sounds.
    """
    capability = FOCUS_CAPABILITIES.get(kind)
    if capability is None:
        raise FocusIntentError(
            f"{kind!r} is not a Focus exchange; known: {sorted(FOCUS_CAPABILITIES)}"
        )
    return [
        spec
        for spec in _hosted_specs(modules)
        if capability.resource_type in spec.resource_types
        and _declares_run_array(spec, capability.config_key)
    ]


def resolve_focus(
    intent: FocusIntent,
    *,
    modules: Iterable[ModuleSpec] | None = None,
    preferences: dict[str, dict[str, Any]] | None = None,
) -> FocusDecision:
    """Decide what fills Focus for this intent. Reads only; writes nothing.

    The first compatible hosted widget the user has not dismissed earns
    Focus, configured with the intent's Run ids through the module's own
    closed schema. When nothing compatible is hosted — or everything
    compatible was dismissed — Focus falls back to the existing chat and says
    why, and the host keeps the session and draft it already holds.
    """
    capability = FOCUS_CAPABILITIES.get(intent.kind)
    if capability is None:
        raise FocusIntentError(
            f"{intent.kind!r} is not a Focus exchange; known: {sorted(FOCUS_CAPABILITIES)}"
        )
    run_ids = list(intent.run_ids)
    if len(run_ids) < capability.min_runs:
        raise FocusIntentError(
            f"{intent.kind} needs at least {capability.min_runs} Run ids; got {len(run_ids)}"
        )
    dismissed = {
        module_id
        for module_id, pref in (preferences or {}).items()
        if isinstance(pref, dict) and pref.get("preference") == "dismiss"
    }
    reason = (intent.reason or "").strip()[:512] or capability.default_reason
    considered: list[str] = []
    skipped: list[str] = []
    for spec in compatible_modules(intent.kind, modules=modules):
        considered.append(spec.module_id)
        if spec.module_id in dismissed:
            skipped.append(spec.module_id)
            continue
        representation = (
            FOCUS_REPRESENTATION
            if FOCUS_REPRESENTATION in spec.representations
            else composition_modules.DEFAULT_REPRESENTATION
        )
        config = composition_modules.validate_config(spec, {capability.config_key: run_ids})
        binding_type = capability.resource_type if run_ids else "none"
        binding_id = run_ids[0] if run_ids else None
        composition_modules.validate_binding(spec, binding_type, binding_id)
        return FocusDecision(
            kind=intent.kind,
            outcome="widget",
            reason=reason,
            run_ids=run_ids,
            module=spec.module_id,
            module_version=spec.version,
            representation=representation,
            config=config,
            resource_type=binding_type,
            resource_id=binding_id,
            candidates_considered=considered,
            dismissed=skipped,
        )
    return FocusDecision(
        kind=intent.kind,
        outcome="chat",
        reason=reason,
        run_ids=run_ids,
        candidates_considered=considered,
        dismissed=skipped,
        fallback={
            "mode": "chat",
            "retain_session": True,
            "retain_draft": True,
            "reason": capability.chat_fallback_reason,
        },
    )


def apply_focus(
    scope: CompositionScope,
    decision: FocusDecision,
    *,
    replace_region_id: str | None = None,
    dirty_region_ids: set[str] | None = None,
    force_new_slot: bool = False,
    actor_id: str = "",
    request_id: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> FocusOutcome:
    """Put the decision on screen through the one layout service.

    A widget decision goes through `home_layouts.place_adaptive_scope` — the
    same governed door as every other adaptive placement — so locked and
    fixed panels are refused, a dirty panel is never displaced, and a full
    rail raises `AdaptiveSlotsFullError` with the switch choices. A chat
    decision writes nothing: the record comes back as stored, and the host
    expands the chat it already holds.

    This function takes no engine, Run or context handle and calls none: the
    scope is the caller's, the Run ids stay references, and nothing here can
    start work or reach the network.
    """
    if decision.outcome == "chat":
        return FocusOutcome(
            decision=decision,
            placement=None,
            record=home_layouts.load_scope(scope),
        )
    assert decision.module is not None  # a widget decision always names one
    placement = home_layouts.place_adaptive_scope(
        scope,
        module=decision.module,
        representation=decision.representation,
        config=dict(decision.config),
        resource_type=decision.resource_type,
        resource_id=decision.resource_id,
        reason=decision.reason,
        replace_region_id=replace_region_id,
        dirty_region_ids=dirty_region_ids,
        force_new_slot=force_new_slot,
        actor_id=actor_id,
        request_id=request_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )
    return FocusOutcome(decision=decision, placement=placement, record=placement.record)


def compose_focus(
    scope: CompositionScope,
    intent: FocusIntent,
    *,
    modules: Iterable[ModuleSpec] | None = None,
    preferences: dict[str, dict[str, Any]] | None = None,
    replace_region_id: str | None = None,
    dirty_region_ids: set[str] | None = None,
    force_new_slot: bool = False,
    actor_id: str = "",
    request_id: str | None = None,
    expected_revision: int | None = None,
    idempotency_key: str | None = None,
) -> FocusOutcome:
    """Resolve, then apply — the one call the route and the chat tool make."""
    decision = resolve_focus(intent, modules=modules, preferences=preferences)
    return apply_focus(
        scope,
        decision,
        replace_region_id=replace_region_id,
        dirty_region_ids=dirty_region_ids,
        force_new_slot=force_new_slot,
        actor_id=actor_id,
        request_id=request_id,
        expected_revision=expected_revision,
        idempotency_key=idempotency_key,
    )


def focus_dict(outcome: FocusOutcome) -> dict[str, Any]:
    """The wire shape both doors return: the decision, the placement, the layout."""
    placement = outcome.placement
    return {
        "outcome": outcome.outcome,
        "focus": outcome.decision.model_dump(mode="json"),
        "placedRegion": (
            placement.placed_region.model_dump(mode="json")
            if placement is not None and placement.placed_region is not None
            else None
        ),
        "replacedRegion": (
            placement.replaced_region.model_dump(mode="json")
            if placement is not None and placement.replaced_region is not None
            else None
        ),
        "matchedRegionId": placement.matched_region_id if placement is not None else None,
        "provenance": placement.provenance if placement is not None else None,
        "undo": placement.undo if placement is not None else None,
    }
