"""Outbound delivery gateway (SPEC-251 / ADR-047).

Process entry points call :func:`wire_process_delivery_gateway` from
``create_container`` (#2312) so the registry + dispatch path is live.
"""

from maistro.delivery.dispatch import dispatch
from maistro.delivery.email import EmailChannel
from maistro.delivery.governed import DeliveryIdentity, GovernedChannel, delivery_identity
from maistro.delivery.invitation import (
    EmailReply,
    ReplyDisposition,
    ReplyIngress,
    compose_invitation,
)
from maistro.delivery.protocols import Channel, ChannelHealth
from maistro.delivery.receipts import DeliveryLedger, DeliveryReceipt
from maistro.delivery.registry import ChannelRegistry
from maistro.delivery.types import DeliveryPayload, DeliveryResult, DeliveryTarget
from maistro.delivery.wiring import (
    LogChannel,
    configure_process_delivery_registry,
    dispatch_process_delivery,
    get_process_delivery_registry,
    register_governed_channels,
    wire_process_delivery_gateway,
)

__all__ = [
    "Channel",
    "ChannelHealth",
    "ChannelRegistry",
    "DeliveryIdentity",
    "DeliveryLedger",
    "DeliveryPayload",
    "DeliveryReceipt",
    "DeliveryResult",
    "DeliveryTarget",
    "EmailChannel",
    "EmailReply",
    "GovernedChannel",
    "LogChannel",
    "ReplyDisposition",
    "ReplyIngress",
    "compose_invitation",
    "configure_process_delivery_registry",
    "delivery_identity",
    "dispatch",
    "dispatch_process_delivery",
    "get_process_delivery_registry",
    "register_governed_channels",
    "wire_process_delivery_gateway",
]
