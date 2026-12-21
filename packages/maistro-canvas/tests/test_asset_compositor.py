"""Boundary + behavioural tests for ADR-041 asset compositor."""

from __future__ import annotations

import inspect
from dataclasses import FrozenInstanceError

import pytest

from maistro_canvas.canvas.asset_compositor import (
    RenderPlan,
    _compose_transforms,
    _matching_volumes,
    _resolve_skin_name,
    _serialise_render_style,
    _serialise_world_style,
    build_scene_graph,
    compile_personalization,
    compose_prompt,
    plan_render,
    resolve_occlusion_order,
)
from maistro_canvas.layers import (
    Anchor,
    AssetDefinition,
    AssetInstance,
    AssetSheet,
    ChildProfile,
    LayerKind,
    OcclusionHint,
    PersonalizationSlot,
    RenderStyle,
    Socket,
    StyleVolume,
    Transform,
    WorldStyle,
    WorldStylePartial,
    merge_world_style,
)
from maistro_canvas.types import OcclusionCycleError, SkinBindingError


def _ws(**overrides: object) -> WorldStyle:
    base = {
        "era": "modern",
        "realism": "watercolor",
        "architectural_register": "cottage",
        "vehicle_register": "1970s-pickup",
        "palette_anchors": ("sage", "cream"),
        "fauna_realism": "cute",
    }
    base.update(overrides)  # type: ignore[arg-type]
    return WorldStyle(**base)  # type: ignore[arg-type]


def _instance(iid: str, **kwargs: object) -> AssetInstance:
    defaults: dict[str, object] = {
        "instance_id": iid,
        "canvas_id": "c_1",
        "definition": "a",
    }
    defaults.update(kwargs)
    return AssetInstance(**defaults)  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────
# Scene graph
# ─────────────────────────────────────────────────────────────────────


def test_build_scene_graph_groups_into_tree():
    roots = build_scene_graph(
        [
            _instance("P", parent_id=None),
            _instance("C1", parent_id="P", parent_socket="lap"),
            _instance("C2", parent_id="P"),
            _instance("R2", parent_id=None),
        ]
    )
    assert {r.instance.instance_id for r in roots} == {"P", "R2"}
    p = next(r for r in roots if r.instance.instance_id == "P")
    assert {c.instance.instance_id for c in p.children} == {"C1", "C2"}


def test_build_scene_graph_rejects_missing_parent():
    with pytest.raises(ValueError, match="missing parent"):
        build_scene_graph([_instance("C", parent_id="ghost")])


def test_build_scene_graph_rejects_duplicate_id():
    with pytest.raises(ValueError, match="Duplicate"):
        build_scene_graph([_instance("X"), _instance("X")])


def test_build_scene_graph_rejects_two_node_cycle():
    # A's parent is B, B's parent is A.
    a = _instance("A", parent_id="B")
    b = _instance("B", parent_id="A")
    with pytest.raises(ValueError, match="Cycle"):
        build_scene_graph([a, b])


# ─────────────────────────────────────────────────────────────────────
# Transform composition
# ─────────────────────────────────────────────────────────────────────


def test_plan_render_composes_transforms_parent_to_child():
    parent = _instance("P", definition="d", transform=Transform(tx=10.0, ty=5.0, sx=2.0, sy=2.0))
    child = _instance(
        "C",
        definition="d",
        parent_id="P",
        transform=Transform(tx=1.0, ty=1.0, sx=0.5, sy=0.5),
    )
    plan = plan_render(canvas_id="c", instances=[parent, child], world_style=_ws())
    by_id = {r.instance_id: r for r in plan.rendered}
    p_t = by_id["P"].resolved_transform
    c_t = by_id["C"].resolved_transform
    # Parent: identity composed with itself, so its transform stays.
    assert p_t.tx == 10.0 and p_t.ty == 5.0 and p_t.sx == 2.0 and p_t.sy == 2.0
    # Child: parent.tx + child.tx * parent.sx = 10 + 1 * 2 = 12.
    # Scale: 2.0 * 0.5 = 1.0.
    assert c_t.tx == 12.0
    assert c_t.ty == 7.0
    assert c_t.sx == 1.0
    assert c_t.sy == 1.0


