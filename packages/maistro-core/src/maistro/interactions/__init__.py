"""External interaction gateway: scoped non-member access.

Exposes minimal, interaction-specific API/session. No global listing or
general workspace authorization; validates invitation, external identity,
policy and exact payload before reveal and settlement. Uses canonical
approval and Warden boundaries.

Public surface:
    InteractionInvite, InteractionInviteStatus, InteractionPayload,
    InteractionSettlement, InteractionGatewayError, ExternalInteractionGateway,
    InteractionInviteStore, InMemoryInteractionInviteStore
"""

from maistro.interactions.gateway import (
    ExternalInteractionGateway,
    InteractionGatewayError,
)
from maistro.interactions.model import (
    InteractionInvite,
    InteractionInviteStatus,
    InteractionPayload,
    InteractionSettlement,
)
from maistro.interactions.store import (
    InMemoryInteractionInviteStore,
    InteractionInviteStore,
)

__all__ = [
    "ExternalInteractionGateway",
    "InMemoryInteractionInviteStore",
    "InteractionGatewayError",
    "InteractionInvite",
    "InteractionInviteStatus",
    "InteractionInviteStore",
    "InteractionPayload",
    "InteractionSettlement",
]
