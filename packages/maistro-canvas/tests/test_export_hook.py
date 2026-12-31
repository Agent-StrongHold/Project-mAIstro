"""Behavioral tests for the canvas.export graph hook (#94)."""

from __future__ import annotations

import base64
import io
import itertools
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from PIL import Image

import maistro_canvas.canvas.export_compositor as export_compositor
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingNotFound
from maistro.container import create_container
from maistro.governance.promotion import PromotionApproval
from maistro.graph.definitions import Edge, Node
from maistro.graph.durable_runs import resume_durable_graph
from maistro.graph.durable_runs.hitl import HitlAuthorization
from maistro.graph.execution_state import thaw_json_value
from maistro.graph.hook_nodes import HookStep
from maistro.graph.hooks import GraphHooks, HookCandidateInvalid, HookInputInvalid, hook_template_id
from maistro.graph.nodes import NodeContext
from maistro.policy.types import Decision, PolicyVerdict
from maistro.runs.model import RunStatus
from maistro.types import AgentConfig
from maistro_canvas.canvas.export_compositor import (
    ExportCompositor,
    LayerImageUnavailable,
    ScopedLayerImages,
    target_size,
)
from maistro_canvas.canvas.export_hook import (
    CANVAS_EXPORT_HOOK,
    CanvasExportHook,
    CanvasExportInput,
    CanvasExportRuntime,
    ExportHookFailed,
    ExportStateChanged,
    export_binding_id,
)
from maistro_canvas.canvas.publishing import (
    ExportError,
    ExportFormatUnsupported,
    ExportPreprocessing,
    InMemoryExportStore,
    canvas_state_digest,
)
from maistro_canvas.canvas.store import CanvasBlobRecord
from maistro_canvas.types import (
    CanvasNotFoundError,
    CanvasRecord,
    LayerPixelBudgetError,
    LayerRecord,
    TextConfig,
)


def _png(color: tuple[int, int, int, int] = (255, 0, 0, 255), size: int = 10) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGBA", (size, size), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _image(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data))


class MemoryCanvasStore:
    def __init__(self) -> None:
        self.canvases: dict[str, CanvasRecord] = {}
        self.layers: dict[str, list[LayerRecord]] = {}
        self.blobs: dict[str, CanvasBlobRecord] = {}

    def add(self, owner: str = "alice") -> CanvasRecord:
        canvas = CanvasRecord(id=uuid.uuid4().hex, name="Poster", width=40, height=20, org_id=owner)
        self.canvases[canvas.id] = canvas
        self.layers[canvas.id] = []
        return canvas

    def layer(self, canvas: CanvasRecord, **kwargs: Any) -> LayerRecord:
        layer = LayerRecord(id=uuid.uuid4().hex, canvas_id=canvas.id, name="l", **kwargs)
        self.layers[canvas.id].append(layer)
        return layer

    def blob(self, data: bytes, workspace_id: str | None) -> str:
        ref = str(uuid.uuid4())
        metadata = {"workspace_id": workspace_id} if workspace_id else {}
        self.blobs[ref] = CanvasBlobRecord(id=ref, data=data, format="image/png", metadata=metadata)
        return ref

    async def get_canvas(self, canvas_id: str, *, org_id: str) -> CanvasRecord | None:
        found = self.canvases.get(canvas_id)
        return found if found is not None and found.org_id == org_id else None

    async def list_layers(self, canvas_id: str, *, org_id: str) -> list[LayerRecord]:
        return list(self.layers[canvas_id])

    async def read_blob(self, blob_id: str) -> CanvasBlobRecord | None:
        return self.blobs.get(blob_id)


class Env:
    def __init__(self, container: Any, hook: CanvasExportHook, store: MemoryCanvasStore) -> None:
        self.container = container
        self.hook = hook
        self.store = store
        self.ws = ""
        self.project = ""

    async def export(self, canvas: CanvasRecord, **options: Any) -> Any:
        actor: dict[str, str] = {"actor_principal_id": "alice"}
        for key in ("actor_principal_id",):
            if key in options:
                actor = {key: options.pop(key)}
        return await self.hook.run_export(
            {"canvas_id": canvas.id, **options}, workspace_id=self.ws, **actor
        )


