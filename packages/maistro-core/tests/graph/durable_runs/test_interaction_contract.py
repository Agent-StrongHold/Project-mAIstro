"""Canonical asynchronous interaction contract (M3-A1, #2705).

Positive and negative coverage for the typed interaction contract over
canonical durable HITL pauses: internal/external humans and the callback
seams, round-trips of the existing human node kinds through the real
executor, invalid schema rejection, the single canonical settlement
authority, and branch independence with the canonical timeout/cancel
contract.
"""

from __future__ import annotations

import contextlib
import pathlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, ValidationError

import maistro.graph.durable_runs as maistro_durable_runs
import maistro.graph.nodes.base as node_base
from maistro.capabilities.governed_invocation import InvocationApprovalPending
from maistro.graph.durable_runs import (
    ExtensionCallbackRecipient,
    ExternalHumanRecipient,
    InMemoryDurableRunStore,
    InteractionAssurance,
    InteractionAssuranceFloor,
    InteractionAudience,
    InteractionContinuation,
    InteractionKind,
    InteractionRequest,
    InteractionResolutionError,
    InteractionResolutionSchema,
    InteractionSchemaError,
    InteractionSettlementRoutingError,
    InteractionStateError,
    InternalHumanRecipient,
    RunStatus,
    SqliteDurableRunStore,
    canonical_resolution_for_kind,
    declare_interaction,
    expire_hitl_pauses,
    interaction_request_from_pause,
    parse_interaction_recipient,
    pause_metadata,
    pause_reason_for_kind,
    redirect_fence,
    register_callback_reason,
    resume_durable_graph,
    run_durable_graph,
    settle_interaction,
)
from maistro.graph.durable_runs.hitl import HitlSettlementError
from maistro.graph.durable_runs.interaction import (
    _INTERACTION_KIND_FOR_REASON,
    _PAUSE_REASON_FOR_KIND,
    _REGISTERED_CALLBACK_REASONS,
    assurance_floor_at_least,
)
from maistro.graph.durable_runs.types import DurableRunRecord
from maistro.graph.nodes import BaseNode, NodeContext, get_node, register_node
from maistro.graph.nodes.base import (
    PAUSE_AWAITING_HUMAN_ANSWER,
    PAUSE_AWAITING_HUMAN_APPROVAL,
    PAUSE_AWAITING_HUMAN_DECISION,
    PAUSE_AWAITING_REMOTE_DELEGATION,
    RESUME_ON_ANSWER,
    pause_until,
    register_pause_reason,
)
from maistro.graph.nodes.capability_effect import invoke_capability_effect
from maistro.graph.nodes.human_delegate_to_role import HumanDelegateToRoleNode
from maistro.runs.lifecycle import transition_node_run
from maistro.runs.model import NodeRun
from maistro.testing import DEFAULT_TEST_ACTOR_PRINCIPAL_ID

from .._canonical_helpers import (
    durable_record,
    graph_from_dag,
    hitl_authorization,
    run_legacy_dag_fixture,
)

_AUTHORIZATION = hitl_authorization()

#: ADR-120826-b7f4 declares `contracts: [behavioral]`, and ADR-032's cross-check
#: (`scripts/check-contract-markers.py`) requires the claim to name a test that
#: carries the marker. These cases execute the contract against the real
#: durable executor rather than only constructing records, which is the
#: behavioural half of what it claims.
pytestmark = [pytest.mark.contract("behavioral")]
_WORKSPACE = "test-workspace"
_T0 = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
_DEADLINE = _T0 + timedelta(hours=1)


def _internal(principal: str = "alice") -> InternalHumanRecipient:
    return InternalHumanRecipient(principal=principal, workspace_id=_WORKSPACE)


def _external(subject: str = "ext:pat@example.com") -> ExternalHumanRecipient:
    return ExternalHumanRecipient(subject_ref=subject)


def _callback(
    audience: InteractionAudience = InteractionAudience.AGENT_CALLBACK,
) -> ExtensionCallbackRecipient:
    return ExtensionCallbackRecipient(
        audience=audience,
        seam="test.sessions",
        callback_ref="session-42",
    )


def _node_run_at(run_id: str, node_id: str, status: RunStatus) -> NodeRun:
    """A NodeRun transitioned to ``status`` through the canonical lifecycle."""
    node_run = NodeRun(run_id=run_id, node_id=node_id, ordinal=1)
    node_run = transition_node_run(node_run, RunStatus.QUEUED)
    node_run = transition_node_run(node_run, RunStatus.RUNNING)
    node_run = transition_node_run(node_run, RunStatus.PAUSED)
    if status is not RunStatus.PAUSED:
        node_run = transition_node_run(node_run, status)
    return node_run


def _pause_entry(reason: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "hitl",
        "metadata": {"paused_reason": reason, **payload},
        "resume_at": _DEADLINE.isoformat(),
    }


def _paused_interaction_record(
    run_id: str,
    node_id: str,
    kind: str,
    reason: str,
    payload: dict[str, Any],
    *,
    pause_kind: str = "hitl",
    node_status: RunStatus = RunStatus.PAUSED,
) -> DurableRunRecord:
    entry = _pause_entry(reason, payload)
    entry["kind"] = pause_kind
    record = durable_record(
        {
            "id": f"dag-{run_id}",
            "entry_node": node_id,
            "nodes": [{"id": node_id, "kind": kind}],
            "edges": [],
        },
        run_id=run_id,
        status=RunStatus.PAUSED,
        active_node_id=node_id,
        node_runs=(_node_run_at(run_id, node_id, node_status),),
        metadata={
            "initial_inputs": {},
            "hitl_answers": {},
            "pauses": {node_id: entry},
            "pause": entry,
        },
    )
    return record


# ---------------------------------------------------------------------------
# AC1: internal/external humans and the callback seams are one contract.
# ---------------------------------------------------------------------------


_CANONICAL_HUMAN_KINDS = (
    (InteractionKind.QUESTION, "human.ask_question", node_base.PAUSE_AWAITING_HUMAN_ANSWER),
    (InteractionKind.APPROVAL, "human.approve_draft", node_base.PAUSE_AWAITING_HUMAN_APPROVAL),
    (InteractionKind.REVIEW, "human.review_and_edit", node_base.PAUSE_AWAITING_HUMAN_REVIEW),
    (InteractionKind.DECISION, "human.fence_decision", PAUSE_AWAITING_HUMAN_DECISION),
    (
        InteractionKind.ROLE_DELEGATION,
        "human.delegate_to_role",
        node_base.PAUSE_AWAITING_ROLE_DELEGATE,
    ),
)


@pytest.mark.parametrize(
    ("kind", "node_kind", "reason"),
    _CANONICAL_HUMAN_KINDS,
    ids=[case[0].value for case in _CANONICAL_HUMAN_KINDS],
)
def test_canonical_human_pause_derives_typed_interaction(
    kind: InteractionKind,
    node_kind: str,
    reason: str,
) -> None:
    """Every canonical human pause projects onto the one typed contract."""
    payload = {"title": "Signal review", "timeout_seconds": 3600}
    record = _paused_interaction_record("run-derive", "gate", node_kind, reason, payload)

    request = interaction_request_from_pause(record, "gate", recipient=_internal())

    assert request.kind is kind
    assert request.audience is InteractionAudience.INTERNAL_HUMAN
    assert request.payload == payload
    assert request.deadline == _DEADLINE
    assert request.continuation == InteractionContinuation(run_id="run-derive", node_id="gate")
    assert request.interaction_id == "run-derive:gate"
    assert request.assurance.floor is InteractionAssuranceFloor.AUTHENTICATED
    assert request.resolution is canonical_resolution_for_kind(kind)


def test_external_human_recipient_sets_the_same_contract() -> None:
    """An external human is addressed by the same contract, with declared assurance."""
    record = _paused_interaction_record(
        "run-external",
        "gate",
        "human.approve_draft",
        node_base.PAUSE_AWAITING_HUMAN_APPROVAL,
        {"title": "External approval"},
    )

    request = interaction_request_from_pause(
        record,
        "gate",
        recipient=_external(),
        assurance=InteractionAssurance(floor=InteractionAssuranceFloor.STEP_UP),
    )

    assert request.audience is InteractionAudience.EXTERNAL_HUMAN
    assert request.recipient.subject_ref == "ext:pat@example.com"
    assert request.assurance.floor is InteractionAssuranceFloor.STEP_UP
    assert request.resolution.choice_values == ("approved", "rejected", "modified")


def test_external_human_requires_explicit_assurance() -> None:
    """Nothing may default an assurance floor for a recipient outside the Workspace."""
    record = _paused_interaction_record(
        "run-external-no-assurance",
        "gate",
        "human.ask_question",
        node_base.PAUSE_AWAITING_HUMAN_ANSWER,
        {"question": "Q?"},
    )

    with pytest.raises(InteractionSchemaError, match="assurance"):
        interaction_request_from_pause(record, "gate", recipient=_external())