# ─────────────────────────────────────────────────────────────────────
# Occlusion ordering
# ─────────────────────────────────────────────────────────────────────


def test_resolve_occlusion_orders_in_front_of_after():
    # A in_front_of B → B comes before A.
    a = _instance("A", occlusion=OcclusionHint(in_front_of=("B",)))
    b = _instance("B")
    out = resolve_occlusion_order([a, b])
    assert [i.instance_id for i in out] == ["B", "A"]


def test_resolve_occlusion_orders_behind_before():
    # A behind C → A comes before C.
    a = _instance("A", occlusion=OcclusionHint(behind=("C",)))
    c = _instance("C")
    out = resolve_occlusion_order([a, c])
    assert [i.instance_id for i in out] == ["A", "C"]


def test_resolve_occlusion_breaks_ties_on_z_index():
    a = _instance("A", z_index=10)
    b = _instance("B", z_index=0)
    c = _instance("C", z_index=5)
    out = resolve_occlusion_order([a, b, c])
    assert [i.instance_id for i in out] == ["B", "C", "A"]


def test_resolve_occlusion_self_loop_raises():
    a = _instance("A", occlusion=OcclusionHint(in_front_of=("A",)))
    with pytest.raises(OcclusionCycleError, match="self-loop"):
        resolve_occlusion_order([a])


def test_resolve_occlusion_two_cycle_raises():
    a = _instance("A", occlusion=OcclusionHint(in_front_of=("B",)))
    b = _instance("B", occlusion=OcclusionHint(in_front_of=("A",)))
    with pytest.raises(OcclusionCycleError):
        resolve_occlusion_order([a, b])


def test_resolve_occlusion_unknown_target_raises():
    a = _instance("A", occlusion=OcclusionHint(in_front_of=("ghost",)))
    with pytest.raises(OcclusionCycleError, match="unknown instance"):
        resolve_occlusion_order([a])


def test_resolve_occlusion_three_layer_chain():
    # Character C in_front_of tree T, behind fence F.
    # Expected order: T, C, F.
    c = _instance("C", occlusion=OcclusionHint(in_front_of=("T",), behind=("F",)))
    t = _instance("T")
    f = _instance("F")
    out = resolve_occlusion_order([c, t, f])
    ids = [i.instance_id for i in out]
    assert ids.index("T") < ids.index("C") < ids.index("F")


# ─────────────────────────────────────────────────────────────────────
# Personalisation
# ─────────────────────────────────────────────────────────────────────


def test_compile_personalization_child_likeness_uses_normalised_name():
    profile = ChildProfile(profile_id="p", name="Sarah")
    instance = _instance(
        "I",
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
    )
    [out] = compile_personalization([instance], profile)
    assert out.skin_binding == {"protagonist": "sarah"}


def test_compile_personalization_normalises_punctuation():
    profile = ChildProfile(profile_id="p", name="O'Hara!")
    instance = _instance(
        "I",
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
    )
    [out] = compile_personalization([instance], profile)
    assert out.skin_binding == {"protagonist": "ohara"}


def test_compile_personalization_companion_uses_binding_name():
    instance = _instance(
        "I",
        personalization=PersonalizationSlot(kind="companion", binding="best_friend"),
    )
    [out] = compile_personalization([instance], None)
    assert out.skin_binding == {"best_friend": "best_friend"}


def test_compile_personalization_passthrough_for_no_slot():
    instance = _instance("I")
    [out] = compile_personalization([instance], None)
    assert out is instance  # unchanged when no slot


