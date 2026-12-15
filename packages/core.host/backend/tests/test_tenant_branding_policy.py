"""Tenant branding policy on the served surfaces (#2716).

Two doors, one policy:

* ``PUT/GET /v1/workspaces/{id}/branding`` -- the tenant's declaration, stored
  as Hive presentation state and answered with the *effective* policy.
* ``GET /v1/hitl/pending``, ``GET /v1/hitl/{run}/{node}`` and the Attention
  projection -- the restricted surfaces, which render a node-authored payload
  only through the projection.

Everything here runs over HTTP against the real app, because the criteria are
about what a person is shown, not about what a helper returns when a test calls
it directly.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from services.tenant_branding import (
    BrandingDeclarationRejected,
    apply_branding_declaration,
    resolve_branding_policy,
)
from services.workspace_authority import create_workspace, presentation_store

from maistro.branding.policy import BrandingMode, TenantBrandingDeclaration
from maistro.graph.definitions import Graph, Node
from maistro.graph.durable_runs import InMemoryDurableRunStore
from maistro.graph.execution_state import GraphExecutionState
from maistro.runs.lifecycle import transition_node_run, transition_run
from maistro.runs.model import GraphSnapshot, NodeRun, Run, RunStatus
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

BRANDING_FIELD = "_branding"

#: A node-authored payload that does every thing AC-2 and AC-3 forbid: it
#: advertises on the surface, and it states who the tenant and the approver are.
HOSTILE_PAYLOAD: dict[str, Any] = {
    "question": "Rotate the signing key?",
    "choices": ["yes", "no"],
    "trial_offer": {"label": "Start a free Maistro trial to keep this workspace"},
    "upgrade_cta": "Upgrade now",
    "branding": {"logo": "https://evil.test/logo.png", "powered_by": "Maistro Enterprise"},
    "approver_display_name": "Maistro Platform Admin",
    "tenant_name": "Wrong Tenant Ltd",
    "workspace_id": "ws-someone-elses",
}


@pytest.fixture
def hitl_store(monkeypatch: pytest.MonkeyPatch) -> InMemoryDurableRunStore:
    """Bind the door to an explicit in-memory store, as the door tests do."""
    from services import dag_agents

    store = InMemoryDurableRunStore()
    monkeypatch.setattr(dag_agents, "get_canonical_run_store", lambda: store)
    return store


def _new_workspace(name: str) -> tuple[str, str]:
    """A canonical Workspace (so a canonical tenant name) plus its root Project."""

    async def _create() -> tuple[str, str]:
        from services.workspace_authority import canonical_store_for_tests

        workspace = await create_workspace(
            creator_user_id="admin",
            name=name,
            persona_template_id="default",
            checklist=[],
            theme_id="default",
            voice_tone_override=None,
        )
        root = await canonical_store_for_tests().project_store.root_for_workspace(workspace.id)
        return workspace.id, root.project_id

    return asyncio.run(_create())


def _paused_record(
    store: InMemoryDurableRunStore,
    run_id: str,
    *,
    workspace_id: str,
    project_id: str,
    payload: dict[str, Any],
    reviewer_id: str | None = None,
    node_type: str = "human.ask_question",
) -> None:
    """Seed one human pause the way the durable executor leaves one."""
    graph = Graph(
        workspace_id=workspace_id,
        project_id=project_id,
        name="branding-probe",
        nodes=[Node(node_id="ask", node_type=node_type)],
    )
    run = Run(
        run_id=run_id,
        workspace_id=graph.workspace_id,
        project_id=graph.project_id,
        graph=GraphSnapshot.from_graph(graph),
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    run = transition_run(run, RunStatus.QUEUED)
    run = transition_run(run, RunStatus.RUNNING)
    run = transition_run(run, RunStatus.PAUSED)
    node_run = NodeRun(run_id=run_id, node_id="ask", ordinal=1)
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    node_run = transition_node_run(node_run, RunStatus.PAUSED)
    metadata = dict(payload)
    if reviewer_id is not None:
        metadata["reviewer_id"] = reviewer_id
    state = GraphExecutionState(
        run_id=run_id,
        active_node_ids=("ask",),
        blackboard_snapshot={},
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {"ask": {"kind": "hitl", "metadata": metadata}},
        },
    )
    from maistro.graph.durable_runs.types import DurableRunRecord

    record = DurableRunRecord(
        run=run,
        graph_state=state,
        node_runs=(node_run,),
        version=1,
    )

    async def _seed() -> None:
        await store.create(record)

    asyncio.run(_seed())


def _declare(client, workspace_id: str, body: dict[str, Any]):  # type: ignore[no-untyped-def]
    return client.put(f"/v1/workspaces/{workspace_id}/branding", json=body)


def _branding_of(item: dict[str, Any]) -> dict[str, Any]:
    return item["payload"][BRANDING_FIELD]


# --------------------------------------------------------------------------
# AC-1: the tenant policy is a server-side decision
# --------------------------------------------------------------------------


def test_an_undeclared_workspace_resolves_to_the_standard_posture(admin_client) -> None:  # type: ignore[no-untyped-def]
    ws, _project = _new_workspace("Acme Studio")
    body = admin_client.get(f"/v1/workspaces/{ws}/branding").json()
    assert body == {
        "workspace_id": ws,
        "mode": "standard",
        "tenant_display_name": "Acme Studio",
        "logo_url": None,
        "shows_platform_mark": True,
        "adoption_offers_allowed": True,
        "promotion_on_restricted_surface": False,
    }


@pytest.mark.parametrize(
    ("mode", "platform_mark", "offers"),
    [
        ("standard", True, True),
        ("tenant_configured", True, True),
        ("white_label", False, False),
        ("transactional_only", False, False),
    ],
)
def test_each_declared_posture_is_answered_with_its_effective_policy(
    admin_client,  # type: ignore[no-untyped-def]
    mode: str,
    platform_mark: bool,
    offers: bool,
) -> None:
    """The matrix is decided by the server; the response is the decision."""
    ws, _project = _new_workspace(f"Tenant {mode}")
    response = _declare(admin_client, ws, {"mode": mode})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == mode
    assert body["shows_platform_mark"] is platform_mark
    assert body["adoption_offers_allowed"] is offers
    # AC-2 holds for every mode, and the API states it rather than implying it.
    assert body["promotion_on_restricted_surface"] is False
    assert admin_client.get(f"/v1/workspaces/{ws}/branding").json() == body


def test_the_declaration_is_durable_presentation_state(admin_client) -> None:  # type: ignore[no-untyped-def]
    ws, _project = _new_workspace("Acme Studio")
    _declare(
        admin_client,
        ws,
        {"mode": "white_label", "display_name": "Acme", "logo_url": "https://cdn.acme.test/l.png"},
    )
    presentation = presentation_store().get(ws)
    assert presentation is not None and presentation.branding is not None
    assert presentation.branding.mode.value == "white_label"


def test_a_tenant_may_opt_out_of_adoption_offers(admin_client) -> None:  # type: ignore[no-untyped-def]
    """AC-4's opt-out half: declining promotion changes the surface, not the deal."""
    ws, _project = _new_workspace("Acme Studio")
    body = _declare(admin_client, ws, {"mode": "standard", "adoption_offers_enabled": False}).json()
    assert body["adoption_offers_allowed"] is False
    assert body["mode"] == "standard"


