"""Invitation composition and the email-reply refusal (#2707 AC-1, AC-3, AC-5).

The two halves of this file are the same boundary from each side. Going out, an
invitation must carry a usable link and must not carry its secrets into the
ledger. Coming back, a reply must be *recorded* and must not be able to
*settle* anything -- because anyone who receives an invitation can reply to it,
and an email that could resolve a waiting NodeRun would be an unauthenticated
write into the graph.
"""

from __future__ import annotations

import inspect

import pytest

from maistro.capabilities.email import mask_address, stable_delivery_id
from maistro.delivery.invitation import (
    DELIVERY_MESSAGE_DOMAIN,
    EmailReply,
    ReplyIngress,
    compose_invitation,
    delivery_id_from_message_id,
)

BODY = "Hi Sam,\n\nOpen {{invitation_link}} to review the request.\n"
REF = "inv-31"


def _compose(**overrides: str) -> tuple[object, object]:
    args = {
        "workspace_id": "ws-1",
        "interaction_id": "int-9",
        "recipient": "sam.rex@example.org",
        "subject": "A decision needs your review",
        "body": BODY,
        "invitation_ref": REF,
    }
    args.update(overrides)
    return compose_invitation(**args)


# --- composition ----------------------------------------------------------------


def test_compose_derives_one_stable_delivery_id_per_logical_invitation() -> None:
    target, payload = _compose()
    _, again = _compose()

    assert payload.metadata["delivery_id"] == again.metadata["delivery_id"]
    assert len(payload.metadata["delivery_id"]) == 40
    assert target.channel == "email"
    assert target.address == "sam.rex@example.org"
    # The gateway's dedup key is the same id, so dispatch and the ledger agree.
    assert payload.metadata["task_id"] == payload.metadata["delivery_id"]


@pytest.mark.parametrize("field", ["interaction_id", "recipient", "workspace_id"])
def test_every_identity_axis_changes_the_derivation(field: str) -> None:
    """A different invitation is a different logical effect -- never a silent alias."""

    _, baseline = _compose()
    replacement = {
        "interaction_id": "int-other",
        "recipient": "other@example.org",
        "workspace_id": "ws-2",
    }[field]
    _, other = _compose(**{field: replacement})

    assert other.metadata["delivery_id"] != baseline.metadata["delivery_id"]


def test_rewording_an_invitation_does_not_create_a_second_one() -> None:
    """Content is not identity.

    Fixing a typo must not re-invite the same human; an operator who *means* to
    re-invite raises the revision, which is a separate, deliberate axis.
    """

    _, baseline = _compose()
    _, reworded = _compose(body=BODY.replace("review", "approve"), invitation_ref="inv-other")
    _, reissued = _compose(revision="2")

    assert reworded.metadata["delivery_id"] == baseline.metadata["delivery_id"]
    assert reissued.metadata["delivery_id"] != baseline.metadata["delivery_id"]


def test_revision_and_expiry_are_carried_without_touching_the_link() -> None:
    _, payload = _compose(revision="2", expires_label="This invitation expires in 48 hours.")

    assert payload.metadata["revision"] == "2"
    assert "expires in 48 hours" in payload.text
    assert "{{invitation_link}}" in payload.text


def test_compose_keeps_the_placeholder_and_holds_no_token() -> None:
    """AC-3, at the point of composition: the payload is not the message.

    The substitution happens inside the provider, so the text that travels through
    the gateway -- and into a durable Invocation request -- cannot contain an
    outstanding invitation token even by accident.
    """

    _, payload = _compose()

    assert "{{invitation_link}}" in payload.text
    assert "token=" not in payload.text
    assert "http" not in payload.text


@pytest.mark.parametrize(
    "overrides",
    [
        {"interaction_id": "  "},
        {"recipient": "not-an-address"},
        {"body": "no link here at all"},
        {"invitation_ref": ""},
        {"workspace_id": ""},
    ],
    ids=["no-interaction", "bad-address", "no-placeholder", "no-ref", "no-tenant"],
)
def test_an_unusable_invitation_is_refused_before_it_is_staged(overrides: dict) -> None:
    with pytest.raises(ValueError):
        _compose(**overrides)


def test_workspace_isolates_two_invitations_for_the_same_human() -> None:
    first = stable_delivery_id(
        workspace_id="ws-a",
        interaction_id="int-1",
        channel="email",
        recipient="sam@example.org",
    )
    second = stable_delivery_id(
        workspace_id="ws-b",
        interaction_id="int-1",
        channel="email",
        recipient="sam@example.org",
    )

    assert first != second, "a shared interaction id must not alias two tenants"