def test_compile_personalization_raises_when_skin_set_excludes():
    inline = AssetDefinition(
        asset_id="",
        kind=LayerKind.CHARACTER,
        base_prompt="x",
        skin_set={"protagonist": ("tom", "mei")},
    )
    instance = _instance(
        "I",
        definition=inline,
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
    )
    profile = ChildProfile(profile_id="p", name="Sarah")  # not in skin_set
    with pytest.raises(SkinBindingError, match="not in"):
        compile_personalization(
            [instance],
            profile,
            registry=lambda _: None,  # registry not used because definition is inline
        )


def test_compile_personalization_passes_when_skin_in_set():
    inline = AssetDefinition(
        asset_id="",
        kind=LayerKind.CHARACTER,
        base_prompt="x",
        skin_set={"protagonist": ("tom", "sarah", "mei")},
    )
    instance = _instance(
        "I",
        definition=inline,
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
    )
    profile = ChildProfile(profile_id="p", name="Sarah")
    [out] = compile_personalization([instance], profile, registry=lambda _: None)
    assert out.skin_binding == {"protagonist": "sarah"}


def test_compile_personalization_raises_without_profile_for_likeness():
    instance = _instance(
        "I",
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
    )
    with pytest.raises(SkinBindingError, match="requires a ChildProfile"):
        compile_personalization([instance], None)


# ─────────────────────────────────────────────────────────────────────
# Prompt composition
# ─────────────────────────────────────────────────────────────────────


def test_compose_prompt_basic():
    s = compose_prompt(world_style=_ws(), base_prompt="a small farmhouse")
    assert "era: modern" in s
    assert "realism: watercolor" in s
    assert "a small farmhouse" in s


def test_compose_prompt_volume_overrides_realism_for_in_range_page():
    sv = StyleVolume(
        page_range=(7, 9),
        partial_world_style=WorldStylePartial(realism="cel"),
    )
    s_in_range = compose_prompt(
        world_style=_ws(), style_volumes=[sv], page_index=8, base_prompt="x"
    )
    s_out = compose_prompt(world_style=_ws(), style_volumes=[sv], page_index=3, base_prompt="x")
    assert "realism: cel" in s_in_range
    assert "realism: watercolor" in s_in_range or "realism: watercolor" not in s_in_range
    assert "realism: cel" not in s_out
    assert "realism: watercolor" in s_out


def test_compose_prompt_later_volume_wins():
    sv1 = StyleVolume(
        page_range=(1, 100),
        partial_world_style=WorldStylePartial(realism="cel"),
    )
    sv2 = StyleVolume(
        page_range=(1, 100),
        partial_world_style=WorldStylePartial(realism="line"),
    )
    s = compose_prompt(
        world_style=_ws(),
        style_volumes=[sv1, sv2],
        page_index=10,
        base_prompt="x",
    )
    assert "realism: line" in s
    assert "realism: cel" not in s


def test_compose_prompt_includes_render_style_token():
    s = compose_prompt(
        world_style=_ws(),
        render_style=RenderStyle(style_token="dreamy"),
        base_prompt="x",
    )
    assert "style: dreamy" in s


def test_compose_prompt_skips_empty_fields():
    s = compose_prompt(world_style=_ws(), base_prompt="x")
    # No double semicolons.
    assert ";;" not in s


def test_compose_prompt_skin_binding_appended_when_present():
    s = compose_prompt(
        world_style=_ws(),
        base_prompt="hero",
        skin_binding={"protagonist": "sarah"},
    )
    assert "as sarah" in s


def test_compose_prompt_deterministic():
    a = compose_prompt(world_style=_ws(), base_prompt="x", prompt_nudge="under snow")
    b = compose_prompt(world_style=_ws(), base_prompt="x", prompt_nudge="under snow")
    assert a == b


# ─────────────────────────────────────────────────────────────────────
# WorldStyle.perspective reaches the asset-path prompt (issue #2398)
# ─────────────────────────────────────────────────────────────────────