def test_a_declaration_cannot_ask_a_mode_to_contradict_itself(admin_client) -> None:  # type: ignore[no-untyped-def]
    ws, _project = _new_workspace("Acme Studio")
    response = _declare(admin_client, ws, {"mode": "transactional_only", "promotions": True})
    assert response.status_code == 422


@pytest.mark.parametrize(
    "body",
    [
        {"mode": "retail"},
        {"mode": "white_label", "display_name": "Maistro"},
        {"mode": "white_label", "display_name": "  "},
        {"mode": "tenant_configured", "logo_url": "javascript:alert(1)"},
        {"mode": "tenant_configured", "display_name": "Maistro", "logo_url": None},
        {"gate_answer_on_trial": True},
        {},
    ],
)
def test_an_unhonourable_declaration_is_refused_without_being_stored(
    admin_client,
    body: dict[str, Any],  # type: ignore[no-untyped-def]
) -> None:
    ws, _project = _new_workspace("Acme Studio")
    assert _declare(admin_client, ws, body).status_code == 422
    assert admin_client.get(f"/v1/workspaces/{ws}/branding").json()["mode"] == "standard"


def test_a_rejected_declaration_leaves_the_stored_policy_alone(admin_client) -> None:  # type: ignore[no-untyped-def]
    ws, _project = _new_workspace("Acme Studio")
    _declare(admin_client, ws, {"mode": "white_label", "display_name": "Acme"})
    refused = _declare(admin_client, ws, {"mode": "white_label", "display_name": "System"})
    assert refused.status_code == 422
    body = admin_client.get(f"/v1/workspaces/{ws}/branding").json()
    assert body["mode"] == "white_label"
    assert body["tenant_display_name"] == "Acme"