def test_internal_human_defaults_to_authenticated_assurance() -> None:
    """A Workspace member's floor defaults to authenticated session evidence."""
    record = _paused_interaction_record(
        "run-internal-default",
        "gate",
        "human.ask_question",
        node_base.PAUSE_AWAITING_HUMAN_ANSWER,
        {"question": "Q?"},
    )

    request = interaction_request_from_pause(record, "gate", recipient=_internal())

    assert request.assurance.floor is InteractionAssuranceFloor.AUTHENTICATED
    assert assurance_floor_at_least(
        request.assurance.floor, InteractionAssuranceFloor.AUTHENTICATED
    )


def test_internal_recipient_bound_to_a_foreign_workspace_is_refused() -> None:
    """The interaction cannot cross the waiting Run's tenant boundary."""
    record = _paused_interaction_record(
        "run-cross-tenant",
        "gate",
        "human.ask_question",
        node_base.PAUSE_AWAITING_HUMAN_ANSWER,
        {"question": "Q?"},
    )
    foreign = InternalHumanRecipient(principal="alice", workspace_id="other-workspace")

    with pytest.raises(InteractionSchemaError, match="Workspace"):
        interaction_request_from_pause(record, "gate", recipient=foreign)
    # An explicitly declared assurance does not weaken the tenant check.
    with pytest.raises(InteractionSchemaError, match="Workspace"):
        interaction_request_from_pause(
            record,
            "gate",
            recipient=foreign,
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.SIGNATURE),
        )


def test_agent_callback_pause_binds_the_callback_seam() -> None:
    """A remote delegation pause is an agent-callback interaction, not a human one."""
    record = _paused_interaction_record(
        "run-agent-callback",
        "delegate",
        "agent.delegate_remote",
        node_base.PAUSE_AWAITING_REMOTE_DELEGATION,
        {"peer_name": "peer-session"},
    )

    request = interaction_request_from_pause(
        record,
        "delegate",
        recipient=_callback(),
        assurance=InteractionAssurance(floor=InteractionAssuranceFloor.SIGNATURE),
    )

    assert request.kind is InteractionKind.AGENT_CALLBACK
    assert request.audience is InteractionAudience.AGENT_CALLBACK
    assert request.recipient.seam == "test.sessions"
    assert request.assurance.floor is InteractionAssuranceFloor.SIGNATURE
    assert request.resolution.choice_values == (
        "completed",
        "failed",
        "rejected",
        "timed_out",
        "uncertain",
    )
    assert not request.resolution.settlement_gated


def test_unclassified_pause_reason_is_refused() -> None:
    """Derivation fails closed on a durable reason nothing bound to a kind."""
    record = _paused_interaction_record(
        "run-unknown-reason",
        "gate",
        "custom.node",
        "awaiting_something_new",
        {"detail": "unclassified"},
    )

    with pytest.raises(InteractionSchemaError, match="not bound to an interaction kind"):
        interaction_request_from_pause(record, "gate", recipient=_internal())


def test_machine_wait_pause_is_not_an_interaction() -> None:
    """A system poll pause never becomes a resolvable interaction."""
    record = _paused_interaction_record(
        "run-wait",
        "poll",
        "jira.wait_for_subtasks",
        node_base.PAUSE_WAITING_ON_JIRA_SUBTASKS,
        {"key": "PROJ-1"},
        pause_kind="wait",
    )

    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(record, "poll", recipient=_internal())


def test_consumed_pause_is_no_longer_an_interaction() -> None:
    """A pause whose NodeRun left PAUSED is settled history, not a live ask."""
    record = _paused_interaction_record(
        "run-consumed",
        "gate",
        "human.ask_question",
        node_base.PAUSE_AWAITING_HUMAN_ANSWER,
        {"question": "Q?"},
        node_status=RunStatus.QUEUED,
    )

    with pytest.raises(InteractionStateError, match="already settled or consumed"):
        interaction_request_from_pause(record, "gate", recipient=_internal())


def test_declaration_round_trips_through_the_durable_pause() -> None:
    """Declare -> pause -> derive reproduces the request's typed facts.

    Recipient and assurance are interaction-time facts the product layer
    supplies on both sides; kind, payload, deadline, and continuation come
    from the durable pause alone and must survive the round trip exactly.
    """
    payload = {"question": "Proceed?", "timeout_seconds": 600}
    request = InteractionRequest(
        kind=InteractionKind.QUESTION,
        payload=dict(payload),
        recipient=_internal(),
        assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
        resolution=canonical_resolution_for_kind(InteractionKind.QUESTION),
        deadline=_DEADLINE,
        continuation=InteractionContinuation(run_id="run-declare", node_id="gate"),
    )

    reason = pause_reason_for_kind(request.kind)
    assert reason == node_base.PAUSE_AWAITING_HUMAN_ANSWER
    metadata = pause_metadata(request)
    assert metadata == payload

    record = _paused_interaction_record(
        "run-declare", "gate", "human.ask_question", reason, payload
    )
    derived = interaction_request_from_pause(record, "gate", recipient=request.recipient)

    assert derived.kind == request.kind
    assert derived.payload == request.payload
    assert derived.deadline == request.deadline
    assert derived.continuation == request.continuation
    assert derived.resolution == request.resolution


@pytest.mark.parametrize("reserved", ["paused_reason", "resume_at", "_pause"])
def test_reserved_pause_payload_keys_are_refused(reserved: str) -> None:
    """Payload keys the runtime owns are rejected, never silently shadowed."""
    with pytest.raises(InteractionSchemaError, match="runtime-owned"):
        declare_interaction(
            kind=InteractionKind.QUESTION,
            payload={reserved: "forged"},
            recipient=_internal(),
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
            resolution=canonical_resolution_for_kind(InteractionKind.QUESTION),
            continuation=InteractionContinuation(run_id="run-reserved", node_id="gate"),
        )


_EXT_WEBHOOK_REASON = "awaiting_ext_webhook"


def _register_ext_webhook() -> InteractionResolutionSchema:
    resolution = InteractionResolutionSchema(
        required_keys=("receipt",),
        description="extension webhook acknowledgment",
    )
    register_callback_reason(
        _EXT_WEBHOOK_REASON,
        kind=InteractionKind.SYSTEM_CALLBACK,
        resolution=resolution,
    )
    return resolution


def _unregister_ext_webhook() -> None:
    _REGISTERED_CALLBACK_REASONS.pop(_EXT_WEBHOOK_REASON, None)
    _INTERACTION_KIND_FOR_REASON.pop(_EXT_WEBHOOK_REASON, None)
    _PAUSE_REASON_FOR_KIND.pop(InteractionKind.SYSTEM_CALLBACK, None)