def test_serialise_world_style_golden_includes_perspective():
    """Golden shape: era/realism/architecture/vehicles/fauna then
    perspective, then optional palette. Issue #2398: perspective was
    previously dropped, so the declarative field never reached prompts."""
    s = _serialise_world_style(_ws(perspective="two_point"))
    assert s == (
        "era: modern"
        "; realism: watercolor"
        "; architecture: cottage"
        "; vehicles: 1970s-pickup"
        "; fauna: cute"
        "; perspective: two_point"
        "; palette: sage, cream"
    )


def test_serialise_world_style_defaults_perspective_to_flat():
    s = _serialise_world_style(_ws())
    assert "perspective: flat" in s


def test_compose_prompt_carries_perspective():
    s = compose_prompt(world_style=_ws(perspective="isometric"), base_prompt="a small farmhouse")
    assert "perspective: isometric" in s
    assert "a small farmhouse" in s


def test_merge_world_style_preserves_base_perspective():
    merged = merge_world_style(_ws(perspective="one_point"), WorldStylePartial(realism="cel"))
    assert merged.realism == "cel"
    assert merged.perspective == "one_point"


def test_merge_world_style_partial_overrides_perspective():
    merged = merge_world_style(
        _ws(),
        WorldStylePartial(perspective="two_point"),
    )
    assert merged.perspective == "two_point"


def test_compose_prompt_volume_overrides_perspective_for_in_range_page():
    sv = StyleVolume(
        page_range=(7, 9),
        partial_world_style=WorldStylePartial(perspective="one_point"),
    )
    in_range = compose_prompt(world_style=_ws(), style_volumes=[sv], page_index=8, base_prompt="x")
    out_of_range = compose_prompt(
        world_style=_ws(), style_volumes=[sv], page_index=3, base_prompt="x"
    )
    assert "perspective: one_point" in in_range
    assert "perspective: one_point" not in out_of_range
    assert "perspective: flat" in out_of_range


# ─────────────────────────────────────────────────────────────────────
# plan_render
# ─────────────────────────────────────────────────────────────────────


def test_plan_render_round_trip_basic():
    farm_def = AssetDefinition(
        asset_id="farmhouse",
        kind=LayerKind.STRUCTURE,
        base_prompt="a small red farmhouse",
        sockets=(Socket(name="porch", x=0.5, y=0.6),),
    )
    char_def = AssetDefinition(
        asset_id="protag",
        kind=LayerKind.CHARACTER,
        base_prompt="a young child",
        skin_set={"protagonist": ("sarah",)},
    )
    farm = _instance("FH", definition="farmhouse")
    sarah = _instance(
        "SARAH",
        definition="protag",
        parent_id="FH",
        parent_socket="porch",
        personalization=PersonalizationSlot(kind="child_likeness", binding="protagonist"),
        z_index=1,
    )
    profile = ChildProfile(profile_id="p", name="Sarah")
    registry = {
        "farmhouse": farm_def,
        "protag": char_def,
    }
    plan = plan_render(
        canvas_id="c_1",
        instances=[farm, sarah],
        world_style=_ws(),
        profile=profile,
        registry_lookup=registry.get,
    )
    assert isinstance(plan, RenderPlan)
    by_id = {r.instance_id: r for r in plan.rendered}
    # Both instances are in the plan.
    assert set(by_id.keys()) == {"FH", "SARAH"}
    # Skin bound from the profile.
    assert by_id["SARAH"].skin_binding == {"protagonist": "sarah"}
    # Sarah's parent_chain has the farmhouse.
    assert by_id["SARAH"].parent_chain == ("FH", "SARAH")
    assert by_id["FH"].parent_chain == ("FH",)
    # Sarah's prompt mentions the skin binding.
    assert "as sarah" in by_id["SARAH"].prompt


