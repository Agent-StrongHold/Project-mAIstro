"""Turing extends the same root Agent's self-edit envelope (M4 #783).

The acceptance line under test: installing Turing expands the *same* Agent's
self-modification depth without creating a second orchestrator, reconciler,
runtime, or authority universe — and without implicitly expanding
authorization or lifting the Persona-confirmation / Warden-scan gates.
"""

from __future__ import annotations

import pytest

from maistro.agents.self_edit import (
    BASE_MAX_GRAPH_OPS,
    PersonaSelfEdit,
    SelfEditDomain,
    SelfEditGate,
    SelfEditRefused,
    SkillActivationRequest,
    ToolSelfEdit,
    UserConfirmation,
    base_envelope,
)
from maistro.security._types import WardenVerdict
from maistro_turing.self_edit import (
    TURING_MAX_GRAPH_OPS,
    TuringCapability,
    install_turing_self_edit,
)

SECTIONS = frozenset({"instructions.style"})
BINDINGS = frozenset({"bind-search"})
STRATEGIES = frozenset({"hybrid"})


def _base():
    return base_envelope(
        editable_prompt_sections=SECTIONS,
        authorized_binding_ids=BINDINGS,
        memory_retrieval_strategies=STRATEGIES,
    )


def _install(**overrides):
    kwargs = {
        "capabilities": frozenset(
            {TuringCapability.REFLECTION, TuringCapability.SELF_MODIFICATION_EXPANSION}
        ),
        "graph_editor": object(),
        "gate": object(),
        "expanded_prompt_sections": frozenset({"instructions.reflection"}),
    }
    kwargs.update(overrides)
    return install_turing_self_edit(_base(), **kwargs)


def test_install_expands_depth_without_replacing_the_envelope() -> None:
    install = _install()
    # Depth expanded: more ops per edit, more editable sections.
    assert install.expanded.max_graph_ops == TURING_MAX_GRAPH_OPS
    assert install.base.max_graph_ops < install.expanded.max_graph_ops
    assert install.expanded.editable_prompt_sections == SECTIONS | {"instructions.reflection"}
    # The base envelope is retained untouched for comparison/audit.
    assert install.expanded.editable_prompt_sections > install.base.editable_prompt_sections


def test_install_binds_the_existing_canonical_editor_and_gate() -> None:
    editor, gate = object(), SelfEditGate(_base())
    install = _install(graph_editor=editor, gate=gate)
    # Identity, not similarity: Turing uses the root Agent's own boundaries.
    assert install.graph_editor is editor
    assert install.gate is gate


def test_install_without_capabilities_is_refused() -> None:
    # Keep the base ops bound so the depth-expansion fence does not fire
    # first — this refusal is about the empty capability set itself.
    with pytest.raises(ValueError, match="not an install"):
        _install(capabilities=frozenset(), max_graph_ops=BASE_MAX_GRAPH_OPS)


def test_authorization_only_widens_through_explicit_operator_grants() -> None:
    install = _install()
    # Installing Turing alone grants nothing.
    assert install.expanded.additional_authorized_binding_ids == frozenset()
    assert install.expanded.effective_authorized_binding_ids == BINDINGS
    expanded_gate = SelfEditGate(install.expanded)
    with pytest.raises(SelfEditRefused, match="outside existing authorization"):
        expanded_gate.check_tool(ToolSelfEdit(binding_ids=("bind-shell",)))

    # An operator-supplied grant is recorded verbatim, nothing more.
    install = _install(additional_authorized_binding_ids=frozenset({"bind-shell"}))
    assert install.expanded.effective_authorized_binding_ids == BINDINGS | {"bind-shell"}


def test_persona_confirmation_survives_turing_installation() -> None:
    install = _install()
    gate = SelfEditGate(install.expanded)
    # Turing cannot open PERSONA as a domain...
    assert SelfEditDomain.PERSONA not in install.expanded.domains
    # ...and the per-request confirmation gate is still in force.
    with pytest.raises(SelfEditRefused, match="requires explicit user confirmation"):
        gate.check_persona(PersonaSelfEdit(persona_id="p1", content="new taste"))
    confirmed = gate.check_persona(
        PersonaSelfEdit(
            persona_id="p1",
            content="new taste",
            confirmation=UserConfirmation(
                persona_id="p1", confirmed_by="user:opus", method="chat-explicit"
            ),
        )
    )
    assert confirmed.confirmed_by == "user:opus"


def test_warden_gate_survives_turing_installation() -> None:
    gate = SelfEditGate(_install().expanded)
    with pytest.raises(SelfEditRefused, match="cannot become usable unscanned"):
        gate.check_skill_activation(
            SkillActivationRequest(name="s", content="do things", warden_verdict=None)
        )
    with pytest.raises(SelfEditRefused, match="did not pass the Warden scan"):
        gate.check_skill_activation(
            SkillActivationRequest(
                name="s", content="do things", warden_verdict=WardenVerdict(clean=False)
            )
        )


def test_expansion_declares_its_capabilities_for_audit() -> None:
    install = _install(
        capabilities=frozenset(
            {
                TuringCapability.COGNITIVE_PERSISTENCE,
                TuringCapability.ENDOGENOUS_INITIATIVE,
                TuringCapability.REFLECTION,
                TuringCapability.SELF_MODELING,
                TuringCapability.PLANNING_DEPTH,
                TuringCapability.SELF_MODIFICATION_EXPANSION,
            }
        )
    )
    assert len(install.capabilities) == 6
    # Every enabled capability carries its audit-facing meaning.
    assert set(install.notes) == {cap.value for cap in install.capabilities}
    assert all(install.notes.values())


def test_depth_bound_only_rises_with_the_expansion_capability() -> None:
    # The expanded ops bound is the self-modification expansion itself:
    # deepening it without that capability enabled is refused, so the
    # envelope cannot silently grow while staying observational.
    base = _base()
    with pytest.raises(ValueError, match="SELF_MODIFICATION_EXPANSION"):
        install_turing_self_edit(
            base,
            capabilities=frozenset({TuringCapability.REFLECTION}),
            graph_editor=object(),
            gate=object(),
            max_graph_ops=TURING_MAX_GRAPH_OPS,
        )
    install = install_turing_self_edit(
        base,
        capabilities=frozenset({TuringCapability.SELF_MODIFICATION_EXPANSION}),
        graph_editor=object(),
        gate=object(),
        max_graph_ops=TURING_MAX_GRAPH_OPS,
    )
    assert install.expanded.max_graph_ops == TURING_MAX_GRAPH_OPS
    # Keeping the base bound needs no expansion capability.
    kept = install_turing_self_edit(
        base,
        capabilities=frozenset({TuringCapability.REFLECTION}),
        graph_editor=object(),
        gate=object(),
        max_graph_ops=base.max_graph_ops,
    )
    assert kept.expanded.max_graph_ops == base.max_graph_ops