def test_mask_address_keeps_correlation_and_drops_the_mailbox() -> None:
    assert mask_address("sam.rex@example.org") == "s***@example.org"
    assert mask_address("ab@example.org") == "***@example.org"
    assert mask_address("garbage") == "***"


# --- replies: recorded, never honored ------------------------------------------


def _reply(in_reply_to: str, *, sender: str = "sam.rex@example.org") -> EmailReply:
    return EmailReply(message_id="reply-1", in_reply_to=in_reply_to, from_address=sender)


async def test_a_reply_is_recorded_on_the_canonical_stream_and_settles_nothing() -> None:
    from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context

    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    delivery = "a" * 40
    ingress = ReplyIngress(effects.event_store)

    disposition = await ingress.record(_reply(f"<{delivery}@{DELIVERY_MESSAGE_DOMAIN}>"))

    assert disposition.settled is False
    assert disposition.delivery_id == delivery
    assert "not an authorized resolution channel" in disposition.reason
    event = await effects.event_store.get(disposition.event_id)
    assert event is not None
    assert event.type == "communication.email.reply_received"
    assert event.payload["authority"] == "none"
    assert event.payload["settled"] is False
    # AC-3/AC-5: the sender is a hash, and no reply text enters the event stream.
    assert "sam.rex@example.org" not in str(event.payload)
    assert event.payload["sender_hash"]


async def test_a_reply_creates_no_approval_and_changes_no_effect_ledger() -> None:
    """The negative control: recording a reply must not manufacture authority."""

    from maistro.capabilities.approval_store import InMemoryApprovalStore
    from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context

    effects = new_effect_context(
        policy_evaluator=binding_scope_policy,
        approval_store=InMemoryApprovalStore(),
    )
    ingress = ReplyIngress(effects.event_store)

    await ingress.record(_reply(f"<{'b' * 40}@{DELIVERY_MESSAGE_DOMAIN}>"))

    approval = await effects.approval_store.find_effect(
        run_id="run-1",
        node_run_id="node-1",
        binding_id="binding-email-durable",
        effect_key="b" * 40,
    )
    assert approval is None


async def test_a_forged_or_unrelated_reply_attributes_to_no_delivery() -> None:
    """A reply cannot claim someone else's invitation, or invent one."""

    from maistro.capabilities.effect_context import binding_scope_policy, new_effect_context

    effects = new_effect_context(policy_evaluator=binding_scope_policy)
    ingress = ReplyIngress(effects.event_store)

    disposition = await ingress.record(
        _reply("<random-other-mail-host>", sender="mallory@evil.test")
    )

    assert disposition.delivery_id == ""
    assert disposition.settled is False
    event = await effects.event_store.get(disposition.event_id)
    assert event is not None
    assert event.payload["delivery_id"] == ""


def test_reply_ingress_has_no_settlement_surface_at_all() -> None:
    """AC-5 as a structural fact rather than a default flag.

    There is no method, parameter, or attribute by which an email reply resolves
    an interaction: ``ReplyIngress`` takes an event store and exposes one
    recording call. A future authorized channel has to be built somewhere else,
    which is the point -- the refusal does not rot when someone forgets to set a
    flag.
    """

    members = {name for name, _ in inspect.getmembers(ReplyIngress, predicate=inspect.isfunction)}
    parameters = list(inspect.signature(ReplyIngress.__init__).parameters)

    assert members == {"__init__", "record"}
    assert parameters == ["self", "events"]
    assert not [name for name in members if {"settle", "approve", "resolve", "deny"} & set(name)]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (f"<{'c' * 40}@{DELIVERY_MESSAGE_DOMAIN}>", "c" * 40),
        (f"{'d' * 40}@{DELIVERY_MESSAGE_DOMAIN}", "d" * 40),
        (f"<{'e' * 40}@other.example>", ""),
        ("", ""),
        ("not-a-message-id", ""),
    ],
)
def test_delivery_attribution_never_guesses(value: str, expected: str) -> None:
    assert delivery_id_from_message_id(value) == expected


def test_reply_carries_no_body_field() -> None:
    """SPEC-002's rule, applied to interactions: inbound mail is never context."""

    fields = set(EmailReply.__dataclass_fields__)

    assert {"message_id", "in_reply_to", "from_address"} <= fields
    assert not fields & {"body", "text", "content", "subject"}


def test_reply_sender_hash_is_stable_and_non_reversible() -> None:
    first = _reply("<x@y>").sender_hash
    second = EmailReply(
        message_id="reply-2", in_reply_to="<x@y>", from_address=" SAM.Rex@Example.ORG "
    ).sender_hash

    assert first == second
    assert len(first) == 16
    assert "sam" not in first