async def _env(database_url: str = "") -> Env:
    container = await create_container(AgentConfig(router_api_key="k", database_url=database_url))
    workspace = await container.workspace_store.create(creator_user_id="alice", name="W")
    root = await container.project_scope_store.root_for_workspace(workspace.workspace_id)
    store = MemoryCanvasStore()
    runtime = CanvasExportRuntime(
        canvas_store=store, export_store=InMemoryExportStore(), effects=container.capability_effects
    )
    container.hook_services.provide(CANVAS_EXPORT_HOOK, runtime)
    hooks = await GraphHooks.from_container(container)
    env = Env(container, CanvasExportHook(hooks, runtime), store)
    env.ws, env.project = workspace.workspace_id, root.project_id
    return env


@pytest.fixture
async def env() -> AsyncIterator[Env]:
    value = await _env()
    yield value
    await value.container.aclose()


async def test_default_export_runs_two_steps_on_a_canonical_run(env: Env) -> None:
    canvas = env.store.add()
    env.store.layer(canvas, image_path=env.store.blob(_png(), env.ws))
    outcome = await env.export(canvas, published=True, design_project_id="dp")
    version = outcome.version
    image = _image(version.content)
    assert image.format == "PNG" and image.size == (40, 20)
    assert image.convert("RGBA").getpixel((2, 2)) == (255, 0, 0, 255)
    assert image.convert("RGBA").getpixel((30, 15)) == (255, 255, 255, 255)
    assert version.run_id == outcome.result.run_id
    assert version.published and version.design_project_id == "dp"
    assert (version.workspace_id, version.project_id) == (env.ws, env.project)
    record = await env.container.graph_run_store.get(version.run_id)
    assert len(record.node_runs) == 2
    assert version.node_run_id == record.node_runs[-1].node_run_id
    invocation = await env.container.capability_effects.invocation_store.get(version.invocation_id)
    assert invocation.attempt_id == version.attempt_id
    assert invocation.result["content_ref"] == version.sha256
    assert "content" not in invocation.result
    assert "png" in env.hook.supported_formats


async def test_durable_sqlite_invocation_round_trip(tmp_path: Any) -> None:
    env = await _env(f"sqlite:///{tmp_path / 'export.db'}")
    try:
        canvas = env.store.add()
        env.store.layer(canvas, layer_type="text", text_config=TextConfig(content="Hi", size=8))
        first = await env.export(canvas, format="webp", quality=50)
        assert _image(first.version.content).format == "WEBP"
        stored = await env.container.capability_effects.invocation_store.get(
            first.version.invocation_id
        )
        assert stored.result["sha256"] == first.version.sha256
        assert stored.request["quality"] == 50
    finally:
        await env.container.aclose()


async def test_preprocessing_options_are_applied_and_identified(env: Env) -> None:
    canvas = env.store.add()
    env.store.layer(canvas, image_path=env.store.blob(_png(), env.ws))
    plain = (await env.export(canvas)).version
    scaled = (await env.export(canvas, preprocessing={"scale": 2})).version
    assert _image(scaled.content).size == (80, 40)
    assert (scaled.width, scaled.height) == (80, 40)
    flat = (await env.export(canvas, preprocessing={"background": "#00f"})).version
    assert _image(flat.content).convert("RGBA").getpixel((30, 15)) == (0, 0, 255, 255)
    clear = (await env.export(canvas, preprocessing={"background": "transparent"})).version
    assert _image(clear.content).convert("RGBA").getpixel((30, 15))[3] == 0
    store = env.container.capability_effects.invocation_store
    keys = {(await store.get(v.invocation_id)).effect_key for v in (plain, scaled, flat, clear)}
    assert len(keys) == 4
    assert scaled.options["scale"] == 2

    env.store.layer(canvas, layer_type="text", x=4, text_config=TextConfig(content="T", size=10))
    html = (
        await env.export(canvas, format="html", preprocessing={"width": 80, "background": "#abc"})
    ).version
    assert b"#aabbcc" in html.content
    assert b"80px" in html.content
    resized = (await env.export(canvas, format="html", preprocessing={"height": 10})).version
    assert resized.width == 20