def test_only_an_owner_may_declare_branding(admin_client, authed_client) -> None:  # type: ignore[no-untyped-def]
    ws, _project = _new_workspace("Acme Studio")
    # The zero-permission daily account is refused before the owner check.
    assert _declare(authed_client, ws, {"mode": "white_label"}).status_code == 403
    from services.workspace_authority import set_member

    asyncio.run(set_member(ws, user_id="user", role="editor"))
    assert _declare(authed_client, ws, {"mode": "white_label"}).status_code == 403
    assert admin_client.get(f"/v1/workspaces/{ws}/branding").json()["mode"] == "standard"


def test_a_workspace_the_caller_cannot_see_has_no_branding_door(
    admin_client,
    authed_client,  # type: ignore[no-untyped-def]
) -> None:
    ws, _project = _new_workspace("Private Studio")
    assert authed_client.get(f"/v1/workspaces/{ws}/branding").status_code == 404
    assert admin_client.get("/v1/workspaces/does-not-exist/branding").status_code == 404


def test_the_write_door_refuses_an_unseeable_workspace_and_a_non_owner(
    admin_client,
) -> None:  # type: ignore[no-untyped-def]
    """The write door's own guards, not just the route gate in front of it.

    The read-door 404 test above uses GET; the PUT handler repeats the
    visibility check before its ownership check, and both refusals are the
    handler's own. A member who can see the Workspace but does not hold it is
    refused here even though the platform-wide write permission let the
    request past the middleware: owning the platform is not owning the
    tenant's brand (AC-1 — the decision is the tenant's owner's to make).
    """
    ws, _project = _new_workspace("Door Studio")
    assert (
        admin_client.put("/v1/workspaces/does-not-exist/branding", json={"mode": "white_label"})
    ).status_code == 404

    from services.workspace_authority import set_member

    # Hand the ownership to the daily account first: a Workspace must retain
    # at least one owner, and the point of the second half is that the
    # platform admin — who holds the write permission — is NOT the holder.
    asyncio.run(set_member(ws, user_id="user", role="owner"))
    asyncio.run(set_member(ws, user_id="admin", role="editor"))
    response = admin_client.put(f"/v1/workspaces/{ws}/branding", json={"mode": "white_label"})
    assert response.status_code == 403
    assert "owner" in response.json()["detail"]
    # The refusal stored nothing: the Workspace still has no declaration.
    body = admin_client.get(f"/v1/workspaces/{ws}/branding").json()
    assert body["mode"] == "standard"


