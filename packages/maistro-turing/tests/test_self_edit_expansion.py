"""Turing extends the same root Agent's self-edit envelope (M4 #783).

The acceptance line under test: installing Turing expands the *same* Agent's
self-modification depth without creating a second orchestrator, reconciler,
runtime, or authority universe — and without implicitly expanding
authorization or lifting the Persona-confirmation / Warden-scan gates.

The install-activation tests below pin the regression that matters most for
"same Agent, not a second one": the passed-in gate and editor — the
instances the root Agent already holds — must come out of installation
*configured with the expanded envelope and depth bound*. An expansion that
exists only on a fresh copy nobody uses would make ``install.gate is gate``
a lie in practice.
"""

from __future__ import annotations

import pytest

from maistro.agents.self_edit import (
    BASE_MAX_GRAPH_OPS,
    PersonaSelfEdit,
    PromptSelfEdit,
    SelfEditDomain,
    SelfEditGate,
    SelfEditRefused,
    SkillActivationRequest,
    ToolSelfEdit,
    UserConfirmation,
    base_envelope,
)
from maistro.graph.definitions import Graph, Node
from maistro.graph.editing import (
    GraphEditMode,
    GraphEditor,
    GraphEditRefused,
    GraphEditRequest,
    GraphEditScope,
    GraphVersion,
    InMemoryGraphVersionStore,
    SetGraphMetadata,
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
EXPANDED_SECTION = "instructions.reflection"
WS, PROJECT = "ws-turing", "proj-turing"


def _base():
    return base_envelope(
        editable_prompt_sections=SECTIONS,
        authorized_binding_ids=BINDINGS,
        memory_retrieval_strategies=STRATEGIES,
    )


def _real_editor(store: InMemoryGraphVersionStore | None = None) -> GraphEditor:
    """An editor wired at the *base* depth bound, as the root Agent would hold."""
    return GraphEditor(
        store if store is not None else InMemoryGraphVersionStore(),
        max_direct_ops=BASE_MAX_GRAPH_OPS,
    )


def _install(**overrides):
    kwargs: dict = {
        "capabilities": frozenset(
            {TuringCapability.REFLECTION, TuringCapability.SELF_MODIFICATION_EXPANSION}
        ),
        "graph_editor": _real_editor(),
        "gate": SelfEditGate(_base()),
        "expanded_prompt_sections": frozenset({EXPANDED_SECTION}),
    }
    kwargs.update(overrides)
    return install_turing_self_edit(_base(), **kwargs)


def _file(store: InMemoryGraphVersionStore, graph: Graph) -> None:
    """File the first version through the store — the versioned Graph authority."""
    store.append(
        GraphVersion(
            graph_id="g1",  # the graph_id _request() targets
            workspace_id=graph.workspace_id,
            project_id=graph.project_id,
            version=1,
            content_hash=graph.content_hash,
            definition_json=graph.model_dump_json(),
            scope=GraphEditScope.WORKSPACE,
            mode=GraphEditMode.DIRECT,
            author="user:operator",
            parent_version=None,
        )
    )


def _request() -> GraphEditRequest:
    return GraphEditRequest(
        graph_id="g1",
        workspace_id=WS,
        project_id=PROJECT,
        author="agent:root-overseer",
    )


def _graph() -> Graph:
    return Graph(
        workspace_id=WS,
        project_id=PROJECT,
        name="root pipeline",
        nodes=[Node(node_id="n1", node_type="transform.format_markdown", name="format")],
    )


def test_install_expands_depth_without_replacing_the_envelope() -> None:
    install = _install()
    # Depth expanded: more ops per edit, more editable sections.
    assert install.expanded.max_graph_ops == TURING_MAX_GRAPH_OPS
    assert install.base.max_graph_ops < install.expanded.max_graph_ops
    assert install.expanded.editable_prompt_sections == SECTIONS | {EXPANDED_SECTION}
    # The base envelope is retained untouched for comparison/audit.
    assert install.expanded.editable_prompt_sections > install.base.editable_prompt_sections


def test_install_binds_the_existing_canonical_editor_and_gate() -> None:
    editor, gate = _real_editor(), SelfEditGate(_base())
    install = _install(graph_editor=editor, gate=gate)
    # Identity, not similarity: Turing uses the root Agent's own boundaries.
    assert install.graph_editor is editor
    assert install.gate is gate


def test_install_activates_the_expansion_on_the_same_gate_instance() -> None:
    # The gate the root Agent already holds must refuse the expanded prompt
    # section before install and accept it after — on the same instance.
    gate = SelfEditGate(_base())
    before = PromptSelfEdit(section=EXPANDED_SECTION, content="reflect on outcomes")
    with pytest.raises(SelfEditRefused, match="not an explicitly editable"):
        gate.check_prompt(before)

    install = _install(gate=gate)

    assert install.gate is gate
    assert install.gate.envelope is install.expanded
    after = install.gate.check_prompt(PromptSelfEdit(section=EXPANDED_SECTION, content="reflect"))
    assert after.section == EXPANDED_SECTION
    # Expansion adds sections; it never removes one the base already opened.
    assert gate.envelope.editable_prompt_sections == SECTIONS | {EXPANDED_SECTION}


def test_install_activates_operator_grants_on_the_same_gate_instance() -> None:
    gate = SelfEditGate(_base())
    with pytest.raises(SelfEditRefused, match="outside existing authorization"):
        gate.check_tool(ToolSelfEdit(binding_ids=("bind-shell",)))

    install = _install(gate=gate, additional_authorized_binding_ids=frozenset({"bind-shell"}))

    assert install.gate is gate
    # The operator's explicit grant is live on the same gate: selection within
    # it succeeds, and anything beyond it is still refused.
    install.gate.check_tool(ToolSelfEdit(binding_ids=("bind-search", "bind-shell")))
    with pytest.raises(SelfEditRefused, match="outside existing authorization"):
        install.gate.check_tool(ToolSelfEdit(binding_ids=("bind-root",)))


def test_install_activates_the_depth_bound_on_the_same_editor_instance() -> None:
    store = InMemoryGraphVersionStore()
    _file(store, _graph())
    editor = _real_editor(store)
    ops = [SetGraphMetadata(key=f"key{i}", value=i) for i in range(BASE_MAX_GRAPH_OPS + 1)]
    # At the base bound, one op past the limit is refused outright...
    with pytest.raises(GraphEditRefused, match="exceed the bounded direct edit limit"):
        editor.apply_direct(_request(), ops)

    install = _install(graph_editor=editor)

    # ...and the same instance takes the same edit once Turing expanded depth.
    assert install.graph_editor is editor
    outcome = editor.apply_direct(_request(), ops)
    assert outcome.version.version == 2
    assert outcome.version.mode is GraphEditMode.DIRECT


def test_install_never_raises_depth_without_the_expansion_capability() -> None:
    store = InMemoryGraphVersionStore()
    _file(store, _graph())
    editor = _real_editor(store)
    gate = SelfEditGate(_base())
    # No SELF_MODIFICATION_EXPANSION: the depth bound stays at the base value
    # (both on the envelope and on the editor the root Agent holds).
    install = _install(
        capabilities=frozenset({TuringCapability.REFLECTION}),
        graph_editor=editor,
        gate=gate,
        max_graph_ops=BASE_MAX_GRAPH_OPS,
    )
    assert install.expanded.max_graph_ops == BASE_MAX_GRAPH_OPS
    ops = [SetGraphMetadata(key=f"key{i}", value=i) for i in range(BASE_MAX_GRAPH_OPS + 1)]
    with pytest.raises(GraphEditRefused, match="exceed the bounded direct edit limit"):
        editor.apply_direct(_request(), ops)
    # Expanded prompt sections still land on the same gate — section expansion
    # is independent of the depth-expansion capability.
    assert EXPANDED_SECTION in gate.envelope.editable_prompt_sections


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
    with pytest.raises(SelfEditRefused, match="outside existing authorization"):
        install.gate.check_tool(ToolSelfEdit(binding_ids=("bind-shell",)))

    # An operator-supplied grant is recorded verbatim, nothing more.
    install = _install(additional_authorized_binding_ids=frozenset({"bind-shell"}))
    assert install.expanded.effective_authorized_binding_ids == BINDINGS | {"bind-shell"}


def test_persona_confirmation_survives_turing_installation() -> None:
    install = _install()
    gate = install.gate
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
    gate = _install().gate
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
            graph_editor=_real_editor(),
            gate=SelfEditGate(base),
            max_graph_ops=TURING_MAX_GRAPH_OPS,
        )
    install = install_turing_self_edit(
        base,
        capabilities=frozenset({TuringCapability.SELF_MODIFICATION_EXPANSION}),
        graph_editor=_real_editor(),
        gate=SelfEditGate(base),
        max_graph_ops=TURING_MAX_GRAPH_OPS,
    )
    assert install.expanded.max_graph_ops == TURING_MAX_GRAPH_OPS
    # Keeping the base bound needs no expansion capability.
    kept = install_turing_self_edit(
        base,
        capabilities=frozenset({TuringCapability.REFLECTION}),
        graph_editor=_real_editor(),
        gate=SelfEditGate(base),
        max_graph_ops=base.max_graph_ops,
    )
    assert kept.expanded.max_graph_ops == base.max_graph_ops