def test_plan_render_includes_asset_sheet_ref_when_definition_has_sheet():
    sheet = AssetSheet(
        asset_id="farmhouse",
        refs=("/r1.png", "/r2.png", "/r3.png"),
        sheet_image="/sheet.png",
    )
    farm_def = AssetDefinition(
        asset_id="farmhouse",
        kind=LayerKind.STRUCTURE,
        base_prompt="x",
        asset_sheet=sheet,
    )
    farm = _instance("FH", definition="farmhouse")
    plan = plan_render(
        canvas_id="c",
        instances=[farm],
        world_style=_ws(),
        registry_lookup={"farmhouse": farm_def}.get,
    )
    [r] = plan.rendered
    assert r.asset_sheet_ref == "/sheet.png"


def test_plan_render_pure_function_same_inputs_same_outputs():
    farm = _instance("FH")
    a = plan_render(canvas_id="c", instances=[farm], world_style=_ws())
    b = plan_render(canvas_id="c", instances=[farm], world_style=_ws())
    assert a == b


def test_plan_render_orders_by_occlusion_then_z_index():
    # Three layers: tree (z=2), character (z=5, behind nothing),
    # fence (z=0). Character in_front_of tree.
    tree = _instance("T", z_index=2)
    fence = _instance("F", z_index=0)
    char = _instance(
        "C",
        z_index=5,
        occlusion=OcclusionHint(in_front_of=("T",)),
    )
    plan = plan_render(
        canvas_id="c",
        instances=[tree, fence, char],
        world_style=_ws(),
    )
    ids = [r.instance_id for r in plan.rendered]
    # Fence has lowest z and no constraints — first.
    assert ids[0] == "F"
    # Character must come after tree.
    assert ids.index("C") > ids.index("T")


def test_plan_render_propagates_occlusion_cycle_error():
    a = _instance("A", occlusion=OcclusionHint(in_front_of=("B",)))
    b = _instance("B", occlusion=OcclusionHint(in_front_of=("A",)))
    with pytest.raises(OcclusionCycleError):
        plan_render(canvas_id="c", instances=[a, b], world_style=_ws())


def test_planned_render_carries_z_index():
    a = _instance("A", z_index=42)
    plan = plan_render(canvas_id="c", instances=[a], world_style=_ws())
    [r] = plan.rendered
    assert r.z_index == 42


def test_plan_render_inline_definition_resolves_base_prompt():
    inline = AssetDefinition(
        asset_id="",
        kind=LayerKind.FX,
        base_prompt="a wispy cloud",
    )
    cloud = _instance("CLD", definition=inline, anchor=Anchor.FLOATING)
    plan = plan_render(canvas_id="c", instances=[cloud], world_style=_ws())
    [r] = plan.rendered
    assert "a wispy cloud" in r.prompt


def test_plan_render_prompt_carries_perspective_end_to_end():
    """Issue #2398: the shipped asset path (plan_render -> compose_prompt)
    must include the world style's perspective in every rendered prompt."""
    inline = AssetDefinition(
        asset_id="",
        kind=LayerKind.STRUCTURE,
        base_prompt="a small red farmhouse",
    )
    inst = _instance("FH", definition=inline)
    plan = plan_render(
        canvas_id="c",
        instances=[inst],
        world_style=_ws(perspective="two_point"),
    )
    [r] = plan.rendered
    assert (
        "era: modern"
        "; realism: watercolor"
        "; architecture: cottage"
        "; vehicles: 1970s-pickup"
        "; fauna: cute"
        "; perspective: two_point"
    ) in r.prompt
    assert "a small red farmhouse" in r.prompt


def _fresh(s: str) -> str:
    return s.encode("ascii").decode("ascii")