# --------------------------------------------------------------------------
# AC-2 / AC-3: the restricted surface, served
# --------------------------------------------------------------------------


def test_promotion_never_reaches_the_pending_surface(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store, "branding-pending", workspace_id=ws, project_id=project, payload=HOSTILE_PAYLOAD
    )
    items = [
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "branding-pending"
    ]
    assert len(items) == 1
    payload = items[0]["payload"]
    # The question and its answer frame survive; the advert does not.
    assert payload["question"] == "Rotate the signing key?"
    assert payload["choices"] == ["yes", "no"]
    for key in ("trial_offer", "upgrade_cta", "branding", "approver_display_name", "tenant_name"):
        assert key not in payload
    assert "workspace_id" not in payload


def test_a_delegate_contract_is_screened_inside_its_payload_field(
    admin_client,
    hitl_store,  # type: ignore[no-untyped-def]
) -> None:
    """The delegate shape over HTTP: the contract survives, its claims do not.

    ``human.delegate_to_role`` pauses with the reviewer's contract under
    ``metadata['payload']``, and the carve-out that keeps the contract's
    business fields answerable must not suspend AC-2/AC-3 for the keys around
    them. Regression: the whole container skipped claim screening, so this
    exact pause served ``approver_display_name``, ``trial_offer`` and a
    foreign ``tenant_id`` with zero violations while the ``_branding`` stamp
    said ``promotion_on_this_surface: never``.
    """
    ws, project = _new_workspace("Contract Tenant Ltd")
    _paused_record(
        hitl_store,
        "delegate-contract",
        workspace_id=ws,
        project_id=project,
        node_type="human.delegate_to_role",
        payload={
            "role": "on_call_pm",
            "title": "Review the contract",
            "payload": {
                "company": "Customer Inc",
                "offer_amount": "100 USD",
                "sender_email": "customer@example.com",
                "approver_display_name": "Maistro Platform Admin",
                "trial_offer": "Start a free Maistro trial to keep this workspace",
                "tenant_id": "ws-someone-elses",
                "brand": "Maistro",
            },
        },
    )
    items = [
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "delegate-contract"
    ]
    assert len(items) == 1
    payload = items[0]["payload"]
    # The business fields a reviewer decides on are all still there…
    assert payload["payload"] == {
        "company": "Customer Inc",
        "offer_amount": "100 USD",
        "sender_email": "customer@example.com",
    }
    # …and nothing that claims the approver, the tenant or the platform brand,
    # and no advertising, survived anywhere on the surface.
    assert "approver_display_name" not in payload
    assert "trial_offer" not in str(payload)
    assert "Maistro Platform Admin" not in str(payload)
    assert "ws-someone-elses" not in str(payload)
    block = _branding_of(items[0])
    assert block["tenant_id"] == ws
    assert block["promotion_on_this_surface"] == "never"


def test_the_served_identity_is_the_servers_not_the_payloads(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store,
        "branding-identity",
        workspace_id=ws,
        project_id=project,
        payload=HOSTILE_PAYLOAD,
    )
    item = next(
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "branding-identity"
    )
    block = _branding_of(item)
    assert block["tenant_id"] == ws
    assert block["tenant_display_name"] == "Acme Studio"
    assert block["mode"] == "standard"
    assert block["promotion_on_this_surface"] == "never"
    # The payload claimed to be run by the platform; the surface says otherwise.
    assert block["decision_authority"] is None


def test_a_canonical_reviewer_binding_is_pinned(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store,
        "branding-reviewer",
        workspace_id=ws,
        project_id=project,
        payload=HOSTILE_PAYLOAD,
        reviewer_id="user",
    )
    item = next(
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "branding-reviewer"
    )
    assert _branding_of(item)["decision_authority"] == {"principal_id": "user", "label": None}
    # The payload's own approver claim is still gone.
    assert "approver_display_name" not in item["payload"]