def test_system_callback_registration_binds_the_extension_seam(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registered extension reason derives a system-callback interaction."""
    monkeypatch.setitem(node_base.PAUSE_REASON_OWNERS, _EXT_WEBHOOK_REASON, "human")
    monkeypatch.setitem(
        node_base.PAUSE_RESUME_CONDITIONS, _EXT_WEBHOOK_REASON, node_base.RESUME_ON_ANSWER
    )
    resolution = _register_ext_webhook()
    try:
        record = _paused_interaction_record(
            "run-system-callback",
            "hook",
            "ext.webhook",
            _EXT_WEBHOOK_REASON,
            {"hook": "payments"},
        )

        derived = interaction_request_from_pause(
            record,
            "hook",
            recipient=_callback(InteractionAudience.SYSTEM_CALLBACK),
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.SIGNATURE),
        )

        assert derived.kind is InteractionKind.SYSTEM_CALLBACK
        assert derived.resolution is resolution
        assert pause_reason_for_kind(InteractionKind.SYSTEM_CALLBACK) == _EXT_WEBHOOK_REASON
    finally:
        _unregister_ext_webhook()


def test_registration_refuses_canonical_reason_shadowing() -> None:
    with pytest.raises(InteractionSchemaError, match="canonical"):
        register_callback_reason(
            node_base.PAUSE_AWAITING_HUMAN_ANSWER,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


def test_registration_refuses_human_interaction_kinds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Human kinds are the closed canonical set; extensions bind callbacks only."""
    monkeypatch.setitem(node_base.PAUSE_REASON_OWNERS, _EXT_WEBHOOK_REASON, "human")
    monkeypatch.setitem(
        node_base.PAUSE_RESUME_CONDITIONS, _EXT_WEBHOOK_REASON, node_base.RESUME_ON_ANSWER
    )
    with pytest.raises(InteractionSchemaError, match="only callback kinds"):
        register_callback_reason(
            _EXT_WEBHOOK_REASON,
            kind=InteractionKind.QUESTION,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


def test_registration_refuses_unclassified_reasons() -> None:
    with pytest.raises(InteractionSchemaError, match="not classified human-owned"):
        register_callback_reason(
            "awaiting_never_classified",
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


def test_registration_refuses_poll_pauses(monkeypatch: pytest.MonkeyPatch) -> None:
    """A timer-resumable pause cannot be registered as a resolution seam."""
    monkeypatch.setitem(node_base.PAUSE_REASON_OWNERS, _EXT_WEBHOOK_REASON, "human")
    monkeypatch.setitem(
        node_base.PAUSE_RESUME_CONDITIONS, _EXT_WEBHOOK_REASON, node_base.RESUME_ON_ELAPSED
    )
    with pytest.raises(InteractionSchemaError, match="not answer-gated"):
        register_callback_reason(
            _EXT_WEBHOOK_REASON,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


def test_registration_refuses_duplicate_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    """A second registration is a composition bug, not an update."""
    monkeypatch.setitem(node_base.PAUSE_REASON_OWNERS, _EXT_WEBHOOK_REASON, "human")
    monkeypatch.setitem(
        node_base.PAUSE_RESUME_CONDITIONS, _EXT_WEBHOOK_REASON, node_base.RESUME_ON_ANSWER
    )
    _register_ext_webhook()
    try:
        with pytest.raises(InteractionSchemaError, match="already registered"):
            _register_ext_webhook()
    finally:
        _unregister_ext_webhook()


def test_registration_refuses_settlement_gated_schemas(monkeypatch: pytest.MonkeyPatch) -> None:
    """Extension callbacks settle through the plain answer path only."""
    monkeypatch.setitem(node_base.PAUSE_REASON_OWNERS, _EXT_WEBHOOK_REASON, "human")
    monkeypatch.setitem(
        node_base.PAUSE_RESUME_CONDITIONS, _EXT_WEBHOOK_REASON, node_base.RESUME_ON_ANSWER
    )
    with pytest.raises(InteractionSchemaError, match="settlement-gated"):
        register_callback_reason(
            _EXT_WEBHOOK_REASON,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(
                required_keys=("decision",),
                choice_key="decision",
                choice_values=("go", "stop"),
                settlement_gated=True,
            ),
        )


def test_registration_refuses_to_rebind_a_kind_that_already_has_a_reason() -> None:
    """``pause_reason_for_kind`` is a canonical map, not a scratch pad.

    A registration that overwrote the entry for a kind would re-point every
    reader asking "what reason does this kind pause for?" -- including the
    ``AGENT_CALLBACK`` seam, whose canonical reason is the one the delegation
    node actually hands to ``pause_until``.
    """
    with (
        _classified_pause_reason(_EXT_UNBOUND_REASON),
        pytest.raises(InteractionSchemaError, match="already bound to pause reason"),
    ):
        register_callback_reason(
            _EXT_UNBOUND_REASON,
            kind=InteractionKind.AGENT_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )
    assert pause_reason_for_kind(InteractionKind.AGENT_CALLBACK) == (
        PAUSE_AWAITING_REMOTE_DELEGATION
    )
    assert _PAUSE_REASON_FOR_KIND[InteractionKind.AGENT_CALLBACK] == (
        PAUSE_AWAITING_REMOTE_DELEGATION
    )


def test_one_callback_kind_binds_one_reason() -> None:
    """A second system-callback reason is a composition bug, not a second binding."""
    with (
        _classified_pause_reason(_EXT_SEAM_REASON),
        _classified_pause_reason("awaiting_ext_second_webhook"),
    ):
        register_callback_reason(
            _EXT_SEAM_REASON,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )
        assert pause_reason_for_kind(InteractionKind.SYSTEM_CALLBACK) == _EXT_SEAM_REASON
        with pytest.raises(InteractionSchemaError, match="already bound to pause reason"):
            register_callback_reason(
                "awaiting_ext_second_webhook",
                kind=InteractionKind.SYSTEM_CALLBACK,
                resolution=InteractionResolutionSchema(required_keys=("ack",)),
            )
        # The refused registration left the binding and the derivation map alone.
        assert pause_reason_for_kind(InteractionKind.SYSTEM_CALLBACK) == _EXT_SEAM_REASON
        assert "awaiting_ext_second_webhook" not in _INTERACTION_KIND_FOR_REASON


def test_register_pause_reason_refuses_a_blank_reason() -> None:
    """A blank reason would classify nothing and read as classified everywhere."""
    owners = dict(node_base.PAUSE_REASON_OWNERS)
    conditions = dict(node_base.PAUSE_RESUME_CONDITIONS)
    with pytest.raises(ValueError, match="cannot be blank"):
        register_pause_reason(
            "   ",
            owner="human",
            resume_condition=RESUME_ON_ANSWER,  # type: ignore[arg-type]
        )
    # The refusal wrote nothing: the classification tables are untouched.
    assert dict(node_base.PAUSE_REASON_OWNERS) == owners
    assert dict(node_base.PAUSE_RESUME_CONDITIONS) == conditions


def test_register_pause_reason_refuses_an_unknown_owner() -> None:
    """The owner vocabulary is closed: a pause is owed by a person or the system."""
    with pytest.raises(ValueError, match="owner must be 'human' or 'system'"):
        register_pause_reason(
            "awaiting_pause_guard_probe",
            owner="agent",  # type: ignore[arg-type]
            resume_condition=RESUME_ON_ANSWER,
        )
    assert "awaiting_pause_guard_probe" not in node_base.PAUSE_REASON_OWNERS


def test_register_pause_reason_refuses_an_unnamed_waker() -> None:
    """Every classification must say what wakes the pause up."""
    with pytest.raises(ValueError, match="must name a waker"):
        register_pause_reason(
            "awaiting_pause_guard_probe",
            owner="human",
            resume_condition="whenever",  # type: ignore[arg-type]
        )
    assert "awaiting_pause_guard_probe" not in node_base.PAUSE_RESUME_CONDITIONS


def test_classification_views_are_live_reads_of_the_table() -> None:
    """``len`` and ``repr`` read the tables too, not a snapshot taken at import.

    ``_ClassifiedPauseReasons`` promises that a ``register_pause_reason`` call
    is visible to every reader the moment it happens. ``in`` and iteration
    prove that for membership; this proves it for the two remaining readers,
    so a reader cannot silently hold a pre-registration copy of the answer.
    """
    reason = "awaiting_pause_view_probe"
    owners = dict(node_base.PAUSE_REASON_OWNERS)
    conditions = dict(node_base.PAUSE_RESUME_CONDITIONS)
    try:
        register_pause_reason(reason, owner="human", resume_condition=RESUME_ON_ANSWER)
        human_view = node_base.HUMAN_PAUSE_REASONS
        expected = sum(1 for value in node_base.PAUSE_REASON_OWNERS.values() if value == "human")
        assert len(human_view) == expected
        assert reason in human_view
        assert reason in repr(human_view)
        assert "human-owned" in repr(human_view)
        # Membership stays table-derived: the canonical human reasons stay listed.
        assert PAUSE_AWAITING_HUMAN_ANSWER in human_view
    finally:
        node_base.PAUSE_REASON_OWNERS.clear()
        node_base.PAUSE_REASON_OWNERS.update(owners)
        node_base.PAUSE_RESUME_CONDITIONS.clear()
        node_base.PAUSE_RESUME_CONDITIONS.update(conditions)


def test_recipient_union_discriminates_audiences() -> None:
    """All three recipient shapes parse; an unknown audience refuses."""
    assert (
        parse_interaction_recipient(
            {"audience": "internal_human", "principal": "alice", "workspace_id": _WORKSPACE}
        )
        == _internal()
    )
    assert parse_interaction_recipient(
        {"audience": "external_human", "subject_ref": "ext:x"}
    ) == _external("ext:x")
    parsed = parse_interaction_recipient(
        {"audience": "agent_callback", "seam": "a2a", "callback_ref": "s1"}
    )
    assert isinstance(parsed, ExtensionCallbackRecipient)
    with pytest.raises(ValidationError):
        parse_interaction_recipient({"audience": "anonymous_crowd", "principal": "x"})


@pytest.mark.parametrize(
    ("schema_kwargs", "match"),
    [
        ({"required_keys": ()}, "at least one key"),
        ({"required_keys": ("  ",)}, "cannot be blank"),
        ({"required_keys": ("a", "a")}, "cannot repeat"),
        (
            {"required_keys": ("v",), "choice_key": " ", "choice_values": ("a",)},
            "choice key cannot be blank",
        ),
        (
            {"required_keys": ("v",), "choice_key": "v", "choice_values": ()},
            "choice values cannot be empty",
        ),
        (
            {"required_keys": ("v",), "choice_key": "v", "choice_values": (" ",)},
            "choice values cannot be blank",
        ),
    ],
)
def test_invalid_resolution_schemas_are_rejected(schema_kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises((InteractionSchemaError, ValidationError), match=match):
        InteractionResolutionSchema(**schema_kwargs)


def test_internal_recipient_blank_workspace_id_is_refused() -> None:
    with pytest.raises(ValidationError, match="Workspace id"):
        InternalHumanRecipient(principal="alice", workspace_id=" ")


def test_callback_recipient_blank_reference_is_refused() -> None:
    with pytest.raises(ValidationError, match="callback reference"):
        ExtensionCallbackRecipient(
            audience=InteractionAudience.SYSTEM_CALLBACK, seam="s", callback_ref=" "
        )


def test_blank_callback_reason_is_refused() -> None:
    with pytest.raises(InteractionSchemaError, match="cannot be blank"):
        register_callback_reason(
            " ",
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


def test_system_callback_kind_has_no_canonical_resolution() -> None:
    """A system seam can never inherit a human verdict vocabulary."""
    with pytest.raises(InteractionSchemaError, match="no canonical resolution schema"):
        canonical_resolution_for_kind(InteractionKind.SYSTEM_CALLBACK)


def test_unbound_kind_has_no_pause_reason() -> None:
    """Declaration refuses a kind no pause reason is bound to."""
    with pytest.raises(InteractionSchemaError, match="no bound pause reason"):
        pause_reason_for_kind(InteractionKind.SYSTEM_CALLBACK)


def test_pause_metadata_round_trips_and_refuses_reserved_keys() -> None:
    """The declaration half passes the payload through and polices runtime keys."""
    request = _request(payload={"question": "Q?"})
    assert pause_metadata(request) == {"question": "Q?"}
    with pytest.raises(InteractionSchemaError, match="runtime-owned"):
        declare_interaction(
            kind=InteractionKind.QUESTION,
            payload={"_pause": {"forged": True}},
            recipient=_internal(),
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
            resolution=canonical_resolution_for_kind(InteractionKind.QUESTION),
            continuation=InteractionContinuation(run_id="run-meta", node_id="gate"),
        )


def test_a_declared_payload_is_frozen_in_depth() -> None:
    """A frozen model whose payload is still a plain dict is only half frozen.

    The declaration is the question a person is asked; if it stays editable after
    construction, the resolution schema validated one shape while the pause
    carried another.
    """
    source: dict[str, Any] = {
        "question": "Q?",
        "choices": ["a", "b"],
        "context": {"ticket": "PROJ-1"},
    }
    request = _request(payload=dict(source))

    # Reads keep the plain JSON meaning, so the guard costs no caller anything.
    assert request.payload == source
    assert request.payload["context"]["ticket"] == "PROJ-1"
    assert list(request.payload["choices"]) == ["a", "b"]

    # Writes refuse, at every level -- the model is frozen and so is the
    # question it declares.
    with pytest.raises(TypeError, match="frozen once declared"):
        request.payload["injected"] = True
    with pytest.raises(TypeError, match="frozen once declared"):
        del request.payload["question"]
    with pytest.raises(TypeError, match="frozen once declared"):
        request.payload["context"]["ticket"] = "PROJ-2"
    with pytest.raises(TypeError):
        request.payload["choices"][0] = "c"

    # Deep copy, not a view: the caller who built the payload cannot edit the
    # declaration afterwards, and neither can the record it came from.
    source["injected"] = True
    source["context"]["ticket"] = "moved"
    assert "injected" not in request.payload
    assert request.payload["context"]["ticket"] == "PROJ-1"

    # What the node hands back to ``pause_until`` is plain JSON again.
    handed = pause_metadata(request)
    assert handed == {
        "question": "Q?",
        "choices": ["a", "b"],
        "context": {"ticket": "PROJ-1"},
    }
    assert type(handed) is dict
    assert type(handed["choices"]) is list
    assert type(handed["context"]) is dict

    # And the whole contract still serializes to JSON and back.
    dumped = request.model_dump(mode="json")
    assert dumped["payload"]["choices"] == ["a", "b"]
    assert InteractionRequest.model_validate(dumped).payload == request.payload


def test_blank_continuation_identifiers_are_refused() -> None:
    with pytest.raises(ValidationError, match="run id"):
        InteractionContinuation(run_id=" ", node_id="n")
    with pytest.raises(ValidationError, match="node id"):
        InteractionContinuation(run_id="r", node_id=" ")


# ---------------------------------------------------------------------------
# AC2: the existing human node kinds round-trip through the real executor.
# ---------------------------------------------------------------------------


def _node_kinds(dag: Any) -> dict[str, str]:
    """Node id -> kind, from either the legacy fixture dict or a Graph."""
    if isinstance(dag, dict):
        return {raw["id"]: raw["kind"] for raw in dag["nodes"]}
    return {node.node_id: node.node_type for node in dag.nodes}


class _RoleResolver:
    def resolve(self, role: str) -> str | None:
        return f"user-for-{role}"


def _resolver(node_id: str, dag: Any) -> BaseNode[Any, Any]:
    kind = _node_kinds(dag)[node_id]
    if kind == "human.delegate_to_role":
        return HumanDelegateToRoleNode(role_resolver=_RoleResolver())
    return get_node(kind)()


def _human_dag(kind: str) -> dict[str, Any]:
    return {
        "id": f"round-trip-{kind}",
        "entry_node": "step",
        "nodes": [{"id": "step", "kind": kind}],
        "edges": [],
    }


_ROUND_TRIP_CASES = (
    (
        "human.ask_question",
        {"question": "What is the answer?", "response_kind": "text"},
        {"answer": "forty-two"},
        lambda out: out["answer"] == "forty-two",
    ),
    (
        "human.approve_draft",
        {"draft": {"ticket": "PROJ-1"}, "title": "Release note"},
        {"verdict": "approved"},
        lambda out: out["verdict"] == "approved",
    ),
    (
        "human.review_and_edit",
        {"document": {"terms.price": 10}, "title": "Contract"},
        {
            "verdict": "edited",
            "edits": [{"path": "terms.price", "new_value": 12, "note": "CPI adjustment"}],
        },
        lambda out: (
            out["verdict"] == "edited"
            and out["edits"][0]["new_value"] == 12
            and out["edits"][0]["path"] == "terms.price"
        ),
    ),
    (
        "human.delegate_to_role",
        {"role": "on_call_pm", "title": "Handoff"},
        {"verdict": "approved"},
        lambda out: (
            out["verdict"] == "approved" and out["resolved_user_id"] == "user-for-on_call_pm"
        ),
    ),
)


@pytest.mark.parametrize(
    ("kind", "inputs", "resolution", "expect"),
    _ROUND_TRIP_CASES,
    ids=[case[0].split(".")[1] for case in _ROUND_TRIP_CASES],
)
async def test_existing_human_node_kinds_round_trip_through_the_contract(
    kind: str,
    inputs: dict[str, Any],
    resolution: dict[str, Any],
    expect: Any,
) -> None:
    """Pause -> typed request -> typed resolution -> canonical settlement -> resume.

    The typed resolution is the same answer the canonical store settles; the
    resumed node must produce its own typed output from it.
    """
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _human_dag(kind),
        store=store,
        node_resolver=_resolver,
        inputs={**inputs, "timeout_seconds": 3600},
    )
    assert paused.status is RunStatus.PAUSED

    request = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert request.payload["timeout_seconds"] == 3600

    settled = await settle_interaction(store, request, resolution, authorization=_AUTHORIZATION)
    assert settled.status is RunStatus.QUEUED
    answer = settled.hitl_answers["step"]
    assert any(key in answer for key in resolution)
    assert answer["_pause"]["metadata"]["paused_reason"]

    final = await resume_durable_graph(settled.run_id, store=store, node_resolver=_resolver)
    assert final.status is RunStatus.COMPLETED
    output = final.node_runs[-1].result
    assert isinstance(output, dict)
    assert expect(output)


async def test_settlement_gated_fence_resolution_routes_to_canonical_verbs() -> None:
    """A fence decision refuses the plain path and settles through the fence verb."""
    binding = {
        "goal_id": "goal-1",
        "goal_revision": 1,
        "rubric_id": "rubric-1",
        "rubric_revision": 1,
        "brief_version": 1,
    }
    store = InMemoryDurableRunStore()
    record = _paused_interaction_record(
        "run-fence",
        "gate",
        "human.fence_decision",
        PAUSE_AWAITING_HUMAN_DECISION,
        {"fence_point": "evaluate.accept", **binding, "timeout_seconds": 3600},
    )
    values = record.model_dump(mode="json")
    values["graph_state"]["metadata"]["loop_binding"] = dict(binding)
    record = DurableRunRecord.model_validate(values)
    await store.create(record)
    fetched = await store.get("run-fence")
    assert fetched is not None
    request = interaction_request_from_pause(fetched, "gate", recipient=_internal())
    assert request.resolution.settlement_gated is True

    with pytest.raises(InteractionSettlementRoutingError, match="fence verbs"):
        await settle_interaction(
            store, request, {"decision": "redirect"}, authorization=_AUTHORIZATION
        )

    # The canonical rule the routing refusal protects: an unsettled fence
    # answer is persisted for audit while the pause stays live. Both writes
    # stamp an explicit instant before the pause's own deadline (the parity
    # test's ``at=_T0`` idiom), so the settlement clock is pinned to the
    # fixture instead of drifting with the runner's wall clock past it.
    audited = await store.submit_hitl_answer(
        "run-fence",
        "gate",
        {"decision": "redirect"},
        authorization=_AUTHORIZATION,
        at=_T0,
    )
    assert audited.status is RunStatus.PAUSED

    settled = await redirect_fence(
        store,
        "run-fence",
        "gate",
        target="brief",
        authorization=_AUTHORIZATION,
        at=_T0,
    )
    assert settled.status is RunStatus.QUEUED
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(settled, "gate", recipient=_internal())


# ---------------------------------------------------------------------------
# AC1, executed through the runtime: an extension seam the executor does not
# read is not a seam. These cases pause real nodes with real reasons and check
# what the durable record says, because a registration that left the runtime
# parking WAITING would still have passed every derivation test above.
# ---------------------------------------------------------------------------

_EXT_SEAM_REASON = "awaiting_ext_settlement_webhook"
_EXT_UNBOUND_REASON = "awaiting_ext_agent_hook"
_EXT_UNCLASSIFIED_REASON = "awaiting_ext_never_classified"
_EXT_SYSTEM_REASON = "awaiting_ext_system_answer"


def _seam_dag(kind: str, reason: str) -> dict[str, Any]:
    return {
        "id": f"seam-{kind}",
        "entry_node": "step",
        "nodes": [{"id": "step", "kind": kind, "reason": reason}],
        "edges": [],
    }


class _SeamIn(BaseModel):
    """The seam nodes take no declared inputs; the pause carries the request."""


class _ReceiptOut(BaseModel):
    receipt: str = ""


class _PausingExtensionNode(BaseNode[_SeamIn, _ReceiptOut]):
    """An extension node pausing for a reason the tables do not yet name."""

    kind: ClassVar[str] = "test.interaction.extension_pause"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _SeamIn
    output_schema: ClassVar[type[BaseModel]] = _ReceiptOut

    def __init__(self, reason: str = _EXT_SEAM_REASON) -> None:
        super().__init__()
        self._reason = reason

    async def _execute(self, inputs: _SeamIn, ctx: NodeContext) -> _ReceiptOut:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        existing = answers.get(ctx.node_id) if isinstance(answers, dict) else None
        if existing is not None:
            return _ReceiptOut(receipt=str(existing.get("receipt", "")))
        pause_until(self._reason, metadata={"hook": "payments", "timeout_seconds": 3600})
        return _ReceiptOut()


class _RelabelingNode(BaseNode[_SeamIn, _ReceiptOut]):
    """A node carrying its own ``paused_reason`` in the pause metadata.

    The classification of a pause is a runtime decision: it picks PAUSED over
    WAITING, the waker, and which settlement verb applies. A node that could
    relabel it from its own metadata -- including by re-emitting the
    ``resumed_pause`` dict it was handed -- could park a Run anywhere it liked.
    """

    kind: ClassVar[str] = "test.interaction.relabeling_pause"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _SeamIn
    output_schema: ClassVar[type[BaseModel]] = _ReceiptOut

    async def _execute(self, inputs: _SeamIn, ctx: NodeContext) -> _ReceiptOut:
        answers = (ctx.metadata or {}).get("hitl_answers") or {}
        if answers.get(ctx.node_id) is not None:
            return _ReceiptOut(receipt="answered")
        pause_until(
            PAUSE_AWAITING_HUMAN_ANSWER,
            metadata={
                "question": "What is the answer?",
                "paused_reason": PAUSE_AWAITING_HUMAN_APPROVAL,
                "timeout_seconds": 3600,
            },
        )
        return _ReceiptOut()


class _GovernedApprovalNode(BaseNode[_SeamIn, _ReceiptOut]):
    """Pauses through the real capability adapter, not a hand-built record."""

    kind: ClassVar[str] = "test.interaction.governed_approval"
    kind_category: ClassVar = "hitl"
    input_schema: ClassVar[type[BaseModel]] = _SeamIn
    output_schema: ClassVar[type[BaseModel]] = _ReceiptOut

    async def _execute(self, inputs: _SeamIn, ctx: NodeContext) -> _ReceiptOut:
        async def _governed() -> _ReceiptOut:
            raise InvocationApprovalPending("appr-2705", "a person must approve this effect")

        return await invoke_capability_effect(
            _governed,
            effect_key="effect-2705",
            continuation_metadata={"hook": "payments"},
        )


_SEAM_NODES: dict[str, Any] = {
    _PausingExtensionNode.kind: _PausingExtensionNode,
    _RelabelingNode.kind: _RelabelingNode,
    _GovernedApprovalNode.kind: _GovernedApprovalNode,
}

for _seam_node in _SEAM_NODES.values():
    with contextlib.suppress(ValueError):
        register_node(_seam_node)  # type: ignore[arg-type]


def _seam_dag_reason(dag: Any, node_id: str) -> str:
    """The reason one seam node pauses for, from either fixture shape.

    ``run_legacy_dag_fixture`` hands the resolver the raw dict and
    ``resume_durable_graph`` hands it the canonical ``Graph``, so the reason has
    to be read from both -- the same reason the existing ``_node_kinds`` helper
    already handles both.
    """
    if isinstance(dag, dict):
        rows = [raw for raw in dag["nodes"] if raw.get("id") == node_id]
        return str(rows[0].get("reason") or _EXT_SEAM_REASON) if rows else _EXT_SEAM_REASON
    for node in dag.nodes:
        if node.node_id == node_id:
            return str(dict(node.metadata).get("reason") or _EXT_SEAM_REASON)
    return _EXT_SEAM_REASON


def _seam_resolver(node_id: str, dag: Any) -> BaseNode[Any, Any]:
    kind = _node_kinds(dag)[node_id]
    if kind == _PausingExtensionNode.kind:
        return _PausingExtensionNode(reason=_seam_dag_reason(dag, node_id))
    return _SEAM_NODES[kind]()


@contextlib.contextmanager
def _classified_pause_reason(
    reason: str,
    *,
    owner: str = "human",
    resume_condition: str = RESUME_ON_ANSWER,
) -> Any:
    """Classify a reason for one test, then put the tables back exactly."""
    owners = dict(node_base.PAUSE_REASON_OWNERS)
    conditions = dict(node_base.PAUSE_RESUME_CONDITIONS)
    kinds = dict(_INTERACTION_KIND_FOR_REASON)
    reasons = dict(_PAUSE_REASON_FOR_KIND)
    registered = dict(_REGISTERED_CALLBACK_REASONS)
    try:
        register_pause_reason(reason, owner=owner, resume_condition=resume_condition)  # type: ignore[arg-type]
        yield reason
    finally:
        node_base.PAUSE_REASON_OWNERS.clear()
        node_base.PAUSE_REASON_OWNERS.update(owners)
        node_base.PAUSE_RESUME_CONDITIONS.clear()
        node_base.PAUSE_RESUME_CONDITIONS.update(conditions)
        _INTERACTION_KIND_FOR_REASON.clear()
        _INTERACTION_KIND_FOR_REASON.update(kinds)
        _PAUSE_REASON_FOR_KIND.clear()
        _PAUSE_REASON_FOR_KIND.update(reasons)
        _REGISTERED_CALLBACK_REASONS.clear()
        _REGISTERED_CALLBACK_REASONS.update(registered)


async def test_extension_callback_seam_round_trips_through_the_real_executor() -> None:
    """Classify, bind, pause a real node, derive, settle, resume: one seam.

    This is the AC1 extension seam as production reads it. Before the runtime
    consulted the classification tables live, the same registration left the
    executor stamping ``kind: "wait"`` -- the Run parked WAITING and derivation
    refused with "no durable human pause", while every record-fixture test still
    passed.
    """
    store = InMemoryDurableRunStore()
    resolution = InteractionResolutionSchema(required_keys=("receipt",))
    with _classified_pause_reason(_EXT_SEAM_REASON):
        register_callback_reason(
            _EXT_SEAM_REASON,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=resolution,
        )
        paused = await run_legacy_dag_fixture(
            _seam_dag(_PausingExtensionNode.kind, _EXT_SEAM_REASON),
            store=store,
            node_resolver=_seam_resolver,
        )
        assert paused.status is RunStatus.PAUSED
        entry = paused.graph_state.metadata["pauses"]["step"]
        assert entry["kind"] == "hitl"
        assert entry["metadata"]["paused_reason"] == _EXT_SEAM_REASON

        request = interaction_request_from_pause(
            paused,
            "step",
            recipient=_callback(InteractionAudience.SYSTEM_CALLBACK),
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.SIGNATURE),
        )
        assert request.kind is InteractionKind.SYSTEM_CALLBACK
        assert request.resolution is resolution
        assert request.payload["hook"] == "payments"

        settled = await settle_interaction(
            store, request, {"receipt": "wire-9"}, authorization=_AUTHORIZATION
        )
        assert settled.status is RunStatus.QUEUED
        final = await resume_durable_graph(
            settled.run_id, store=store, node_resolver=_seam_resolver
        )
        assert final.status is RunStatus.COMPLETED
        assert final.node_runs[-1].result == {"receipt": "wire-9"}


async def test_a_pause_the_runtime_does_not_call_human_is_not_an_interaction() -> None:
    """An unclassified reason parks WAITING, and the contract says so."""
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _seam_dag(_PausingExtensionNode.kind, _EXT_UNCLASSIFIED_REASON),
        store=store,
        node_resolver=_seam_resolver,
    )
    assert paused.status is RunStatus.WAITING
    assert paused.graph_state.metadata["pauses"]["step"]["kind"] == "wait"
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(
            paused,
            "step",
            recipient=_callback(InteractionAudience.SYSTEM_CALLBACK),
            assurance=InteractionAssurance(floor=InteractionAssuranceFloor.SIGNATURE),
        )
    # And the registration seam refuses to bind it, rather than describing an
    # interaction no settlement path could ever answer.
    with pytest.raises(InteractionSchemaError, match="not classified human-owned"):
        register_callback_reason(
            _EXT_UNCLASSIFIED_REASON,
            kind=InteractionKind.SYSTEM_CALLBACK,
            resolution=InteractionResolutionSchema(required_keys=("receipt",)),
        )


async def test_registration_and_the_executor_agree_on_what_a_human_pause_is() -> None:
    """One authority, read the same way by both: a system-owned answer waits.

    The reason is answer-gated, so a naive gate would have accepted it, but the
    runtime parks the pause as a system wait -- which is exactly what the
    contract must not describe as an interaction a person answers.
    """
    with _classified_pause_reason(_EXT_SYSTEM_REASON, owner="system"):
        with pytest.raises(InteractionSchemaError, match="not classified human-owned"):
            register_callback_reason(
                _EXT_SYSTEM_REASON,
                kind=InteractionKind.SYSTEM_CALLBACK,
                resolution=InteractionResolutionSchema(required_keys=("receipt",)),
            )

        store = InMemoryDurableRunStore()
        paused = await run_legacy_dag_fixture(
            _seam_dag(_PausingExtensionNode.kind, _EXT_SYSTEM_REASON),
            store=store,
            node_resolver=_seam_resolver,
        )
        assert paused.status is RunStatus.WAITING
        assert paused.graph_state.metadata["pauses"]["step"]["kind"] == "wait"


def test_register_pause_reason_refuses_to_reclassify_a_canonical_reason() -> None:
    """Existing durable pauses carry canonical reasons; re-naming them is a
    migration over persisted records, not a registration."""
    with pytest.raises(ValueError, match="already classified"):
        register_pause_reason(
            PAUSE_AWAITING_HUMAN_ANSWER, owner="system", resume_condition=RESUME_ON_ANSWER
        )


def test_register_pause_reason_refuses_a_human_owned_poll() -> None:
    """A timer re-entering a pause a person owes repeats the node's own effect."""
    with pytest.raises(ValueError, match="cannot be both human-owned and timer-resumable"):
        register_pause_reason("awaiting_human_poll", owner="human", resume_condition="elapsed")


def test_the_classification_seam_is_public_package_api() -> None:
    """An extension imports the seam from the package, not a private module.

    The re-export is the whole reason the seam is usable: the interaction
    contract's own gate reads the same tables, so a seam reachable only through
    ``nodes.base`` would leave ``register_callback_reason`` refusing a reason no
    documented entry point can install.
    """
    from maistro.graph import nodes as nodes_package

    assert nodes_package.register_pause_reason is register_pause_reason
    assert "register_pause_reason" in nodes_package.__all__


async def test_the_runtime_owns_the_pause_classification() -> None:
    """A node cannot relabel its own pause from carried metadata.

    Declaring a question and carrying ``awaiting_human_approval`` must not turn
    the durable pause into an approval: the derived kind and the resolution
    schema the answer is validated against both come from the runtime's stamp.
    """
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _seam_dag(_RelabelingNode.kind, ""),
        store=store,
        node_resolver=_seam_resolver,
    )
    entry = paused.graph_state.metadata["pauses"]["step"]
    assert entry["metadata"]["paused_reason"] == PAUSE_AWAITING_HUMAN_ANSWER

    request = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert request.kind is InteractionKind.QUESTION
    assert request.resolution.required_keys == ("answer",)
    with pytest.raises(InteractionResolutionError, match="missing required keys"):
        await settle_interaction(
            store, request, {"verdict": "approved"}, authorization=_AUTHORIZATION
        )


async def test_a_governed_capability_approval_is_not_settled_by_the_answer_path() -> None:
    """The shipped ordering (#55, #1192) survives a contract-shaped call.

    ``capability_effect`` stamps a real ``approval_request_id`` on its pause, and
    the door resolves the DurableApproval *before* ``submit_hitl_answer``. A
    caller that routed the same pause through the contract would otherwise queue
    the Run with no approval decision recorded anywhere -- so the contract
    refuses it and leaves the pause live.
    """
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _seam_dag(_GovernedApprovalNode.kind, ""),
        store=store,
        node_resolver=_seam_resolver,
    )
    assert paused.status is RunStatus.PAUSED
    request = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert request.kind is InteractionKind.APPROVAL
    assert request.payload["approval_request_id"] == "appr-2705"

    with pytest.raises(InteractionSettlementRoutingError, match="governed capability approval"):
        await settle_interaction(
            store, request, {"verdict": "approved"}, authorization=_AUTHORIZATION
        )

    after = await store.get(paused.run_id)
    assert after is not None
    assert after.status is RunStatus.PAUSED
    assert after.graph_state.metadata["pauses"]["step"]["kind"] == "hitl"


# ---------------------------------------------------------------------------
# AC3: invalid schemas are rejected.
# ---------------------------------------------------------------------------


def _request(**overrides: Any) -> InteractionRequest:
    fields: dict[str, Any] = {
        "kind": InteractionKind.QUESTION,
        "payload": {"question": "Q?"},
        "recipient": _internal(),
        "assurance": InteractionAssurance(floor=InteractionAssuranceFloor.AUTHENTICATED),
        "resolution": canonical_resolution_for_kind(InteractionKind.QUESTION),
        "continuation": InteractionContinuation(run_id="run-schema", node_id="gate"),
    }
    fields.update(overrides)
    return declare_interaction(**fields)


@pytest.mark.parametrize(
    ("overrides", "match"),
    [
        ({"deadline": datetime(2026, 1, 1, 12, 0)}, "timezone"),
        ({"kind": InteractionKind.APPROVAL, "recipient": _callback()}, "human recipient"),
        (
            {
                "kind": InteractionKind.AGENT_CALLBACK,
                "recipient": lambda: _internal(),
            },
            r"addressed to a 'agent_callback' recipient",
        ),
        (
            {
                "kind": InteractionKind.QUESTION,
                "resolution": canonical_resolution_for_kind(InteractionKind.DECISION),
            },
            "settlement verbs",
        ),
        (
            {
                "kind": InteractionKind.DECISION,
                "resolution": canonical_resolution_for_kind(InteractionKind.QUESTION),
            },
            "settlement-gated",
        ),
        ({"payload": {"paused_reason": "forged"}}, "runtime-owned"),
        ({"payload": {"resume_at": "forged"}}, "runtime-owned"),
        (
            {"recipient": lambda: InternalHumanRecipient(principal="  ", workspace_id=_WORKSPACE)},
            "principal",
        ),
        ({"recipient": lambda: _external(" ")}, "subject reference"),
        (
            {
                "recipient": lambda: ExtensionCallbackRecipient(
                    audience=InteractionAudience.SYSTEM_CALLBACK, seam=" ", callback_ref="c"
                )
            },
            "seam",
        ),
        ({"continuation": lambda: InteractionContinuation(run_id=" ", node_id="n")}, "run id"),
    ],
)
def test_invalid_request_schemas_are_rejected(overrides: dict[str, Any], match: str) -> None:
    # Recipient-model violations surface through pydantic's wrapper; request
    # coherence violations surface as the typed contract error. The refusal
    # and its message are the contract in both cases.
    with pytest.raises((InteractionSchemaError, ValidationError), match=match):
        for key, value in overrides.items():
            if callable(value):
                overrides[key] = value()
        _request(**overrides)


def test_unknown_assurance_floor_string_is_rejected() -> None:
    with pytest.raises(ValidationError):
        InteractionAssurance(floor="anonymous")  # type: ignore[arg-type]


def test_naive_durable_deadline_is_refused() -> None:
    """The pause's own deadline must carry a timezone to become a contract one."""
    values = _paused_interaction_record(
        "run-naive-deadline",
        "gate",
        "human.ask_question",
        node_base.PAUSE_AWAITING_HUMAN_ANSWER,
        {"question": "Q?"},
    ).model_dump(mode="json")
    values["graph_state"]["metadata"]["pauses"]["gate"]["resume_at"] = "2026-12-09T12:00:00"
    naive_record = DurableRunRecord.model_validate(values)

    with pytest.raises(HitlSettlementError, match="no timezone"):
        interaction_request_from_pause(naive_record, "gate", recipient=_internal())


@pytest.mark.parametrize(
    ("resolution", "match"),
    [
        ({}, "missing required keys"),
        ("approved", "must be a JSON object"),
    ],
)
def test_invalid_question_resolutions_are_rejected(resolution: Any, match: str) -> None:
    schema = canonical_resolution_for_kind(InteractionKind.QUESTION)
    with pytest.raises(InteractionResolutionError, match=match):
        schema.validate_resolution(resolution)


@pytest.mark.parametrize(
    ("resolution", "match"),
    [
        ({"verdict": "delete_everything"}, "is not one of"),
        ({"verdict": "   "}, "non-blank string"),
        ({"verdict": 1}, "non-blank string"),
        ({"note": "no verdict"}, "missing required keys"),
    ],
)
def test_invalid_verdict_resolutions_are_rejected(resolution: dict[str, Any], match: str) -> None:
    schema = canonical_resolution_for_kind(InteractionKind.APPROVAL)
    with pytest.raises(InteractionResolutionError, match=match):
        schema.validate_resolution(resolution)


def test_resolution_schema_requires_coherent_choice_binding() -> None:
    with pytest.raises(ValidationError, match="together"):
        InteractionResolutionSchema(required_keys=("verdict",), choice_key="verdict")
    with pytest.raises(ValidationError, match="required key"):
        InteractionResolutionSchema(
            required_keys=("verdict",),
            choice_key="decision",
            choice_values=("a",),
        )


# ---------------------------------------------------------------------------
# AC4: no second lifecycle or store authority.
# ---------------------------------------------------------------------------


async def test_contract_settlement_is_the_canonical_store_settlement(tmp_path: Path) -> None:
    """Settling through the contract byte-matches settling through the store.

    The contract layer adds typed validation on the way in and nothing else:
    the same fixture settled both ways produces the identical durable record,
    which is what "references waiting NodeRun and never owns execution" means
    operationally.
    """
    fixture = _paused_interaction_record(
        "run-parity",
        "gate",
        "human.approve_draft",
        node_base.PAUSE_AWAITING_HUMAN_APPROVAL,
        {"draft": {"a": 1}, "title": "T"},
    )
    contract_store = InMemoryDurableRunStore()
    await contract_store.create(fixture)
    stored = await contract_store.get("run-parity")
    assert stored is not None
    request = interaction_request_from_pause(stored, "gate", recipient=_internal())
    via_contract = await settle_interaction(
        contract_store,
        request,
        {"verdict": "approved"},
        authorization=_AUTHORIZATION,
        at=_T0,
    )

    direct_store = InMemoryDurableRunStore()
    await direct_store.create(fixture)
    via_store = await direct_store.submit_hitl_answer(
        "run-parity",
        "gate",
        {"verdict": "approved"},
        authorization=_AUTHORIZATION,
        at=_T0,
    )

    assert via_contract.model_dump(mode="json") == via_store.model_dump(mode="json")

    # The same single-write property holds on the SQLite durable backend.
    sqlite_store = SqliteDurableRunStore(tmp_path / "interaction-parity.db")
    await sqlite_store.create(fixture)
    sqlite_request = interaction_request_from_pause(
        await sqlite_store.get("run-parity"), "gate", recipient=_internal()
    )
    sqlite_settled = await settle_interaction(
        sqlite_store,
        sqlite_request,
        {"verdict": "approved"},
        authorization=_AUTHORIZATION,
        at=_T0,
    )
    assert sqlite_settled.status is RunStatus.QUEUED


def test_contract_module_declares_no_persistence_or_lifecycle_authority() -> None:
    """No store, no lifecycle vocabulary, no record mutation surface.

    The structural half reads the *shipped* surface -- what
    ``maistro.graph.durable_runs`` re-exports -- rather than trusting
    ``interaction.__all__`` alone: a public name missing from ``__all__`` is a
    name this guard never looked at, which is how a re-exported helper can ship
    while the check that is supposed to police it stays quiet.
    """
    import ast

    from maistro.graph.durable_runs import interaction as interaction_module
    from maistro.runs.model import RunStatus as CanonicalRunStatus

    exported = set(interaction_module.__all__)
    # Every name the module itself declares (not the ones it imports to type
    # its own signatures) must be declared in ``__all__`` and re-exported by the
    # package -- otherwise the shipped surface is wider than this guard reads.
    tree = ast.parse(pathlib.Path(interaction_module.__file__).read_text(encoding="utf-8"))
    declared: set[str] = set()
    for node in tree.body:
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            declared.add(node.name)
        elif isinstance(node, ast.Assign):
            declared.update(target.id for target in node.targets if isinstance(target, ast.Name))
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            declared.add(node.target.id)
    public = {name for name in declared if not name.startswith("_")}
    assert public == exported, (
        f"declared but undeclared in __all__: {sorted(public - exported)!r}; "
        f"in __all__ but not declared here: {sorted(exported - public)!r}"
    )
    assert exported <= set(maistro_durable_runs.__all__)
    assert not [name for name in exported if "Store" in name or "Status" in name]
    # The interaction vocabulary is disjoint from the canonical lifecycle: a
    # kind or audience must never be readable as a Run status.
    lifecycle_values = {status.value for status in CanonicalRunStatus}
    interaction_values = {member.value for member in InteractionKind} | {
        member.value for member in InteractionAudience
    }
    assert interaction_values.isdisjoint(lifecycle_values)

    # The whole write path is one call, and it is the canonical one. Anything
    # else named ``store.<verb>`` here would be a second settlement authority.
    store_verbs = {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "store"
    }
    assert store_verbs == {"submit_hitl_answer"}
    imported_authorities = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
        for alias in node.names
        if alias.name
        in {
            "transition_run",
            "transition_node_run",
            "CanonicalDurableRunStore",
            "InMemoryDurableRunStore",
            "SqliteDurableRunStore",
            "Run",
            "NodeRun",
        }
    }
    assert not imported_authorities


