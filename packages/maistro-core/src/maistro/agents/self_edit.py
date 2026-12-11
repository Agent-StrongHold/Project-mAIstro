"""The bounded self-edit envelope for the persistent root Agent (M4 #783).

Without Turing, the already-operational Workspace Agent (#804) may modify or
propose modifications within canonical policy to:

* explicitly editable prompt/instruction portions;
* Graphs and Graph-local configuration (through ``maistro.graph.editing``);
* tool selection/configuration within existing authorization;
* Skills, with Warden scanning before modified/new executable Skills are usable;
* memory/retrieval strategy within the canonical memory contract;
* Persona — only with explicit user confirmation.

This module is the statement of that envelope: which domains are open, what
each domain's bounds are, and the gates each self-edit request passes. It is
policy over the boundaries, not a second authority — it owns no store, runs
no loop, and delegates every actual mutation to the canonical boundary for
that domain (GraphEditor for Graphs, the prompt store for prompts, the Skill
registry for Skills). Turing's expansion lives in ``maistro_turing.self_edit``
and composes over this envelope; it cannot widen authorization or drop the
Persona-confirmation or Warden-scan gates, because those gates are checked
here on every request regardless of tier.

Goal-local tactical edits are recorded as Goal-scoped (``SelfEditScope.GOAL``)
so the Graph editor can keep them from resolving as reusable production
behavior; durable reusable harness improvements must flow through the
candidate/independent-evaluation/promotion door (#21/#116) and this module
refuses to mark any self-edit as production-active directly.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol, runtime_checkable

from maistro.security._types import WardenVerdict


class SelfEditDomain(StrEnum):
    """What a self-edit may touch. The envelope declares which are open."""

    PROMPT = "prompt"
    GRAPH = "graph"
    TOOL = "tool"
    SKILL = "skill"
    MEMORY_RETRIEVAL = "memory_retrieval"
    PERSONA = "persona"


class SelfEditScope(StrEnum):
    """Whether an edit is one Goal's tactic or Workspace-durable behavior.

    ``GOAL`` edits stay Goal-local Workspace state where policy allows;
    ``WORKSPACE`` edits are reusable inside the Workspace but are still not
    production promotion — durable harness behavior beyond the Workspace
    flows through #21/#116's candidate -> independent evaluation -> governed
    promotion door, never through direct self-activation here.
    """

    GOAL = "goal"
    WORKSPACE = "workspace"


class SelfEditRefused(ValueError):
    """A self-edit request failed its envelope gate. ``rule`` names the fence."""

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(f"{rule}: {message}")
        self.rule = rule


# --- Warden seam ---------------------------------------------------------------


@runtime_checkable
class WardenScanner(Protocol):
    """The canonical detector seam (``maistro.security.warden.Warden.scan``)."""

    async def scan(self, content: str, boundary: str, **kwargs: object) -> WardenVerdict: ...


SKILL_ACTIVATION_BOUNDARY = "skill_activation"


async def scan_executable_skill(warden: WardenScanner, content: str) -> WardenVerdict:
    """Scan modified/new executable Skill material before it can be usable.

    The boundary name is fixed: activation-time scans are distinguishable in
    audit from import-time or prompt-boundary scans of the same content.
    """
    return await warden.scan(content, SKILL_ACTIVATION_BOUNDARY)


def ensure_skill_usable(verdict: WardenVerdict) -> None:
    """Gate Skill usability on a clean Warden verdict.

    Any non-clean verdict refuses usability — a heuristic flag is not "fine"
    for executable material any more than a reject-pattern hit is. Fail-closed:
    there is no verdict that is neither clean nor refused.
    """
    if not verdict.clean:
        raise SelfEditRefused(
            "warden-scan",
            "executable Skill material did not pass the Warden scan "
            f"(flags: {', '.join(verdict.flags) or 'none'}); it stays unusable "
            "until a clean scan",
        )


# --- Persona confirmation --------------------------------------------------------


@dataclass(frozen=True)
class UserConfirmation:
    """The explicit user decision a Persona change requires.

    Recorded, not inferred: it names the principal that confirmed, the
    method, and when. A Turing-expanded envelope cannot synthesize one —
    only the caller holding a real confirmation may pass it.
    """

    persona_id: str
    confirmed_by: str
    method: str
    confirmed_at: datetime = field(default_factory=lambda: datetime.now(UTC))

    def __post_init__(self) -> None:
        if not self.persona_id.strip() or not self.confirmed_by.strip() or not self.method.strip():
            raise ValueError(
                "a Persona confirmation must name the persona, the confirming "
                "principal, and the method"
            )


# --- the envelope ------------------------------------------------------------------


#: Hard bounds for the no-Turing envelope. Turing may raise ``max_graph_ops``
#: and add prompt sections at install time; it may never add a domain that
#: skips the Persona or Warden gates (enforced in ``maistro_turing.self_edit``).
BASE_MAX_GRAPH_OPS = 8


@dataclass(frozen=True)
class SelfEditEnvelope:
    """Which self-edit domains are open for one tier, and within what bounds.

    ``editable_prompt_sections`` are the *explicitly editable* prompt/instruction
    portions (canonical prompt-store section keys); anything outside the set is
    not self-editable no matter who asks.

    ``authorized_binding_ids`` carries the tool authorization the actor
    already holds. Tool-domain edits are selection/configuration *within* it;
    the set itself only changes at the authorization surface, never here.

    ``memory_retrieval_strategies`` is the canonical memory contract's strategy
    vocabulary; a retrieval change must name one of them.
    """

    domains: frozenset[SelfEditDomain]
    editable_prompt_sections: frozenset[str]
    authorized_binding_ids: frozenset[str]
    memory_retrieval_strategies: frozenset[str]
    max_graph_ops: int = BASE_MAX_GRAPH_OPS
    #: Extra capability bindings Turing's operator explicitly granted at
    #: install time. Never populated by the envelope itself.
    additional_authorized_binding_ids: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        if self.max_graph_ops < 1:
            raise ValueError("max_graph_ops must be at least 1")
        if SelfEditDomain.PERSONA in self.domains:
            # Persona is confirmation-gated per request, never envelope-open.
            raise ValueError(
                "PERSONA is not an envelope-open domain: each Persona change "
                "carries its own explicit UserConfirmation"
            )

    @property
    def effective_authorized_binding_ids(self) -> frozenset[str]:
        return self.authorized_binding_ids | self.additional_authorized_binding_ids


BASE_DOMAINS = frozenset(
    {
        SelfEditDomain.PROMPT,
        SelfEditDomain.GRAPH,
        SelfEditDomain.TOOL,
        SelfEditDomain.SKILL,
        SelfEditDomain.MEMORY_RETRIEVAL,
    }
)


def base_envelope(
    *,
    editable_prompt_sections: frozenset[str],
    authorized_binding_ids: frozenset[str],
    memory_retrieval_strategies: frozenset[str],
    max_graph_ops: int = BASE_MAX_GRAPH_OPS,
    additional_authorized_binding_ids: frozenset[str] = frozenset(),
) -> SelfEditEnvelope:
    """The no-Turing envelope: the five bounded domains, Persona excluded.

    Persona is deliberately absent from ``domains`` — a Persona change is
    always a per-request confirmation gate, never an always-open domain.
    ``additional_authorized_binding_ids`` is an explicit operator grant (the
    same field Turing's install fills); it is never derived here.
    """
    return SelfEditEnvelope(
        domains=BASE_DOMAINS,
        editable_prompt_sections=frozenset(editable_prompt_sections),
        authorized_binding_ids=frozenset(authorized_binding_ids),
        memory_retrieval_strategies=frozenset(memory_retrieval_strategies),
        max_graph_ops=max_graph_ops,
        additional_authorized_binding_ids=frozenset(additional_authorized_binding_ids),
    )


# --- the gate -------------------------------------------------------------------


@dataclass(frozen=True)
class PromptSelfEdit:
    """One explicitly-editable prompt section's new instruction text."""

    section: str
    content: str
    scope: SelfEditScope = SelfEditScope.WORKSPACE
    goal_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope is SelfEditScope.GOAL and not self.goal_id:
            raise ValueError("a Goal-scoped prompt edit must name its goal_id")


@dataclass(frozen=True)
class ToolSelfEdit:
    """Tool selection/configuration within existing authorization."""

    binding_ids: tuple[str, ...]
    scope: SelfEditScope = SelfEditScope.WORKSPACE
    goal_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope is SelfEditScope.GOAL and not self.goal_id:
            raise ValueError("a Goal-scoped tool edit must name its goal_id")


@dataclass(frozen=True)
class MemoryRetrievalSelfEdit:
    """A retrieval-strategy selection within the canonical memory contract."""

    strategy: str
    scope: SelfEditScope = SelfEditScope.WORKSPACE
    goal_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope is SelfEditScope.GOAL and not self.goal_id:
            raise ValueError("a Goal-scoped retrieval edit must name its goal_id")


@dataclass(frozen=True)
class SkillActivationRequest:
    """Executable Skill material offered for activation.

    ``warden_verdict`` must be the verdict of a scan of this exact content —
    the gate refuses a verdict carried in from other material by hash check
    at the caller when one is available; here the verdict is required to be
    present and clean, and scan_executable_skill is how it is obtained.
    """

    name: str
    content: str
    warden_verdict: WardenVerdict | None = None
    scope: SelfEditScope = SelfEditScope.WORKSPACE
    goal_id: str | None = None

    def __post_init__(self) -> None:
        if not self.name.strip():
            raise ValueError("a Skill activation must name the Skill")
        if self.scope is SelfEditScope.GOAL and not self.goal_id:
            raise ValueError("a Goal-scoped Skill activation must name its goal_id")


@dataclass(frozen=True)
class PersonaSelfEdit:
    """A Persona change, which carries its own explicit user confirmation."""

    persona_id: str
    content: str
    confirmation: UserConfirmation | None = None

    def __post_init__(self) -> None:
        if self.confirmation is not None and self.confirmation.persona_id != self.persona_id:
            raise ValueError("the Persona confirmation must name the Persona being changed")


class SelfEditGate:
    """Evaluates self-edit requests against the envelope. Owns nothing else.

    Decisions only: the gate returns the validated request facts (or raises
    :class:`SelfEditRefused`). The caller's canonical boundary does the actual
    write — the prompt store, the GraphEditor, the Skill registry — so this
    gate can never become a competing write path for any domain.
    """

    def __init__(self, envelope: SelfEditEnvelope) -> None:
        self._envelope = envelope

    @property
    def envelope(self) -> SelfEditEnvelope:
        return self._envelope

    def configure(self, envelope: SelfEditEnvelope) -> SelfEditGate:
        """Swap the envelope this gate evaluates against; return self.

        The one legitimate caller is an install that *replaces* the policy
        wholesale — Turing's expansion binding the same gate instance to its
        expanded envelope. Reconfiguration is object-level, never
        request-level: no self-edit request reaches this method, so no
        request can widen its own authorization by passing through here.
        """
        self._envelope = envelope
        return self

    def _require_open(
        self, domain: SelfEditDomain, scope: SelfEditScope, goal_id: str | None
    ) -> None:
        if domain not in self._envelope.domains:
            raise SelfEditRefused(
                "domain-closed",
                f"self-edit domain {domain.value!r} is not open in this envelope",
            )
        if scope is SelfEditScope.GOAL and not goal_id:
            raise SelfEditRefused("scope", "a Goal-scoped edit must name its goal_id")

    def check_prompt(self, edit: PromptSelfEdit) -> PromptSelfEdit:
        self._require_open(SelfEditDomain.PROMPT, edit.scope, edit.goal_id)
        if edit.section not in self._envelope.editable_prompt_sections:
            raise SelfEditRefused(
                "prompt-section",
                f"prompt section {edit.section!r} is not an explicitly editable "
                "portion; self-edit is bounded to the declared sections",
            )
        if not edit.content.strip():
            raise SelfEditRefused("prompt-content", "prompt content must not be empty")
        return edit

    def check_tool(self, edit: ToolSelfEdit) -> ToolSelfEdit:
        self._require_open(SelfEditDomain.TOOL, edit.scope, edit.goal_id)
        if not edit.binding_ids:
            raise SelfEditRefused("tool-selection", "a tool edit must select at least one binding")
        outside = sorted(
            binding
            for binding in edit.binding_ids
            if binding not in self._envelope.effective_authorized_binding_ids
        )
        if outside:
            raise SelfEditRefused(
                "tool-authorization",
                f"bindings outside existing authorization: {', '.join(outside)}. "
                "Tool self-edit selects and configures within the authorization "
                "already held; widen it at the authorization surface, not here.",
            )
        return edit

    def check_memory_retrieval(self, edit: MemoryRetrievalSelfEdit) -> MemoryRetrievalSelfEdit:
        self._require_open(SelfEditDomain.MEMORY_RETRIEVAL, edit.scope, edit.goal_id)
        if edit.strategy not in self._envelope.memory_retrieval_strategies:
            raise SelfEditRefused(
                "memory-contract",
                f"retrieval strategy {edit.strategy!r} is outside the canonical "
                "memory contract's strategy vocabulary",
            )
        return edit

    def check_skill_activation(self, request: SkillActivationRequest) -> SkillActivationRequest:
        self._require_open(SelfEditDomain.SKILL, request.scope, request.goal_id)
        if request.warden_verdict is None:
            raise SelfEditRefused(
                "warden-scan",
                "no Warden verdict: executable Skill material cannot become usable "
                "unscanned — run scan_executable_skill first",
            )
        ensure_skill_usable(request.warden_verdict)
        return request

    def check_persona(self, edit: PersonaSelfEdit) -> UserConfirmation:
        """Persona changes pass only on an explicit, matching user confirmation.

        Note this check runs even for envelopes that never opened PERSONA as a
        domain: Persona is per-request confirmation-gated in every tier, and
        no envelope construction can switch that off.
        """
        if edit.confirmation is None:
            raise SelfEditRefused(
                "persona-confirmation",
                "a Persona change requires explicit user confirmation; none supplied",
            )
        if edit.confirmation.persona_id != edit.persona_id:
            raise SelfEditRefused(
                "persona-confirmation",
                "the confirmation does not name the Persona being changed",
            )
        return edit.confirmation


__all__ = [
    "BASE_DOMAINS",
    "BASE_MAX_GRAPH_OPS",
    "SKILL_ACTIVATION_BOUNDARY",
    "MemoryRetrievalSelfEdit",
    "PersonaSelfEdit",
    "PromptSelfEdit",
    "SelfEditDomain",
    "SelfEditEnvelope",
    "SelfEditGate",
    "SelfEditRefused",
    "SelfEditScope",
    "SkillActivationRequest",
    "ToolSelfEdit",
    "UserConfirmation",
    "WardenScanner",
    "base_envelope",
    "ensure_skill_usable",
    "scan_executable_skill",
]