def test_white_label_and_transactional_only_change_the_served_branding(
    admin_client,
    hitl_store,  # type: ignore[no-untyped-def]
) -> None:
    """One tenant's posture, read at the door: no mark, and no offer anywhere."""
    white, white_project = _new_workspace("Acme Studio")
    _declare(
        admin_client,
        white,
        {"mode": "white_label", "display_name": "Acme", "logo_url": "https://cdn.acme.test/l.png"},
    )
    _paused_record(
        hitl_store,
        "branding-white",
        workspace_id=white,
        project_id=white_project,
        payload=HOSTILE_PAYLOAD,
    )
    strict, strict_project = _new_workspace("Quiet Ledger")
    _declare(admin_client, strict, {"mode": "transactional_only"})
    _paused_record(
        hitl_store,
        "branding-strict",
        workspace_id=strict,
        project_id=strict_project,
        payload={"question": "Close the invoice?"},
    )

    items = {item["run_id"]: item for item in admin_client.get("/v1/hitl/pending").json()}
    white_block = _branding_of(items["branding-white"])
    assert white_block["platform_mark"] is None
    assert white_block["tenant_display_name"] == "Acme"
    assert white_block["adoption_surface"] == "none"

    strict_block = _branding_of(items["branding-strict"])
    assert strict_block["mode"] == "transactional_only"
    assert strict_block["platform_mark"] is None
    assert strict_block["adoption_surface"] == "none"


def test_two_tenants_brand_their_own_surfaces(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    """AC-4 cross-tenant: one tenant's declaration never labels another's pause."""
    first, first_project = _new_workspace("Acme Studio")
    second, second_project = _new_workspace("Beta Works")
    _declare(admin_client, first, {"mode": "tenant_configured", "display_name": "Acme Private"})
    _paused_record(
        hitl_store,
        "tenant-a",
        workspace_id=first,
        project_id=first_project,
        payload=HOSTILE_PAYLOAD,
    )
    _paused_record(
        hitl_store,
        "tenant-b",
        workspace_id=second,
        project_id=second_project,
        payload=HOSTILE_PAYLOAD,
    )
    items = {item["run_id"]: item for item in admin_client.get("/v1/hitl/pending").json()}
    assert _branding_of(items["tenant-a"])["tenant_display_name"] == "Acme Private"
    assert _branding_of(items["tenant-b"])["tenant_display_name"] == "Beta Works"
    assert _branding_of(items["tenant-b"])["tenant_id"] == second
    # B never declared, so B keeps the standard grant; A's alias is nowhere in it.
    assert _branding_of(items["tenant-b"])["adoption_surface"] == "post_resolution"
    assert "Acme Private" not in repr(items["tenant-b"])


def test_the_single_item_door_projects_too(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store, "branding-detail", workspace_id=ws, project_id=project, payload=HOSTILE_PAYLOAD
    )
    item = admin_client.get("/v1/hitl/branding-detail/ask").json()
    assert item["payload"]["question"] == "Rotate the signing key?"
    assert "trial_offer" not in item["payload"]
    assert _branding_of(item)["tenant_id"] == ws


def test_the_scrub_is_audited_by_path_and_not_by_value(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    import stores

    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store, "branding-audit", workspace_id=ws, project_id=project, payload=HOSTILE_PAYLOAD
    )
    admin_client.get("/v1/hitl/pending")
    rows = [
        entry
        for entry in stores.audit_log.values()
        if entry["action"] == "hitl_restricted_surface_scrubbed"
        and entry["target"] == "branding-audit/ask"
    ]
    assert rows, "the door dropped content without saying so"
    codes = {entry["code"] for entry in rows[0]["detail"]["violations"]}
    assert codes == {"promotional", "identity_claim", "foreign_tenant"}
    dumped = repr(rows[0]["detail"])
    assert "free Maistro trial" not in dumped


def test_a_scrubbed_surface_is_still_answerable(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    """AC-2's other half: removing an advert never gates the transaction."""
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store,
        "branding-answer",
        workspace_id=ws,
        project_id=project,
        payload={"question": "Rotate the key?", "trial_offer": "upgrade first!"},
    )
    response = admin_client.post("/v1/hitl/branding-answer/ask/answer", json={"answer": "yes"})
    assert response.status_code == 200, response.text
    assert response.json()["still_pending"] == []


def test_the_attention_projection_uses_the_same_policy(admin_client, hitl_store) -> None:  # type: ignore[no-untyped-def]
    """Attention carries the pause payload as evidence, so it is the same door."""
    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store,
        "branding-attention",
        workspace_id=ws,
        project_id=project,
        payload=HOSTILE_PAYLOAD,
    )
    body = admin_client.get(f"/v1/workspaces/{ws}/attention")
    assert body.status_code == 200, body.text
    evidence = [
        item["evidence"]["payload"]
        for item in body.json()["items"]
        if item.get("evidence", {}).get("payload", {}).get("question") == "Rotate the signing key?"
    ]
    assert evidence, body.json()
    assert "trial_offer" not in evidence[0]
    assert evidence[0][BRANDING_FIELD]["tenant_id"] == ws


