"""The governed Channel base: a Channel that may only send through an Invocation (#2707).

``maistro.delivery`` already had a ``Channel`` protocol, a ``ChannelRegistry``,
and an idempotent retrying ``dispatch()`` -- but nothing that said *how* a
channel is allowed to reach the network. This module is that rule, stated once as
a class:

* a governed channel holds a canonical ``CapabilityEffectContext`` and the
  ``Binding`` that authorizes its capability, and refuses to send without both;
* every physical send is one Invocation, keyed by a **stable delivery id**, so
  retries and restarts are effect-idempotent rather than deduplicated in a
  process-local set that dies with the worker;
* the outcome of every send is readable afterward as a durable receipt
  (:class:`maistro.delivery.receipts.DeliveryLedger`).

Adding SMS, Slack, or Teams (#2707's "design the extension interface, not every
channel") means subclassing this and implementing exactly one coroutine --
:meth:`GovernedChannel.deliver` -- that calls that provider's governed egress
helper. A new channel inherits idempotency, retry classification, receipt
projection, and the refusal to send under an unbound identity, because it cannot
reach the wire without going through ``deliver``. A channel that bypasses this
base and opens its own socket is the thing this class exists to make unusual
enough to see in review.

:class:`GovernedChannel` satisfies :class:`maistro.delivery.protocols.Channel`
structurally (``name``/``send``/``health``), which is how every channel here
conforms; ``tests`` assert that conformance with ``isinstance`` rather than an
inheritance edge a reader could mistake for authority.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from maistro.capabilities.binding import Binding
from maistro.capabilities.binding_store import BindingResolutionError
from maistro.capabilities.effect_context import CapabilityEffectContext
from maistro.capabilities.email import stable_delivery_id
from maistro.capabilities.invocation import Invocation, UnsafeEffectRetry
from maistro.delivery.protocols import ChannelHealth
from maistro.delivery.receipts import DeliveryLedger, redact_error, result_from
from maistro.delivery.types import DeliveryPayload, DeliveryResult, DeliveryTarget
from maistro.observability.correlation import ExecutionContext, current_execution_context

logger = logging.getLogger("maistro.delivery.governed")


@dataclass(frozen=True)
class DeliveryIdentity:
    """The canonical effect identity one logical delivery maps onto.

    ``delivery_id`` is the stable logical id (the Invocation's ``effect_key``);
    ``effect_scope`` is the interaction-level scope that keeps a recovery
    Attempt under a *different* NodeRun colliding with the same canonical row
    instead of inviting the same human twice (#1194 semantics).
    """

    delivery_id: str
    run_id: str
    node_run_id: str
    attempt_id: str
    effect_scope: str


#: The node identity a communication Binding resolves under when it declares no
#: Graph node. A Binding may still restrict itself to a real node id, in which
#: case deliveries from this adapter are denied by that same scope check.
_DELIVERY_NODE_ID = "communication.delivery"


def _from_context(
    metadata: dict[str, str], context: ExecutionContext, key: str, fallback: str
) -> str:
    """One delivery field: explicit payload metadata overrides the ambient context."""

    return metadata.get(key) or fallback


def delivery_identity(target: DeliveryTarget, payload: DeliveryPayload) -> DeliveryIdentity | None:
    """Derive the stable identity for one send, or ``None`` when there is none.

    Ids come from the ambient execution context (a Graph node, a reactor
    handler) and may be overridden by payload metadata for out-of-band callers
    such as an HTTP route. A delivery id is either supplied explicitly or derived
    from an interaction id; when neither exists the send is refused rather than
    minted a fresh uuid -- a random id is exactly how a retry becomes two
    invitations.
    """

    metadata = payload.metadata
    context = current_execution_context()
    interaction_id = _from_context(metadata, context, "interaction_id", "").strip()
    delivery_id = _from_context(metadata, context, "delivery_id", "").strip()
    if not delivery_id:
        if not interaction_id:
            return None
        delivery_id = stable_delivery_id(
            workspace_id=_from_context(metadata, context, "workspace_id", context.workspace_id),
            interaction_id=interaction_id,
            channel=target.channel,
            recipient=_from_context(metadata, context, "recipient", target.address),
            revision=_from_context(metadata, context, "revision", "1"),
        )
    run_id = _from_context(metadata, context, "run_id", context.run_id)
    node_run_id = _from_context(metadata, context, "node_run_id", context.node_run_id)
    attempt_id = _from_context(metadata, context, "attempt_id", context.attempt_id)
    if not node_run_id:
        # The Invocation ledger requires a physical node-run identity. Naming
        # the delivery itself is honest: this send is not nested under a Graph
        # node, and an operator reading the row can see that.
        node_run_id = delivery_id
    return DeliveryIdentity(
        delivery_id=delivery_id,
        run_id=run_id or delivery_id,
        node_run_id=node_run_id,
        attempt_id=attempt_id or f"delivery-{delivery_id[:12]}",
        effect_scope=interaction_id or delivery_id,
    )


class GovernedChannel:
    """Base for channels whose only permitted egress is a canonical Invocation.

    Subclasses set ``name`` and ``capability`` and implement :meth:`deliver`.
    They must not open a socket, a connection pool, or an HTTP client of their
    own: the provider beneath the Invocation is where physical egress lives.
    """

    name: str = ""
    #: The capability the channel's Binding must authorize, e.g.
    #: ``"communication.email"``. A mismatch is a wiring bug that refuses at
    #: construction rather than sending under someone else's authority.
    capability: str = ""

    def __init__(self, *, effects: CapabilityEffectContext, binding: Binding) -> None:
        if not self.name or not self.capability:
            raise ValueError("a governed Channel must declare both name and capability")
        if binding.capability != self.capability:
            raise ValueError(
                f"channel {self.name!r} requires capability {self.capability!r}, "
                f"binding authorizes {binding.capability!r}"
            )
        self.effects = effects
        self.binding = binding
        self.ledger = DeliveryLedger(effects, binding=binding, channel=self.name)

    async def send(self, target: DeliveryTarget, payload: DeliveryPayload) -> DeliveryResult:
        """Cross the Invocation boundary once, and report what it recorded."""

        identity = delivery_identity(target, payload)
        if identity is None:
            return _refused(target, "delivery has no stable logical id")
        health = await self.health()
        if not health.healthy:
            return _refused(target, health.detail or "channel is not ready")
        # The delivery's own scope, never the Binding's: a channel registered
        # for one Workspace must not carry another's mail, and a delivery that
        # declares no scope at all is dropped rather than assumed to belong.
        # ``config_ref`` carries the owning Workspace for a governed channel
        # (``compose_invitation_delivery`` sets it), with the composed payload's
        # metadata as the second source -- the same precedence ``email_request``
        # gives the recipient. ``Binding.workspace_id`` is validated non-empty,
        # so this equality is the whole check.
        requesting_workspace = target.config_ref or payload.metadata.get("workspace_id", "")
        if requesting_workspace != self.binding.workspace_id:
            return _refused(
                target,
                f"delivery targets workspace {requesting_workspace!r} outside the "
                f"channel Binding's workspace {self.binding.workspace_id!r}",
            )
        binding = await self._authorize(workspace_id=requesting_workspace)
        if isinstance(binding, str):
            return _refused(target, binding)
        try:
            invocation = await self.deliver(identity, binding, target, payload)
        except UnsafeEffectRetry as exc:
            # The canonical guard refused to repeat an effect whose outcome is
            # not provably absent. That is the correct answer for an invitation:
            # report it, do not send a second one.
            return await self._observe(
                identity,
                target,
                _refused(
                    target, f"prior delivery outcome is unsafe to repeat: {redact_error(exc)}"
                ),
            )
        except Exception as exc:
            return await self._observe(
                identity,
                target,
                DeliveryResult(
                    target=target,
                    status="failed",
                    provider_message_id=None,
                    error=redact_error(f"{type(exc).__name__}: {exc}"),
                    attempts=1,
                ),
            )
        return await self._observe(identity, target, result_from(invocation, target))

    async def deliver(
        self,
        identity: DeliveryIdentity,
        binding: Binding,
        target: DeliveryTarget,
        payload: DeliveryPayload,
    ) -> Invocation:
        """Perform one governed provider call. Subclasses must override."""

        raise NotImplementedError("a governed Channel must dispatch through an Invocation")

    async def _authorize(self, *, workspace_id: str) -> Binding | str:
        """Re-resolve this channel's Binding at send time, or say why it cannot.

        The channel is constructed with a Binding, but a queued or retried
        delivery outlives the moment it was staged: an operator who revokes or
        disables the Binding -- or narrows its scope -- must stop the *next*
        attempt, not merely the next process start. Asking the canonical
        BindingStore on every send is what makes that true, and it is the same
        door every other capability effect crosses, so a delivery gains no
        authority the effect path would deny.

        ``workspace_id`` is required and is the *requesting* delivery's scope.
        Passing the Binding's own id back here would make the store's scope
        check tautological -- one workspace's channel could send another's
        mail -- so there is deliberately no default to fall back to. The node
        is this process's node identity, so a node-restricted Binding can only
        authorize sends from its own node; the project stays the Binding's,
        because the gateway contract carries no requesting project to compare.
        """

        try:
            return await self.effects.bindings.resolve(
                self.binding.binding_id,
                workspace_id=workspace_id,
                project_id=self.binding.project_id,
                node_id=self.binding.node_id or _DELIVERY_NODE_ID,
                capability=self.capability,
            )
        except BindingResolutionError as exc:
            return f"delivery authorization refused: {redact_error(exc)}"

    async def health(self) -> ChannelHealth:
        """Whether this channel's Binding still authorizes an effect path."""

        return await self.ledger.health()

    async def _observe(
        self,
        identity: DeliveryIdentity,
        target: DeliveryTarget,
        outcome: DeliveryResult,
    ) -> DeliveryResult:
        """Log one delivery outcome the way the ledger reads it, then pass it on.

        A return value alone is not observability: a caller that ignores it keeps
        none of the evidence. The line separates the two failures an operator
        treats differently -- a ``retryable`` effect the provider proved never
        left, versus an ``ambiguous`` one whose email may already be in the
        recipient's mailbox -- and names the recipient only in masked form, so a
        log shipper cannot become a recipient export (#2707 AC-2, AC-3).
        """

        if outcome.status == "sent":
            return outcome
        receipt = await self.ledger.receipt(
            delivery_id=identity.delivery_id,
            run_id=identity.run_id,
            node_run_id=identity.node_run_id,
            effect_scope=identity.effect_scope,
            recipient=target.address,
        )
        logger.warning(
            "delivery %s over %s reported %s (ledger %s, attention needed %s, recipient %s): %s",
            identity.delivery_id,
            self.name,
            outcome.status,
            receipt.status,
            receipt.needs_attention,
            receipt.recipient_mask,
            receipt.error or redact_error(outcome.error),
        )
        return outcome


def _refused(target: DeliveryTarget, reason: str) -> DeliveryResult:
    """A send that never reached the boundary: ``dropped``, zero attempts.

    The distinction matters downstream. ``failed`` means an Invocation exists and
    recorded an attempt; ``dropped`` means the channel refused on its own terms,
    so ``dispatch()`` must not burn retries on a deterministic wiring error.
    """

    return DeliveryResult(
        target=target,
        status="dropped",
        provider_message_id=None,
        error=redact_error(reason),
        attempts=0,
    )


__all__ = ["DeliveryIdentity", "GovernedChannel", "delivery_identity"]