# ---------------------------------------------------------------------------
# AC5: branch independence and the canonical timeout/cancel contract.
# ---------------------------------------------------------------------------


class _EmptyIn(BaseModel):
    pass


class _SeedOut(BaseModel):
    seed: str


class _StartNode(BaseNode[_EmptyIn, _SeedOut]):
    kind: ClassVar[str] = "test.interaction.start"
    kind_category: ClassVar = "sync.transform"
    input_schema: ClassVar[type[BaseModel]] = _EmptyIn
    output_schema: ClassVar[type[BaseModel]] = _SeedOut

    async def _execute(self, inputs: _EmptyIn, ctx: NodeContext) -> _SeedOut:
        return _SeedOut(seed="go")


with contextlib.suppress(ValueError):
    register_node(_StartNode)


def _branch_dag() -> dict[str, Any]:
    return {
        "id": "interaction-branches",
        "entry_node": "start",
        "nodes": [
            {"id": "start", "kind": _StartNode.kind},
            {
                "id": "left",
                "kind": "human.ask_question",
                "inputs": {"question": "Left?", "timeout_seconds": 3600},
            },
            {
                "id": "right",
                "kind": "human.ask_question",
                "inputs": {"question": "Right?", "timeout_seconds": 3600},
            },
        ],
        "edges": [
            {"id": "start-left", "from_node": "start", "to_node": "left", "parallel": True},
            {"id": "start-right", "from_node": "start", "to_node": "right", "parallel": True},
        ],
    }