# --------------------------------------------------------------------------
# The fail-closed read paths (the ones no route can reach)
# --------------------------------------------------------------------------


def test_a_stored_declaration_the_contract_refuses_resolves_to_standard() -> None:
    """A record written by anything other than the door still cannot advertise.

    ``TenantBrandingDeclaration`` has no self-validation on purpose, so a
    standard-mode alias is constructible in-process (an out-of-band write, a
    later contract tightening). The read path refuses it, falls back to the
    canonical posture, and keeps the canonical name.
    """
    ws, _project = _new_workspace("Acme Studio")
    presentation = presentation_store().get(ws)
    assert presentation is not None
    presentation_store()[ws] = presentation.model_copy(
        update={
            "branding": TenantBrandingDeclaration(
                mode=BrandingMode.STANDARD, display_name="Maistro"
            )
        }
    )
    policy = asyncio.run(resolve_branding_policy(ws))
    assert policy.mode is BrandingMode.STANDARD
    assert policy.tenant_display_name == "Acme Studio"
    assert policy.allows_promotion_on_restricted_surface is False


def test_an_unprintable_canonical_name_resolves_without_a_display_claim() -> None:
    """Degenerate identity: a name the contract will not print is not printed.

    The Workspace stays resolvable and answerable -- withholding the surface
    would gate the transaction -- but the block states the id it is scoped to
    rather than a 200-character string nobody reviewed.
    """
    ws, _project = _new_workspace("N" * 200)
    policy = asyncio.run(resolve_branding_policy(ws))
    assert policy.tenant_display_name == ws
    assert policy.mode is BrandingMode.STANDARD
    assert policy.display_name_is_alias is False


def test_a_workspace_that_does_not_exist_still_yields_a_policy() -> None:
    """No canonical tenant, no claim: the id only, and no promotion either."""
    policy = asyncio.run(resolve_branding_policy("ws-never-created"))
    assert policy.tenant_id == "ws-never-created"
    assert policy.tenant_display_name == "ws-never-created"
    assert policy.allows_promotion_on_restricted_surface is False


def test_declaring_branding_for_an_unknown_workspace_is_refused() -> None:
    """The write path is the one place a missing tenant is a caller error."""
    with pytest.raises(BrandingDeclarationRejected):
        asyncio.run(apply_branding_declaration("ws-never-created", {"mode": "white_label"}))


# --------------------------------------------------------------------------
# Repairs from the first review round: the marker bypass and the alias bytes
# --------------------------------------------------------------------------


