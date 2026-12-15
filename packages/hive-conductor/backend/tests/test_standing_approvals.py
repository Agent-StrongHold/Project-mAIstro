"""Standing approvals (D5 earned trust): projection, audited store, flag-gated enforcement.

Driven against the canonical in-memory ApprovalStore/BindingStore and the real
governed Invocation service, not mocks: offers must come from settled human
decisions, grants must be explicit audited records, and enforcement must never
apply when the flag is off or the effect is irreversible/destructive.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
import stores
from services import standing_approvals as sa
from services.model_store import JsonStore
from services.workspace_authority import create_workspace

from maistro.capabilities.approval_store import (
    ApprovalStatus,
    DurableApproval,
    InMemoryApprovalStore,
)
from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import InMemoryBindingStore
from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context
from maistro.capabilities.governed_invocation import (
    InvocationApprovalPending,
    InvocationPolicyContext,
)
from maistro.capabilities.slots.approval import ApprovalRequest
from maistro.policy.types import Decision, PolicyVerdict

_T0 = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
_WS = "ws-standing"
_TOOL = "web_search"  # host contract resolves it as internal (eligible)


@pytest.fixture(autouse=True)
def _isolated_stores(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:
    monkeypatch.setattr(sa, "grant_store", JsonStore("standing_approvals_test"))
    monkeypatch.setattr(sa, "decline_store", JsonStore("standing_approval_declines_test"))
    monkeypatch.delenv(sa.ENFORCEMENT_ENV, raising=False)
    audits: list[tuple[str, Any]] = []
    monkeypatch.setattr(
        sa, "_audit", lambda action, actor, target, detail: audits.append((action, detail))
    )
    return audits


def _binding(
    *, effect: str = "mutate", tool: str = _TOOL, node: str = "n1", **extra: Any
) -> Binding:
    return Binding(
        binding_id=f"legacy-tool:{_WS}:p:{node}:{tool}:{effect}:{sorted(extra.items())}",
        workspace_id=_WS,
        project_id="p",
        node_id=node,
        capability=f"legacy_tool:{tool}",
        config={"effect": effect, **extra},
    )


def _decided(
    binding: Binding,
    index: int,
    *,
    approved: bool = True,
    actor: str = "alice",
    revoked: bool = False,
) -> DurableApproval:
    resolved_at = _T0 + timedelta(minutes=index)
    return DurableApproval(
        request=ApprovalRequest(
            action=sa.action_kind_for(binding),
            params={"binding_id": binding.binding_id},
            tier="policy",
            requester=f"node-run-{index}",
            request_id=f"req-{binding.binding_id}-{index}",
        ),
        workspace_id=_WS,
        project_id="p",
        run_id=f"run-{index}",
        node_run_id=f"node-run-{index}",
        attempt_id="attempt-1",
        binding_id=binding.binding_id,
        effect_key=f"legacy-tool:{_TOOL}",
        status=ApprovalStatus.APPROVED if approved else ApprovalStatus.DENIED,
        actor=actor,
        created_at=resolved_at - timedelta(seconds=30),
        resolved_at=resolved_at,
        revoked_at=resolved_at if revoked else None,
        revoked_by=actor if revoked else "",
    )


async def _history(
    binding: Binding, decisions: list[dict[str, Any]]
) -> tuple[InMemoryApprovalStore, InMemoryBindingStore]:
    approvals = InMemoryApprovalStore()
    bindings = InMemoryBindingStore()
    await bindings.put(binding)
    for index, terms in enumerate(decisions):
        await approvals.create(_decided(binding, index, **terms))
    return approvals, bindings


async def _offers(approvals: Any, bindings: Any, **kw: Any) -> list[dict[str, Any]]:
    return await sa.list_offers(
        approvals, bindings, workspace_id=_WS, principal=kw.pop("principal", "alice"), **kw
    )


# --- projection --------------------------------------------------------------


async def test_three_consecutive_approvals_earn_one_offer() -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {}])
    assert await _offers(approvals, bindings) == []

    await approvals.create(_decided(binding, 2))
    offers = await _offers(approvals, bindings)
    assert len(offers) == 1
    offer = offers[0]
    assert offer["action_kind"] == f"invoke:legacy_tool:{_TOOL}"
    assert offer["tool_digest"] == sa.tool_digest(binding)
    assert offer["consecutive_approvals"] == 3
    assert len(offer["evidence_request_ids"]) == 3


async def test_a_denial_resets_the_streak_and_only_later_approvals_count() -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {}, {}, {"approved": False}, {}, {}])
    assert await _offers(approvals, bindings) == []
    await approvals.create(_decided(binding, 6))
    [offer] = await _offers(approvals, bindings)
    assert offer["consecutive_approvals"] == 3


async def test_a_withdrawn_approval_breaks_the_streak() -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {}, {"revoked": True}])
    assert await _offers(approvals, bindings) == []


async def test_only_the_principals_own_decisions_count() -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {"actor": "bob"}, {}, {"actor": "bob"}])
    assert await _offers(approvals, bindings) == []
    assert await _offers(approvals, bindings, principal="bob") == []


async def test_an_updated_tool_neither_continues_a_streak_nor_inherits_a_grant() -> None:
    old = _binding()
    approvals, bindings = await _history(old, [{}, {}, {}])
    [offer] = await _offers(approvals, bindings)
    sa.grant_standing_approval(
        [offer],
        workspace_id=_WS,
        principal="alice",
        action_kind=offer["action_kind"],
        digest=offer["tool_digest"],
    )
    updated = _binding(region="eu")  # same name, different definition
    assert sa.tool_digest(updated) != sa.tool_digest(old)
    assert (
        sa.active_grant(_WS, "alice", sa.action_kind_for(updated), sa.tool_digest(updated)) is None
    )
    await bindings.put(updated)
    await approvals.create(_decided(updated, 10))
    streaks = {
        s.tool_digest: s.consecutive_approvals
        for s in await sa.decision_streaks(approvals, bindings, workspace_id=_WS, principal="alice")
    }
    assert streaks[sa.tool_digest(updated)] == 1


def test_the_digest_tracks_the_host_contract(monkeypatch: pytest.MonkeyPatch) -> None:
    binding = _binding()
    before = sa.tool_digest(binding)
    import services.governed_tools as governed_tools

    real = governed_tools.hive_tool_contract

    def bumped(name: str) -> Any:
        contract = real(name)
        return SimpleNamespace(**{**contract.__dict__, "policy_version": "v-next"})

    monkeypatch.setattr(governed_tools, "hive_tool_contract", bumped)
    assert sa.tool_digest(binding) != before
    # Node placement is not part of the identity: the same tool at another
    # node is the same action.
    monkeypatch.setattr(governed_tools, "hive_tool_contract", real)
    assert sa.tool_digest(_binding(node="n2")) == before


async def test_destructive_and_unregistered_actions_are_never_offered() -> None:
    for binding in (_binding(effect="destroy"), _binding(tool="git_push")):
        approvals, bindings = await _history(binding, [{}, {}, {}, {}])
        assert await _offers(approvals, bindings) == [], binding.capability


# --- grant / decline / revoke ------------------------------------------------


async def test_not_now_quiets_the_offer_for_thirty_days(_isolated_stores: list) -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {}, {}])
    [offer] = await _offers(approvals, bindings)
    sa.decline_offer(
        workspace_id=_WS,
        principal="alice",
        action_kind=offer["action_kind"],
        digest=offer["tool_digest"],
        now=_T0,
    )
    assert _isolated_stores[-1][0] == "standing_approval.offer_declined"
    assert await _offers(approvals, bindings, now=_T0 + timedelta(days=29)) == []
    assert len(await _offers(approvals, bindings, now=_T0 + timedelta(days=31))) == 1


async def test_grant_is_audited_requires_a_current_offer_and_revoke_is_audited(
    _isolated_stores: list,
) -> None:
    binding = _binding()
    approvals, bindings = await _history(binding, [{}, {}])
    digest = sa.tool_digest(binding)
    kind = sa.action_kind_for(binding)
    with pytest.raises(sa.StandingApprovalError):
        sa.grant_standing_approval(
            await _offers(approvals, bindings),
            workspace_id=_WS,
            principal="alice",
            action_kind=kind,
            digest=digest,
        )
    assert _isolated_stores == []

    await approvals.create(_decided(binding, 2))
    grant = sa.grant_standing_approval(
        await _offers(approvals, bindings),
        workspace_id=_WS,
        principal="alice",
        action_kind=kind,
        digest=digest,
    )
    assert _isolated_stores[-1][0] == "standing_approval.granted"
    assert _isolated_stores[-1][1]["enforcement_enabled"] is False
    assert grant["evidence_request_ids"]
    assert sa.list_grants(_WS, "alice") == [grant]
    assert sa.list_grants(_WS, "bob") == []
    # A live grant answers the offer.
    assert await _offers(approvals, bindings) == []

    with pytest.raises(sa.StandingApprovalNotFound):
        sa.revoke_standing_approval(grant["id"], principal="bob")
    revoked = sa.revoke_standing_approval(grant["id"], principal="alice")
    assert revoked["revoked_by"] == "alice" and revoked["revoked_at"]
    assert _isolated_stores[-1][0] == "standing_approval.revoked"
    assert sa.active_grant(_WS, "alice", kind, digest) is None
    assert sa.list_grants(_WS, "alice") == []
    assert sa.list_grants(_WS, "alice", include_revoked=True)[0]["id"] == grant["id"]
    # Revoking is an answer: the offer does not immediately return.
    assert await _offers(approvals, bindings) == []
    # Idempotent: a second revoke changes nothing and writes no audit row.
    before = len(_isolated_stores)
    assert sa.revoke_standing_approval(grant["id"], principal="alice") == revoked
    assert len(_isolated_stores) == before


# --- enforcement ---------------------------------------------------------------


async def _grant_for(binding: Binding, principal: str = "alice") -> dict[str, Any]:
    approvals, bindings = await _history(binding, [{"actor": principal}] * 3)
    offers = await _offers(approvals, bindings, principal=principal)
    return sa.grant_standing_approval(
        offers,
        workspace_id=_WS,
        principal=principal,
        action_kind=sa.action_kind_for(binding),
        digest=sa.tool_digest(binding),
    )


def _ctx() -> InvocationPolicyContext:
    return InvocationPolicyContext(
        run_id="run-x", node_run_id="nr-x", attempt_id="a-x", effect_key="legacy-tool:x"
    )


def _request(reversibility: str = "internal") -> dict[str, Any]:
    return {"_tool_name": _TOOL, "_tool_reversibility": reversibility, "task": "t"}


async def test_enforcement_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    binding = _binding()
    await _grant_for(binding)
    assert sa.enforcement_enabled() is False
    evaluate = sa.with_standing_approvals(binding_scope_policy, actor_id="alice")
    verdict = await evaluate(binding, _request(), _ctx())
    assert verdict.decision is Decision.REQUIRE_APPROVAL


async def test_enforcement_substitutes_only_for_eligible_owned_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(sa.ENFORCEMENT_ENV, "1")
    binding = _binding()
    grant = await _grant_for(binding)
    evaluate = sa.with_standing_approvals(binding_scope_policy, actor_id="alice")

    allowed = await evaluate(binding, _request(), _ctx())
    assert allowed.decision is Decision.ALLOW
    assert allowed.rule == "standing_approval"
    assert grant["id"] in allowed.reason

    # Never for irreversible effects, unknown reversibility, or another principal.
    assert (await evaluate(binding, _request("irreversible"), _ctx())).decision is (
        Decision.REQUIRE_APPROVAL
    )
    assert (await evaluate(binding, {"task": "t"}, _ctx())).decision is Decision.REQUIRE_APPROVAL
    other = sa.with_standing_approvals(binding_scope_policy, actor_id="bob")
    assert (await other(binding, _request(), _ctx())).decision is Decision.REQUIRE_APPROVAL
    # A different tool version is not covered.
    assert (await evaluate(_binding(region="eu"), _request(), _ctx())).decision is (
        Decision.REQUIRE_APPROVAL
    )

    # Separation of duties and step-up floors are never waived.
    async def strict(*_: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, require_distinct_approver=True)

    async def stepped(*_: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.REQUIRE_APPROVAL, required_assurance="mfa")

    for inner in (strict, stepped):
        wrapped = sa.with_standing_approvals(inner, actor_id="alice")
        assert (await wrapped(binding, _request(), _ctx())).decision is Decision.REQUIRE_APPROVAL

    # DENY is never widened.
    async def deny(*_: Any) -> PolicyVerdict:
        return PolicyVerdict(Decision.DENY, reason="no")

    assert (
        await sa.with_standing_approvals(deny, actor_id="alice")(binding, _request(), _ctx())
    ).decision is Decision.DENY

    sa.revoke_standing_approval(grant["id"], principal="alice")
    assert (await evaluate(binding, _request(), _ctx())).decision is Decision.REQUIRE_APPROVAL


async def test_destroy_effects_are_never_waived(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(sa.ENFORCEMENT_ENV, "1")
    binding = _binding(effect="destroy")
    record = {
        "id": "forged",
        "workspace_id": _WS,
        "principal": "alice",
        "action_kind": sa.action_kind_for(binding),
        "tool_digest": sa.tool_digest(binding),
        "revoked_at": None,
    }
    sa.grant_store["forged"] = record  # even a row written around the offer gate
    evaluate = sa.with_standing_approvals(binding_scope_policy, actor_id="alice")
    assert (await evaluate(binding, _request(), _ctx())).decision is Decision.REQUIRE_APPROVAL


async def test_governed_invocation_runs_without_parking_only_when_flag_and_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    effects = new_effect_context(
        policy_evaluator=binding_scope_policy, approval_store=InMemoryApprovalStore()
    )
    binding = await effects.bindings.put(_binding())

    from services.legacy_dag_node import _LegacyToolProvider

    provider = _LegacyToolProvider(_TOOL)

    async def resolve(_b: Binding) -> Any:
        return provider

    async def execute(_p: Any, _r: Any) -> str:
        return "done"

    async def invoke(service: Any, run: str) -> Any:
        return await service.invoke(
            binding=binding,
            run_id=run,
            node_run_id=f"{run}-nr",
            attempt_id=f"{run}-a",
            effect_key=f"legacy-tool:{_TOOL}",
            request=_request(),
            resolver=resolve,
            executor=execute,
            actor_id="alice",
        )

    await _grant_for(binding)
    # Flag off: the wrapper is the same service and the effect parks.
    assert sa.governed_with_standing_approvals(effects.invocations, actor_id="alice") is (
        effects.invocations
    )
    with pytest.raises(InvocationApprovalPending):
        await invoke(effects.invocations, "run-off")

    monkeypatch.setenv(sa.ENFORCEMENT_ENV, "true")
    service = sa.governed_with_standing_approvals(effects.invocations, actor_id="alice")
    invocation = await invoke(service, "run-on")
    assert invocation.result == "done"
    decisions = [
        event.payload
        for event in effects.event_store._events_by_id.values()
        if event.type == "capability.invocation.policy_decision" and event.run_id == "run-on"
    ]
    assert [d["rule"] for d in decisions] == ["standing_approval"]
    assert [d["decision"] for d in decisions] == [Decision.ALLOW.value]


# --- routes ------------------------------------------------------------------


async def _workspace(owner: str, name: str) -> str:
    workspace = await create_workspace(
        creator_user_id=owner,
        name=name,
        persona_template_id="default",
        checklist=[],
        theme_id="default",
        voice_tone_override=None,
    )
    return workspace.id


async def test_routes_offer_grant_decline_revoke(
    admin_client: Any, authed_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    import routes.standing_approvals as routes_sa

    ws = await _workspace("admin", "Standing approvals")
    binding = _binding().model_copy(update={"workspace_id": ws})
    approvals = InMemoryApprovalStore()
    bindings = InMemoryBindingStore()
    await bindings.put(binding)
    for index in range(3):
        await approvals.create(
            _decided(binding, index, actor="admin").model_copy(update={"workspace_id": ws})
        )
    monkeypatch.setattr(
        routes_sa,
        "live_capability_effects",
        lambda: SimpleNamespace(approval_store=approvals, bindings=bindings),
    )

    listed = admin_client.get("/v1/standing-approvals/offers", params={"workspace_id": ws})
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["enforcement_enabled"] is False and body["offer_streak_min"] == 3
    [offer] = body["offers"]
    ref = {
        "workspace_id": ws,
        "action_kind": offer["action_kind"],
        "tool_digest": offer["tool_digest"],
    }

    # A non-member sees nothing; an unelevated principal cannot opt in.
    assert (
        authed_client.get("/v1/standing-approvals/offers", params={"workspace_id": ws}).status_code
        == 404
    )
    assert authed_client.post("/v1/standing-approvals/grants", json=ref).status_code == 403
    # A digest nobody earned is refused.
    forged = {**ref, "tool_digest": "0" * 64}
    assert admin_client.post("/v1/standing-approvals/grants", json=forged).status_code == 409

    granted = admin_client.post("/v1/standing-approvals/grants", json=ref)
    assert granted.status_code == 200, granted.text
    grant_id = granted.json()["grant"]["id"]
    mine = admin_client.get("/v1/standing-approvals", params={"workspace_id": ws}).json()["items"]
    assert [g["id"] for g in mine] == [grant_id]
    assert (
        admin_client.get("/v1/standing-approvals/offers", params={"workspace_id": ws}).json()[
            "offers"
        ]
        == []
    )

    assert authed_client.post(f"/v1/standing-approvals/{grant_id}/revoke").status_code == 404
    revoked = admin_client.post(f"/v1/standing-approvals/{grant_id}/revoke")
    assert revoked.status_code == 200 and revoked.json()["grant"]["revoked_by"] == "admin"

    declined = admin_client.post("/v1/standing-approvals/offers/decline", json=ref)
    assert declined.status_code == 200
    assert declined.json()["declined"]["quiet_until"]


def test_grant_route_is_registered_in_the_permission_policy() -> None:
    from services.authorization import required_permission

    assert required_permission("POST", "/v1/standing-approvals/grants") == "dags.write"
    assert required_permission("POST", "/v1/standing-approvals/abc123/revoke") is None
    assert required_permission("POST", "/v1/standing-approvals/offers/decline") is None


def test_stores_are_registered_for_persistence() -> None:
    assert any(
        store is sa.grant_store or store._store_name == sa.GRANTS_STORE
        for store in stores._all_json_stores
    )