def _kind_resolver(node_id: str, dag: Any) -> BaseNode[Any, Any]:
    return get_node(_node_kinds(dag)[node_id])()


async def test_parallel_branch_interactions_settle_independently() -> None:
    """Two live interactions on one Run answer one at a time, branch by branch."""
    store = InMemoryDurableRunStore()

    paused = await run_durable_graph(
        graph_from_dag(_branch_dag()),
        store=store,
        node_resolver=_kind_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert paused.status is RunStatus.PAUSED
    assert set(paused.graph_state.active_node_ids) == {"left", "right"}

    left = interaction_request_from_pause(paused, "left", recipient=_internal("alice"))
    right = interaction_request_from_pause(paused, "right", recipient=_internal("bob"))
    assert left.interaction_id != right.interaction_id

    settled_left = await settle_interaction(
        store, left, {"answer": "left-says-yes"}, authorization=_AUTHORIZATION
    )
    assert settled_left.status is RunStatus.PAUSED
    assert "left" not in settled_left.graph_state.metadata["pauses"]
    # The sibling branch stays live and derivable.
    still_waiting = await store.get(settled_left.run_id)
    assert still_waiting is not None
    sibling = interaction_request_from_pause(still_waiting, "right", recipient=_internal("bob"))
    assert sibling.continuation.node_id == "right"

    settled_right = await settle_interaction(
        store, right, {"answer": "right-says-no"}, authorization=_AUTHORIZATION
    )
    assert settled_right.status is RunStatus.QUEUED
    assert "pauses" not in settled_right.graph_state.metadata

    final = await resume_durable_graph(
        settled_right.run_id, store=store, node_resolver=_kind_resolver
    )
    assert final.status is RunStatus.COMPLETED
    answers = final.hitl_answers
    assert answers["left"]["answer"] == "left-says-yes"
    assert answers["right"]["answer"] == "right-says-no"


class _Clock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


async def test_canonical_timeout_tick_settles_expired_interaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Timeout stays the canonical tick's decision; a late resolution refuses."""
    clock = _Clock(_T0)
    monkeypatch.setattr(node_base, "now_utc", clock)
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _human_dag("human.approve_draft"),
        store=store,
        node_resolver=_resolver,
        inputs={"draft": {"ticket": "PROJ-1"}, "timeout_seconds": 10},
    )
    request = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert request.deadline is not None

    clock.value = request.deadline + timedelta(seconds=1)
    expired = await expire_hitl_pauses(store, now=clock.value, authorization=_AUTHORIZATION)
    assert [record.run_id for record in expired] == [paused.run_id]
    assert expired[0].status is RunStatus.TIMED_OUT

    terminal = await store.get(paused.run_id)
    assert terminal is not None
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(terminal, "step", recipient=_internal())
    with pytest.raises(ValueError, match="not paused on HITL"):
        await settle_interaction(
            store, request, {"verdict": "approved"}, authorization=_AUTHORIZATION
        )