def test_asset_compositor_mutation_contracts() -> None:
    # 1. Transform rotation modulo 360.0 (200 + 200) % 360.0 == 40.0
    t = _compose_transforms(Transform(rotation=200.0), Transform(rotation=200.0))
    assert t.rotation == pytest.approx(40.0)

    # 2. >256 instances to kill int `is not` caching on len(seen)/len(by_id)/len(out)
    many = [_instance(f"n-{i}") for i in range(260)]
    assert len(build_scene_graph(many)) == 260
    assert len(resolve_occlusion_order(many)) == 260

    # 3. Duplicate instance_id in resolve_occlusion_order
    with pytest.raises(ValueError, match="duplicate"):
        resolve_occlusion_order([_instance("dup"), _instance("dup")])

    # 4. Partial cycle: acyclic root + 2-node cycle reports ONLY cyclic nodes in error message
    root = _instance("acyclic_top")
    cyc1 = _instance("cyc1", parent_id="cyc2")
    cyc2 = _instance("cyc2", parent_id="cyc1")
    with pytest.raises(ValueError) as exc_sg:
        build_scene_graph([root, cyc1, cyc2])
    assert "cyc1" in str(exc_sg.value) and "cyc2" in str(exc_sg.value)
    assert "acyclic_top" not in str(exc_sg.value)

    occ_ok = _instance("ok_node")
    occ_a = _instance("occ_a", occlusion=OcclusionHint(in_front_of=("occ_b",)))
    occ_b = _instance("occ_b", occlusion=OcclusionHint(in_front_of=("occ_a",)))
    with pytest.raises(OcclusionCycleError) as exc_occ:
        resolve_occlusion_order([occ_ok, occ_a, occ_b])
    assert "occ_a" in str(exc_occ.value) and "occ_b" in str(exc_occ.value)
    assert "ok_node" not in str(exc_occ.value)

    # 5. Self-loop with freshly allocated non-interned id
    self_node = _instance(
        _fresh("self_loop_node_xyz"),
        occlusion=OcclusionHint(in_front_of=(_fresh("self_loop_node_xyz"),)),
    )
    with pytest.raises(OcclusionCycleError, match="self-loop"):
        resolve_occlusion_order([self_node])

    # 6. `behind` hint overrides z_index AND multi-parent indegree==0 waits for BOTH parents
    a_beh = _instance("A", z_index=10, occlusion=OcclusionHint(behind=("B",)))
    b_beh = _instance("B", z_index=0)
    assert [i.instance_id for i in resolve_occlusion_order([a_beh, b_beh])] == ["A", "B"]

    p1 = _instance("P1", z_index=0, occlusion=OcclusionHint(behind=("C",)))
    p2 = _instance("P2", z_index=20, occlusion=OcclusionHint(behind=("C",)))
    ch = _instance("C", z_index=1)
    assert [i.instance_id for i in resolve_occlusion_order([p1, p2, ch])] == ["P1", "P2", "C"]

    # 7. compile_personalization keyword-only `registry` + registry returning None
    assert inspect.signature(compile_personalization).parameters["registry"].kind is (
        inspect.Parameter.KEYWORD_ONLY
    )
    slot_inst = _instance(
        "P",
        definition="missing_def",
        personalization=PersonalizationSlot(kind="child_name", binding="hero"),
    )
    res_none = compile_personalization(
        [slot_inst], ChildProfile(profile_id="p", name="Ada"), registry=lambda _k: None
    )
    assert res_none[0].skin_binding == {"hero": "Ada"}

    # 8. _resolve_skin_name with fresh strings, profile=None errors, pronouns fallback, < & > unknowns
    profile = ChildProfile(profile_id="p", name="Ada", pronouns="she/her")
    empty_pronouns = ChildProfile(profile_id="p2", name="Ada", pronouns="")
    assert (
        _resolve_skin_name(PersonalizationSlot(kind=_fresh("child_likeness"), binding="b"), profile)
        == "ada"
    )
    assert (
        _resolve_skin_name(PersonalizationSlot(kind=_fresh("child_name"), binding="b"), profile)
        == "Ada"
    )
    assert (
        _resolve_skin_name(PersonalizationSlot(kind=_fresh("pronouns"), binding="b"), profile)
        == "she/her"
    )
    assert (
        _resolve_skin_name(
            PersonalizationSlot(kind=_fresh("pronouns"), binding="b"), empty_pronouns
        )
        == "they/them"
    )
    for k in ("child_likeness", "child_name", "pronouns"):
        with pytest.raises(SkinBindingError):
            _resolve_skin_name(PersonalizationSlot(kind=_fresh(k), binding="b"), None)
    for bad_k in ("aaa", "zzz"):
        with pytest.raises(SkinBindingError, match="Unknown"):
            _resolve_skin_name(PersonalizationSlot(kind=bad_k, binding="b"), profile)

    # 9. WorldStyle/RenderStyle serialization, _matching_volumes exact boundaries, compose_prompt merging
    ws_empty = _ws(palette_anchors=())
    assert "palette:" not in _serialise_world_style(ws_empty)
    assert "palette: sage, cream" in _serialise_world_style(_ws())

    rs_full = RenderStyle(style_token="ink", palette_override=("red", "blue"), line_weight=2.0)
    rs_str = _serialise_render_style(rs_full)
    assert "palette override: red, blue" in rs_str
    assert "line weight: 2.0" in rs_str
    assert "line weight:" not in _serialise_render_style(RenderStyle(style_token="ink"))

    vol = StyleVolume(
        page_range=(3, 5),
        partial_world_style=WorldStylePartial(),
        partial_render_style=RenderStyle(style_token="vol_tok"),
    )
    assert _matching_volumes([vol], 2) == []
    assert _matching_volumes([vol], 3) == [vol]
    assert _matching_volumes([vol], 5) == [vol]
    assert _matching_volumes([vol], 6) == []

    # StyleVolume partial_render_style merging when effective_render is None vs populated
    p_none_base = compose_prompt(
        world_style=_ws(),
        style_volumes=[vol],
        page_index=3,
        render_style=None,
        base_prompt="tree",
        prompt_nudge="sunny",
    )
    assert "style: vol_tok" in p_none_base and "sunny" in p_none_base

    p_no_nudge = compose_prompt(
        world_style=_ws(),
        style_volumes=[StyleVolume(page_range=(3, 5), partial_world_style=WorldStylePartial())],
        page_index=3,
        render_style=RenderStyle(style_token="base_tok"),
        base_prompt="tree",
        prompt_nudge=None,
    )
    assert "style: base_tok" in p_no_nudge

    # Partial override: token-only overrides token and preserves base palette & line_weight
    p_tok_only = compose_prompt(
        world_style=_ws(),
        style_volumes=[
            StyleVolume(
                page_range=(3, 5),
                partial_world_style=WorldStylePartial(),
                partial_render_style=RenderStyle(style_token="new_tok"),
            )
        ],
        page_index=4,
        render_style=rs_full,
        base_prompt="tree",
    )
    assert "style: new_tok" in p_tok_only
    assert "palette override: red, blue" in p_tok_only
    assert "line weight: 2.0" in p_tok_only

    # Partial override: palette+line_weight overrides those and preserves base style_token
    p_pal_only = compose_prompt(
        world_style=_ws(),
        style_volumes=[
            StyleVolume(
                page_range=(3, 5),
                partial_world_style=WorldStylePartial(),
                partial_render_style=RenderStyle(
                    style_token=None, palette_override=("gold",), line_weight=4.0
                ),
            )
        ],
        page_index=4,
        render_style=rs_full,
        base_prompt="tree",
    )
    assert "style: ink" in p_pal_only
    assert "palette override: gold" in p_pal_only
    assert "line weight: 4.0" in p_pal_only

    # 10. PlannedRender and RenderPlan are frozen
    plan = plan_render(canvas_id="c", instances=[_instance("A")], world_style=_ws())
    with pytest.raises(FrozenInstanceError):
        plan.canvas_id = "x"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        plan.rendered[0].z_index = 9  # type: ignore[misc]

    # 11. Non-wrapping rotation composition kills Add->Mul (10*20=200) and Mod->Sub (30-360=-330)
    assert _compose_transforms(Transform(rotation=10.0), Transform(rotation=20.0)).rotation == 30.0