def test_target_size() -> None:
    assert target_size(40, 20, ExportPreprocessing()) == (40, 20)
    assert target_size(40, 20, ExportPreprocessing(width=5, height=7)) == (5, 7)
    assert target_size(40, 20, ExportPreprocessing(width=20)) == (20, 10)
    assert target_size(40, 20, ExportPreprocessing(height=40)) == (80, 40)


@pytest.mark.parametrize(
    "options",
    [
        {"preprocessing": {"scale": 2, "width": 10}},
        {"format": "jpg", "preprocessing": {"background": "transparent"}},
        {"quality": 0},
    ],
)
async def test_invalid_options_are_refused(env: Env, options: dict[str, Any]) -> None:
    with pytest.raises(HookInputInvalid):
        await env.export(env.store.add(), **options)


async def test_unsupported_format_is_refused_before_admission(env: Env) -> None:
    with pytest.raises(ExportFormatUnsupported):
        await env.export(env.store.add(), format="pdf")


async def test_ownership_and_delegation(env: Env) -> None:
    foreign = env.store.add(owner="bob")
    with pytest.raises(CanvasNotFoundError):
        await env.export(foreign)
    archived = env.store.add()
    archived.archived_at = datetime.now(UTC)
    with pytest.raises(CanvasNotFoundError):
        await env.export(archived)

    mine = env.store.add()
    trusted, delegate = await _delegate(env.container, env.ws)
    env.hook = CanvasExportHook(trusted, env.hook.runtime)
    outcome = await env.hook.run_export(
        {"canvas_id": mine.id}, workspace_id=env.ws, delegate=delegate
    )
    assert outcome.version.org_id == "alice"
    invocation = await env.container.capability_effects.invocation_store.get(
        outcome.version.invocation_id
    )
    assert invocation.actor_id == "bot"


async def test_one_step_approval_keeps_pixels_pinned_across_an_edit(env: Env) -> None:
    canvas = env.store.add()
    pinned = canvas_state_digest(canvas, [])
    hooks = env.hook.hooks
    candidate = await hooks.propose_candidate(
        CANVAS_EXPORT_HOOK,
        workspace_id=env.ws,
        nodes=[Node(node_id="e", node_type="design.export")],
        actor_principal_id="alice",
    )
    await hooks.promote_candidate(
        CANVAS_EXPORT_HOOK,
        candidate.version,
        workspace_id=env.ws,
        approval=PromotionApproval(approver="alice", reason="one step"),
    )

    async def review(binding: Any, request: Any, context: Any) -> PolicyVerdict:
        if context.approved:
            return PolicyVerdict(Decision.ALLOW, reason="approved", rule="export-review")
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, reason="review", rule="export-review")

    runtime = env.hook.runtime
    runtime.effects = runtime.effects.with_policy_evaluator(review)
    paused = await hooks.trigger(
        CANVAS_EXPORT_HOOK,
        workspace_id=env.ws,
        inputs={"canvas_id": canvas.id},
        actor_principal_id="alice",
    )
    assert paused.status is RunStatus.PAUSED
    record = await env.container.graph_run_store.get(paused.run_id)
    assert record is not None
    pause = thaw_json_value(record.graph_state.metadata)["pause"]["metadata"]
    assert pause["composite_ref"] and pause["snapshot_ref"]
    paused_nodes = [node.node_id for node in record.node_runs if node.status is RunStatus.PAUSED]
    assert len(paused_nodes) == 1
    canvas.background_color = "#000000"

    approvals = runtime.effects.approval_store
    assert approvals is not None
    await approvals.resolve(str(pause["approval_request_id"]), approved=True, actor="alice")

    async def member(_principal: str, _workspace_id: str) -> bool:
        return True

    await env.container.graph_run_store.submit_hitl_answer(
        paused.run_id,
        paused_nodes[0],
        {"answer": "approved"},
        authorization=HitlAuthorization(
            effective_principal="alice",
            workspace_ids=frozenset({env.ws}),
            membership_check=member,
        ),
        workspace_id=env.ws,
    )
    resumed = await resume_durable_graph(
        paused.run_id,
        store=env.container.graph_run_store,
        node_resolver=env.container.node_resolver(),
        run_store=env.container.run_store,
    )
    assert resumed.status is RunStatus.COMPLETED
    version = await env.hook.export_store.get(
        canvas.id, str(resumed.run.result["export_id"]), org_id="alice"
    )
    assert version is not None
    assert version.state_digest == pinned
    assert _image(version.content).convert("RGBA").getpixel((1, 1)) == (255, 255, 255, 255)