async def test_cancel_settles_the_interaction_and_a_late_answer_refuses() -> None:
    """Cancellation goes through the canonical verb; nothing revives it."""
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _human_dag("human.ask_question"),
        store=store,
        node_resolver=_resolver,
        inputs={"question": "Cancel me?", "timeout_seconds": 3600},
    )
    request = interaction_request_from_pause(paused, "step", recipient=_internal())

    cancelled = await store.cancel_hitl(paused.run_id, "step", authorization=_AUTHORIZATION)
    assert cancelled.status is RunStatus.CANCELLED

    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(cancelled, "step", recipient=_internal())
    with pytest.raises(ValueError, match="not paused on HITL"):
        await settle_interaction(
            store, request, {"answer": "after cancel"}, authorization=_AUTHORIZATION
        )


async def test_elapsed_deadline_makes_timeout_win_the_cancel_race() -> None:
    """Cancel at or past the deadline deterministically settles as a timeout."""
    store = InMemoryDurableRunStore()
    paused = await run_legacy_dag_fixture(
        _human_dag("human.ask_question"),
        store=store,
        node_resolver=_resolver,
        inputs={"question": "Race?", "timeout_seconds": 3600},
    )
    request = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert request.deadline is not None

    raced = await store.cancel_hitl(
        paused.run_id, "step", at=request.deadline, authorization=_AUTHORIZATION
    )
    assert raced.status is RunStatus.TIMED_OUT
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(raced, "step", recipient=_internal())


