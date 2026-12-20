"""Durable delivery receipts projected from the canonical effect ledger (#2707).

A "delivery receipt" is not a new store. The engine already owns exactly one
durable record of "this Binding's effect was attempted, and here is what came
back": the capability ``Invocation``. Duplicating it in a delivery-specific table
would create a second, always-drifting account of what left the process -- the
parallel-authority failure #2707's Definition of Done forbids. So this module is
a read-side projection over :class:`maistro.capabilities.effect_context.CapabilityEffectContext`
and exposes three things the issue asks for:

* **durable receipt** -- :meth:`DeliveryLedger.receipt` reads the canonical
  Invocation for a stable delivery id, from a durable store, after a restart;
* **retry / failure observability** -- a projection carries the recorded status,
  the provider message id, the redacted error, and whether the read is a replay
  of a completed effect rather than a fresh send;
* **the outbox question** -- an un-dispatched invitation is *not* hidden here.
  ``pending``/``failed``/``unknown`` projections are what a driver drains, and
  ``settle_status`` tells an operator which rows still need attention.

Nothing here can dispatch, retry, or mutate anything: it reads through
``effects.invocations.latest_effect`` and never touches an Invocation store
directly, so a caller cannot obtain a delivery record that the effect authority
did not write.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Literal

from maistro.capabilities.binding import Binding
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.email import mask_address
from maistro.capabilities.invocation import Invocation, InvocationStatus
from maistro.delivery.protocols import ChannelHealth
from maistro.delivery.types import DeliveryResult, DeliveryTarget
from maistro.security.redact import redact

#: An error string projected into an operator-visible receipt is bounded and
#: scrubbed: SMTP and provider errors quote addresses and, when a deployment
#: mis-handles a URL, credentials.
_MAX_ERROR_CHARS = 400

#: Bare email addresses that provider errors quote (e.g. an ``SMTPRecipientsRefused``
#: dict keyed by recipient) are masked like receipts do, so a routine delivery
#: failure cannot smuggle addresses past the recipient-privacy boundary.
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def _mask_addresses(text: str) -> str:
    """Mask every address an error string quotes, leaving the rest readable."""

    return _EMAIL_RE.sub(lambda m: mask_address(m.group(0)), text)


ReceiptStatus = Literal["none", "sent", "retryable", "ambiguous", "in-flight"]


def redact_error(value: object) -> str:
    """A single-line, secret-scrubbed, length-bounded error string."""

    text = " ".join(str(value or "").split())
    if not text:
        return ""
    return redact(_mask_addresses(text))[:_MAX_ERROR_CHARS]


def result_from(invocation: Invocation, target: DeliveryTarget) -> DeliveryResult:
    """Map one canonical Invocation onto the delivery gateway's result type.

    The mapping is deliberately narrow: a COMPLETED effect is ``sent`` carrying
    the provider's own message id; FAILED is a proven no-send the caller may
    retry; anything else (UNKNOWN, or a non-terminal row) is reported as
    ``failed`` with an explicit ambiguous-effect error, because the honest
    statement about an email whose outcome is unknown is "do not send again",
    not "sent".
    """

    result = invocation.result if isinstance(invocation.result, dict) else {}
    message_id = str(result.get("provider_message_id") or "") or None
    if invocation.status is InvocationStatus.COMPLETED:
        return DeliveryResult(
            target=target,
            status="sent",
            provider_message_id=message_id,
            error=None,
            attempts=1,
        )
    return DeliveryResult(
        target=target,
        status="failed",
        provider_message_id=None,
        error=redact_error(
            invocation.error or f"delivery effect recorded {invocation.status.value}"
        ),
        attempts=1,
    )


@dataclass(frozen=True)
class DeliveryReceipt:
    """What the durable ledger says about one logical delivery."""

    delivery_id: str
    channel: str
    status: ReceiptStatus
    recipient_mask: str = ""
    provider_message_id: str = ""
    error: str = ""
    invocation_id: str = ""
    attempt_id: str = ""
    effect_scope: str = ""
    recorded_at: float = field(default_factory=time.time)

    @property
    def settled(self) -> bool:
        """True when the ledger holds a terminal COMPLETED effect for this id."""

        return self.status == "sent"

    @property
    def needs_attention(self) -> bool:
        """True when a human or a retry driver has work to do.

        ``retryable`` (a FAILED effect that provably never sent) and
        ``ambiguous`` (UNKNOWN: the message may already be in the recipient's
        mailbox) both belong on an operator's board; ``in-flight`` does not,
        because another Attempt still owns it and a second driver would only
        race it.
        """

        return self.status in {"retryable", "ambiguous"}


def project(
    invocation: Invocation | None,
    *,
    delivery_id: str,
    channel: str,
    recipient: str = "",
) -> DeliveryReceipt:
    """Project one canonical Invocation (or its absence) as a receipt."""

    if invocation is None:
        return DeliveryReceipt(
            delivery_id=delivery_id,
            channel=channel,
            status="none",
            recipient_mask=mask_address(recipient) if recipient else "",
        )
    result = invocation.result if isinstance(invocation.result, dict) else {}
    return DeliveryReceipt(
        delivery_id=delivery_id,
        channel=channel,
        status=_status_of(invocation),
        recipient_mask=mask_address(recipient) if recipient else "",
        provider_message_id=str(result.get("provider_message_id") or ""),
        error=redact_error(invocation.error),
        invocation_id=invocation.invocation_id,
        attempt_id=invocation.attempt_id or "",
        effect_scope=invocation.effect_scope or invocation.node_run_id or "",
        recorded_at=invocation.finished_at.timestamp()
        if invocation.finished_at is not None
        else invocation.created_at.timestamp(),
    )


def _status_of(invocation: Invocation) -> ReceiptStatus:
    """The receipt status a canonical Invocation implies.

    ``FAILED`` alone means "provably never left" -- the provider raised
    :class:`~maistro.capabilities.invocation.EffectNotApplied` -- so a driver may
    re-drive it. Everything else that ended (``UNKNOWN``) or has not ended
    (``CREATED``/``RUNNING``) must not be re-driven blindly.
    """

    if invocation.status is InvocationStatus.COMPLETED:
        return "sent"
    if invocation.status is InvocationStatus.FAILED:
        return "retryable"
    if invocation.status is InvocationStatus.UNKNOWN:
        return "ambiguous"
    return "in-flight"


class DeliveryLedger:
    """Read-side receipts over the canonical effect ledger for one Binding.

    Constructed per (effect context, Binding) by the delivery wiring, so the
    scope of a receipt read is always the scope that authorized the send. The
    ``channel`` label is presentation-only: what a receipt is *about* is the
    Binding, and a Binding that names no communication capability is a wiring
    bug this constructor refuses. The ledger cannot dispatch: only the governed
    channel can, and only through the Invocation boundary.
    """

    def __init__(self, effects: CapabilityEffectContext, *, binding: Binding, channel: str) -> None:
        if not binding.capability.startswith("communication."):
            raise ValueError(
                f"channel {channel!r} projects receipts for a communication Binding, "
                f"binding authorizes {binding.capability!r}"
            )
        self._effects = effects
        self._binding = binding
        self._channel = channel

    async def receipt(
        self,
        *,
        delivery_id: str,
        run_id: str,
        node_run_id: str,
        effect_scope: str | None = None,
        recipient: str = "",
    ) -> DeliveryReceipt:
        """Read the durable outcome of one logical delivery, after restart or not."""

        invocation = await self._effects.invocations.latest_effect(
            binding=self._binding,
            run_id=run_id,
            node_run_id=node_run_id,
            effect_key=delivery_id,
            effect_scope=effect_scope,
        )
        return project(
            invocation, delivery_id=delivery_id, channel=self._channel, recipient=recipient
        )

    async def health(self) -> ChannelHealth:
        """Whether this channel's Binding still authorizes an effect path.

        A disabled Binding remains resolvable but authorizes nothing, so a
        health check that only looked for the Binding would report "ready" for a
        deployment that an operator turned off (#56's kill-switch has to be
        visible before a queue drains into it).
        """

        if self._binding.disabled:
            return ChannelHealth(healthy=False, detail=f"{self._channel} Binding is disabled")
        return ChannelHealth(
            healthy=True, detail=f"{self._channel} Binding {self._binding.binding_id}"
        )


__all__ = [
    "DeliveryLedger",
    "DeliveryReceipt",
    "ReceiptStatus",
    "project",
    "redact_error",
    "result_from",
]