async def test_stale_state_is_refused(env: Env) -> None:
    canvas = env.store.add()
    digest = canvas_state_digest(canvas, [])
    canvas.background_color = "#000000"
    with pytest.raises(ExportStateChanged):
        await env.export(canvas, state_digest=digest)


async def test_edit_after_preprocessing_keeps_the_pinned_pixels(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    canvas = env.store.add()
    runtime = env.hook.runtime
    original = runtime.preprocess
    pinned = canvas_state_digest(canvas, [])

    async def then_edit(step: HookStep, request: CanvasExportInput) -> dict[str, Any]:
        state = await original(step, request)
        canvas.background_color = "#000000"
        return state

    monkeypatch.setattr(runtime, "preprocess", then_edit)
    version = (await env.export(canvas)).version
    assert version.state_digest == pinned
    assert _image(version.content).convert("RGBA").getpixel((1, 1)) == (255, 255, 255, 255)


async def test_layer_image_scoping(env: Env) -> None:
    canvas = env.store.add()
    data_url = "data:image/png;base64," + base64.b64encode(_png()).decode()
    layer = env.store.layer(canvas, image_path=data_url)
    assert _image((await env.export(canvas)).version.content).getpixel((1, 1)) == (
        255,
        0,
        0,
        255,
    )
    ref = env.store.blob(_png(), env.ws)
    layer.image_path = f"/v2/canvas/blobs/{ref}"
    await env.export(canvas)

    for bad in (
        env.store.blob(_png(), "other-workspace"),
        env.store.blob(_png(), None),
        str(uuid.uuid4()),
        "https://example.com/a.png",
        "/etc/passwd",
        "data:text/plain;base64,aGk=",
        "data:image/png;base64,***",
        "data:image/png;base64," + base64.b64encode(b"not an image").decode(),
    ):
        layer.image_path = bad
        with pytest.raises(ExportHookFailed) as caught:
            await env.export(canvas)
        assert caught.value.code == "LAYER_IMAGE_UNAVAILABLE"
        run = await env.container.run_store.get_run(caught.value.run_id)
        assert run.status is RunStatus.FAILED


async def test_image_limits(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    images = ScopedLayerImages(env.store, env.ws)
    ref = env.store.blob(_png(), env.ws)
    monkeypatch.setattr(export_compositor, "MAX_LAYER_IMAGE_BYTES", 4)
    with pytest.raises(LayerImageUnavailable, match="too large"):
        await images.fetch(ref)
    with pytest.raises(LayerImageUnavailable, match="too large"):
        await images.fetch("data:image/png;base64," + "A" * 40)
    compositor = ExportCompositor(env.store)
    with pytest.raises(LayerPixelBudgetError):
        await compositor.composite(
            env.store.add(),
            [],
            workspace_id=env.ws,
            options=ExportPreprocessing(width=16384, height=16384),
        )


async def test_policy_denial_is_truthful(env: Env) -> None:
    async def deny(binding: Any, request: Any, context: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="no exports", rule="t")

    runtime = env.hook.runtime
    runtime.effects = runtime.effects.with_policy_evaluator(deny)
    canvas = env.store.add()
    with pytest.raises(ExportHookFailed) as caught:
        await env.export(canvas)
    assert caught.value.failure_kind == "InvocationDenied"
    assert await env.hook.export_store.list_for_canvas(canvas.id, org_id="alice") == []


async def test_one_step_candidate_and_explicit_binding(env: Env) -> None:
    canvas = env.store.add()
    bindings = env.container.capability_effects.bindings
    await bindings.put(
        Binding(
            binding_id="custom",
            workspace_id=env.ws,
            project_id=env.project,
            capability="design.export",
        )
    )
    hooks = env.hook.hooks
    candidate = await hooks.propose_candidate(
        CANVAS_EXPORT_HOOK,
        workspace_id=env.ws,
        nodes=[Node(node_id="e", node_type="design.export", binding_ids=["custom"])],
        actor_principal_id="alice",
    )
    await hooks.promote_candidate(
        CANVAS_EXPORT_HOOK,
        candidate.version,
        workspace_id=env.ws,
        approval=PromotionApproval(approver="alice", reason="simpler"),
    )
    outcome = await env.export(canvas)
    assert outcome.result.template_version == 2
    assert outcome.version.binding_id == "custom"
    with pytest.raises(HookCandidateInvalid):
        await hooks.propose_candidate(
            CANVAS_EXPORT_HOOK,
            workspace_id=env.ws,
            nodes=[Node(node_id="p", node_type="canvas.export.preprocess")],
            actor_principal_id="alice",
        )


async def test_binding_and_provider_refusals(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    canvas = env.store.add()
    runtime = env.hook.runtime
    with pytest.raises(ExportError, match="unknown design"):
        await runtime._resolve(
            Binding(
                workspace_id=env.ws,
                project_id=env.project,
                capability="design.export",
                provider_name="other",
            )
        )
    await env.export(canvas)
    await env.container.capability_effects.bindings.revoke(export_binding_id(env.ws, env.project))
    with pytest.raises(ExportHookFailed) as caught:
        await env.export(canvas)
    assert caught.value.failure_kind == BindingNotFound.__name__


async def test_missing_service_fails_closed(env: Env) -> None:
    env.container.hook_services.provide(CANVAS_EXPORT_HOOK, object())
    with pytest.raises(ExportHookFailed) as caught:
        await env.export(env.store.add())
    assert caught.value.failure_kind == "HookServiceUnavailable"


async def test_tampered_preprocessed_state_is_refused(env: Env) -> None:
    canvas = env.store.add()
    runtime = env.hook.runtime
    request = CanvasExportInput(canvas_id=canvas.id, state_digest=canvas_state_digest(canvas, []))

    def step(state: dict[str, Any]) -> HookStep:
        return HookStep(
            hook=CANVAS_EXPORT_HOOK,
            request=request.model_dump(mode="json"),
            state=state,
            parameters={},
            ctx=NodeContext(run_id="r", dag_id="d", node_id="n"),
            workspace_id=env.ws,
            project_id=env.project,
            owner_principal_id="alice",
            acting_principal_id="alice",
        )

    state = await runtime.preprocess(step({}), request)
    with pytest.raises(ExportError, match="missing"):
        await runtime.export(step({**state, "composite_ref": "nope"}), request)
    with pytest.raises(ExportStateChanged):
        await runtime.export(step(state), request.model_copy(update={"state_digest": "x"}))


async def test_vanished_version_is_a_failure(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    async def gone(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr(env.hook.export_store, "get", gone)
    with pytest.raises(ExportHookFailed, match="ended completed"):
        await env.export(env.store.add())


async def _promote(env: Env, *nodes: Node) -> None:
    edges = [Edge(from_node=a.node_id, to_node=b.node_id) for a, b in itertools.pairwise(nodes)]
    hooks = env.hook.hooks
    candidate = await hooks.propose_candidate(
        CANVAS_EXPORT_HOOK,
        workspace_id=env.ws,
        nodes=nodes,
        edges=edges,
        actor_principal_id="alice",
    )
    await hooks.promote_candidate(
        CANVAS_EXPORT_HOOK,
        candidate.version,
        workspace_id=env.ws,
        approval=PromotionApproval(approver="alice", reason="tune"),
    )


def _pre(**parameters: Any) -> Node:
    return Node(node_id="p", node_type="canvas.export.preprocess", parameters=parameters)


def _out(**parameters: Any) -> Node:
    return Node(node_id="e", node_type="design.export", parameters=parameters)


async def test_graph_defaults_apply_and_caller_values_win(env: Env) -> None:
    canvas = env.store.add()
    await _promote(
        env,
        _pre(preprocessing={"scale": 2, "background": "#0000ff"}),
        _out(quality=40),
    )
    tuned = (await env.export(canvas, format="jpg")).version
    assert (tuned.width, tuned.height) == (80, 40)
    assert tuned.options["quality"] == 40
    assert tuned.options["scale"] == 2
    assert tuned.options["background"] == "#0000ff"
    store = env.container.capability_effects.invocation_store
    invocation = await store.get(tuned.invocation_id)
    assert invocation.request.quality == 40
    assert invocation.request.preprocessing.scale == 2

    overridden = (
        await env.export(
            canvas,
            format="jpg",
            quality=90,
            preprocessing={"width": 20, "background": "#ff0000"},
        )
    ).version
    assert (overridden.width, overridden.height) == (20, 10)
    assert overridden.options["quality"] == 90
    assert overridden.options["scale"] is None
    assert overridden.options["background"] == "#ff0000"
    other = await store.get(overridden.invocation_id)
    assert other.effect_key != invocation.effect_key

    partial = (await env.export(canvas, preprocessing={"background": "#00ff00"})).version
    assert partial.width == 80
    assert _image(partial.content).convert("RGB").getpixel((0, 0)) == (0, 255, 0)


async def test_later_step_defaults_recomposite_the_pinned_state(env: Env) -> None:
    canvas = env.store.add()
    await _promote(
        env,
        _pre(quality=30, preprocessing={"scale": 2}),
        _out(preprocessing={"scale": 0.5}),
    )
    version = (await env.export(canvas)).version
    assert _image(version.content).size == (20, 10)
    assert version.options["scale"] == 0.5
    assert version.options["quality"] == 30


async def test_one_step_graph_defaults(env: Env) -> None:
    canvas = env.store.add()
    await _promote(env, _out(preprocessing={"background": "transparent"}))
    version = (await env.export(canvas)).version
    assert _image(version.content).convert("RGBA").getpixel((0, 0))[3] == 0
    assert version.options["quality"] == 90
    with pytest.raises(ExportHookFailed, match="transparent"):
        await env.export(canvas, format="jpg")


@pytest.mark.parametrize("kind", ["canvas.export.preprocess", "design.export"])
@pytest.mark.parametrize(
    "parameters",
    [
        {"unknown": 1},
        {"quality": 0},
        {"quality": "80"},
        {"preprocessing": {"blur": 3}},
        {"preprocessing": {"scale": 100}},
        {"preprocessing": {"background": "red"}},
        {"preprocessing": {"scale": 2, "height": 10}},
    ],
)
async def test_invalid_step_parameters_are_refused(
    env: Env, kind: str, parameters: dict[str, Any]
) -> None:
    nodes = [Node(node_id="x", node_type=kind, parameters=parameters)]
    edges: list[Edge] = []
    if kind != "design.export":
        nodes.append(_out())
        edges.append(Edge(from_node="x", to_node="e"))
    with pytest.raises(HookCandidateInvalid, match="invalid parameters"):
        await env.hook.hooks.propose_candidate(
            CANVAS_EXPORT_HOOK,
            workspace_id=env.ws,
            nodes=nodes,
            edges=edges,
            actor_principal_id="alice",
        )
    assert (
        await env.container.template_store.versions(hook_template_id(env.ws, CANVAS_EXPORT_HOOK))
        == []
    )


async def _delegate(container: Any, workspace: str) -> tuple[Any, Any]:
    """Signed delegation over test custody; returns trusted hooks and the delegate."""
    from nacl.signing import SigningKey

    from maistro.graph.hooks import HookDelegate
    from maistro.identity import ConductorSeed
    from maistro.workspaces.agent_delegation.capability import (
        CAP_RUN,
        InMemoryTrustedUserRoots,
        issue_capability_link,
    )

    seed, path, key = ConductorSeed.generate(), "m/44'/9000'/0'", SigningKey.generate()
    root = seed.public_key(path).hex()
    grant = await container.workshop_agent_grant_store.grant(
        workspace_id=workspace, agent_principal_id="bot", principal_id="alice"
    )
    link = issue_capability_link(
        lambda m: seed.sign(path, m),
        iss=root,
        sub=bytes(key.verify_key).hex(),
        cap={CAP_RUN},
        grant_id=grant.grant_id,
        workspace_id=workspace,
        agent_principal_id="bot",
        exp=int(time.time()) + 600,
    )

    async def prove(request: Any) -> Any:
        return request.sign(lambda m: bytes(key.sign(m).signature), [link])

    trusted = await GraphHooks.from_container(
        container, trusted_user_roots=InMemoryTrustedUserRoots({"alice": [root]})
    )
    return trusted, HookDelegate("bot", prove)