def _persisted_deadline(record: DurableRunRecord, node_id: str) -> datetime:
    """The deadline the durable pause carries, read without the contract layer."""
    raw = record.graph_state.metadata["pauses"][node_id]["resume_at"]
    return datetime.fromisoformat(raw) if isinstance(raw, str) else raw


async def test_branch_interactions_survive_a_process_restart(tmp_path: Path) -> None:
    """Restart-safe branch independence: the durable pause is the interaction.

    A brand-new store instance over the same SQLite file re-derives both
    branch interactions, each deadline comes from that branch's own persisted
    pause entry (never a contract-owned timer), answering one after the restart
    leaves the sibling live, and the restarted process still completes the Run.
    """
    db_path = tmp_path / "interaction-restart.db"
    paused = await run_durable_graph(
        graph_from_dag(_branch_dag()),
        store=SqliteDurableRunStore(db_path),
        node_resolver=_kind_resolver,
        actor_principal_id=DEFAULT_TEST_ACTOR_PRINCIPAL_ID,
    )
    assert paused.status is RunStatus.PAUSED

    # ---- restarted process: fresh store instance, same durable file ----
    reopened = SqliteDurableRunStore(db_path)
    restored = await reopened.get(paused.run_id)
    assert restored is not None
    assert set(restored.graph_state.active_node_ids) == {"left", "right"}

    left = interaction_request_from_pause(restored, "left", recipient=_internal("alice"))
    right = interaction_request_from_pause(restored, "right", recipient=_internal("bob"))
    assert left.kind is InteractionKind.QUESTION
    assert left.payload["question"] == "Left?"
    assert left.deadline == _persisted_deadline(restored, "left")
    assert right.deadline == _persisted_deadline(restored, "right")

    settled_left = await settle_interaction(
        reopened, left, {"answer": "after restart"}, authorization=_AUTHORIZATION
    )
    assert settled_left.status is RunStatus.PAUSED

    after_left = await reopened.get(paused.run_id)
    assert after_left is not None
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(after_left, "left", recipient=_internal("alice"))
    sibling = interaction_request_from_pause(after_left, "right", recipient=_internal("bob"))
    assert sibling.continuation.node_id == "right"

    settled_right = await settle_interaction(
        reopened, sibling, {"answer": "also after restart"}, authorization=_AUTHORIZATION
    )
    final = await resume_durable_graph(
        settled_right.run_id, store=reopened, node_resolver=_kind_resolver
    )
    assert final.status is RunStatus.COMPLETED
    assert final.hitl_answers["left"]["answer"] == "after restart"
    assert final.hitl_answers["right"]["answer"] == "also after restart"