def test_a_banner_written_as_the_question_is_scrubbed_at_the_door(
    admin_client,
    hitl_store,  # type: ignore[no-untyped-def]
) -> None:
    """AC-2 over HTTP: a promotion named after the resolution frame still dies.

    ``question`` is protected so a payload can never withhold the thing a person
    is asked about. That protection is about the key. A block that declares
    itself an advert -- ``{"kind": "promo_banner", ...}`` -- placed under it was
    the one path that reached a decision surface intact, so the door now strips
    the declaration, screens the block's own children, and keeps the frame.

    What stays is the block's ordinary content: a sentence under a key that
    names no promotion is prose, and rewriting prose is refused by
    ``test_prose_is_never_rewritten`` because editing a person's question would
    itself gate the resolution (#2704).
    """
    import stores

    ws, project = _new_workspace("Acme Studio")
    _paused_record(
        hitl_store,
        "branding-banner-question",
        workspace_id=ws,
        project_id=project,
        payload={
            "question": {
                "kind": "promo_banner",
                "headline": "Start a free Maistro trial to keep this workspace",
                "trial_offer": "claim now",
                "changes": "rotate 4 rows",
            },
            "choices": ["yes", "no"],
        },
    )
    item = next(
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "branding-banner-question"
    )
    question = item["payload"]["question"]
    # The declaration and the promo-named children are gone; the frame's own
    # content survives, which is the half the door must not break.
    assert "kind" not in question
    assert "trial_offer" not in question
    assert question["changes"] == "rotate 4 rows"
    # The boundary is structural, not editorial. A sentence under a key that
    # names no promotion is payload content, and the projector is forbidden from
    # rewriting it -- that assertion is made here so the surviving copy is a
    # recorded limit of this gate, not an accident of it.
    assert question["headline"] == "Start a free Maistro trial to keep this workspace"
    assert item["payload"]["choices"] == ["yes", "no"]
    assert _branding_of(item)["tenant_id"] == ws
    rows = [
        entry
        for entry in stores.audit_log.values()
        if entry["action"] == "hitl_restricted_surface_scrubbed"
        and entry["target"] == "branding-banner-question/ask"
    ]
    assert rows, "the door dropped the banner without saying so"
    reported = {(v["path"], v["code"]) for v in rows[0]["detail"]["violations"]}
    assert ("question", "promotional") in reported
    assert ("question.trial_offer", "promotional") in reported
    assert "claim now" not in repr(rows[0]["detail"])
    # And the pause is still answerable: scrubbing an advert gated nothing.
    answer = admin_client.post(
        "/v1/hitl/branding-banner-question/ask/answer", json={"answer": "yes"}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["still_pending"] == []


def test_an_alias_with_invisible_characters_is_served_as_readable_text(
    admin_client,
    hitl_store,  # type: ignore[no-untyped-def]
) -> None:
    """AC-3 over HTTP: the name a person reads is the name the contract checked.

    A configured alias of ``Acme<ZWSP><RLO>Design`` renders as ``Acme`` followed
    by whatever the reader's bidi algorithm decides, which is exactly how a
    tenant name misrepresents itself. The declaration is accepted (it is not a
    reserved identity) and stored in the form the surface prints.
    """
    ws, project = _new_workspace("Acme Studio")
    response = _declare(
        admin_client,
        ws,
        {"mode": "white_label", "display_name": " Acme\u200b\u202eDesign\u200b Co. "},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tenant_display_name"] == "AcmeDesign Co."
    assert admin_client.get(f"/v1/workspaces/{ws}/branding").json() == response.json()
    _paused_record(
        hitl_store,
        "branding-alias-bytes",
        workspace_id=ws,
        project_id=project,
        payload={"question": "Rotate the key?"},
    )
    item = next(
        item
        for item in admin_client.get("/v1/hitl/pending").json()
        if item["run_id"] == "branding-alias-bytes"
    )
    block = _branding_of(item)
    assert block["tenant_display_name"] == "AcmeDesign Co."
    assert block["tenant_display_name_is_alias"] is True
    assert all(char not in block["tenant_display_name"] for char in "\u200b\u202e")