async def test_canonical_timeout_settles_a_restarted_interaction(tmp_path: Path) -> None:
    """Restart-safe timeout: the persisted deadline survives, the tick still owns expiry.

    The re-derived interaction carries the same absolute deadline, and the
    canonical :func:`expire_hitl_pauses` tick run against the restarted store
    settles it — after which nothing in the restarted process can resolve it.
    """
    db_path = tmp_path / "interaction-timeout.db"
    paused = await run_legacy_dag_fixture(
        _human_dag("human.ask_question"),
        store=SqliteDurableRunStore(db_path),
        node_resolver=_resolver,
        inputs={"question": "Expiry after restart?", "timeout_seconds": 3600},
    )
    before_restart = interaction_request_from_pause(paused, "step", recipient=_internal())
    assert before_restart.deadline is not None

    reopened = SqliteDurableRunStore(db_path)
    restored = await reopened.get(paused.run_id)
    assert restored is not None
    request = interaction_request_from_pause(restored, "step", recipient=_internal())
    assert request.deadline is not None
    assert request.deadline == before_restart.deadline
    assert request.payload["question"] == "Expiry after restart?"

    expired = await expire_hitl_pauses(
        reopened,
        now=request.deadline + timedelta(seconds=1),
        authorization=_AUTHORIZATION,
    )
    assert [record.run_id for record in expired] == [paused.run_id]
    terminal = await reopened.get(paused.run_id)
    assert terminal is not None
    assert terminal.status is RunStatus.TIMED_OUT
    with pytest.raises(InteractionStateError, match="no durable human pause"):
        interaction_request_from_pause(terminal, "step", recipient=_internal())
