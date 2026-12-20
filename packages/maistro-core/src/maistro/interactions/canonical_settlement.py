"""Canonical continuation for external settlements (#2724: real graph continuation).

A gateway settlement is the authorization and audit fact for a non-member
answer; the waiting NodeRun it answers is canonical execution state that only
the durable store may move. Before this adapter the shipped door stopped at
``InteractionInviteStore.record_settlement`` — the settlement row was written
while the parked NodeRun stayed ``PAUSED`` forever, a parallel record beside the
``Goal -> Graph -> Run -> NodeRun -> Attempt`` spine.

This module is the *forwarding* half of the round-trip, and nothing more: it
re-derives the typed interaction from the durable pause (the only source of
kind, payload and deadline), with the invite's durable row as the product's
declaration of who is asked — a member minted the invite for a specific
external identity, so the projected recipient is that verified principal and
nothing else. It refuses every answer the canonical store would reject —
unknown interactions, elapsed deadlines, foreign Workspaces, resolutions the
pause's own schema does not accept, settlement-gated fence decisions,
governed approvals — and hands the validated resolution to the canonical
settlement verb (:func:`maistro.graph.durable_runs.interaction.settle_interaction`,
i.e. ``DurableRunStore.submit_hitl_answer``). The durable store stays the single
lifecycle authority: this adapter mints no status, owns no deadline, runs no
scheduler, and the Run the settlement queues resumes through the ordinary
recovery contract, not through anything added here.

Composition is the host's decision: the adapter takes the durable store and
the assurance policy it composes (an external interaction must declare its
floor explicitly — nothing may default one into existence), and the gateway
forwards every settlement to it *before* writing the audit row, so a
canonical refusal leaves no settlement behind claiming an answer that never
reached the waiting NodeRun.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from maistro.graph.durable_runs.hitl import HitlAuthorization, HitlSettlementError
from maistro.graph.durable_runs.interaction import (
    ExternalHumanRecipient,
    InteractionAssurance,
    InteractionAssuranceFloor,
    InteractionResolutionError,
    InteractionSchemaError,
    InteractionSettlementRoutingError,
    InteractionStateError,
    interaction_request_from_pause,
    settle_interaction,
)
from maistro.interactions.gateway import InteractionGatewayError
from maistro.interactions.model import InteractionSettlement

if TYPE_CHECKING:
    from maistro.graph.durable_runs.protocol import DurableRunStore
    from maistro.graph.durable_runs.types import DurableRunRecord

__all__ = ["ExternalCanonicalSettlement"]


class ExternalCanonicalSettlement:
    """Forward a validated external settlement to the canonical durable store.

    Composed by the host next to the gateway and the principal verifier: the
    durable store is the process's canonical ``DurableRunStore`` (the
    Container's ``graph_run_store``), and the assurance floor is the
    deployment's external-interaction policy. ``AUTHENTICATED`` is the floor
    the shipped door itself guarantees — it only resolves invites for
    principals a composed verifier vouches — so it is the default, and a
    deployment that requires stronger evidence composes it here.
    """

    def __init__(
        self,
        store: DurableRunStore,
        *,
        assurance: InteractionAssurance | None = None,
    ) -> None:
        self._store = store
        self._assurance = assurance or InteractionAssurance(
            floor=InteractionAssuranceFloor.AUTHENTICATED
        )

    async def continue_settlement(
        self,
        settlement: InteractionSettlement,
        *,
        at: datetime | None = None,
    ) -> DurableRunRecord | None:
        """Answer the waiting NodeRun the settled invite was minted for.

        Refusals raise :class:`InteractionGatewayError` so the door answers
        them with the same uniform response as any other gateway refusal and
        no settlement row is recorded behind a refused answer.
        """
        run_id, node_id = _continuation_ids(settlement.interaction_id)
        record = await self._store.get(run_id)
        if record is None:
            raise InteractionGatewayError(
                "not_found",
                "Interaction invite not found or not accessible",
            )
        try:
            request = interaction_request_from_pause(
                record,
                node_id,
                # The invite's durable row is the product's declaration of who
                # is asked: a member minted this invite for exactly one
                # external identity, and the gateway checked the verified
                # principal against it before any payload was accepted. The
                # settlement's external identity IS that binding — never a
                # request-carried claim.
                recipient=ExternalHumanRecipient(subject_ref=settlement.external_identity),
                assurance=self._assurance,
            )
        except (InteractionStateError, InteractionSchemaError):
            raise InteractionGatewayError(
                "not_found",
                "Interaction invite not found or not accessible",
            ) from None
        try:
            return await settle_interaction(
                self._store,
                request,
                dict(settlement.payload),
                authorization=self._authorization(settlement),
                at=at if at is not None else settlement.settled_at,
                workspace_id=settlement.workspace_id,
            )
        except InteractionResolutionError:
            raise InteractionGatewayError(
                "interaction_mismatch",
                "Payload does not match the assigned interaction",
            ) from None
        except (HitlSettlementError, InteractionSchemaError, InteractionSettlementRoutingError):
            # Elapsed deadline, already settled, or a settlement-gated kind the
            # plain answer path must not consume. The messages stay uniform so
            # a refusal never becomes an oracle about durable state.
            raise InteractionGatewayError(
                "conflict",
                "Interaction invite not found or not accessible",
            ) from None
        except KeyError:
            raise InteractionGatewayError(
                "not_found",
                "Interaction invite not found or not accessible",
            ) from None

    def _authorization(self, settlement: InteractionSettlement) -> HitlAuthorization:
        """Evidence bound to the settlement's durable Workspace binding.

        The external principal holds no account, so Workspace membership in
        the product sense is not what authorizes this answer: the invite's
        durable row is. A member minted the invite for this interaction, the
        gateway re-derived the Workspace from that row (never from the
        request), and the verified principal was checked against it at
        resolve time. The check composed here pins the canonical mutation to
        exactly that re-derived binding, so a forged claim cannot rename the
        Workspace and a stale candidate page cannot widen it.
        """

        async def invited_workspace(_principal: str, workspace_id: str) -> bool:
            return workspace_id == settlement.workspace_id

        check = invited_workspace
        return HitlAuthorization(
            effective_principal=settlement.external_identity,
            workspace_ids=frozenset({settlement.workspace_id}),
            membership_check=check,
        )


def _continuation_ids(interaction_id: str) -> tuple[str, str]:
    """Split the deterministic interaction id into its continuation halves.

    ``InteractionRequest.interaction_id`` is ``f"{run_id}:{node_id}"`` — an
    invite minted for anything else names no waiting NodeRun and must refuse
    rather than guess.
    """
    run_id, separator, node_id = interaction_id.rpartition(":")
    if not separator or not run_id.strip() or not node_id.strip():
        raise InteractionGatewayError(
            "not_found",
            "Interaction invite not found or not accessible",
        )
    return run_id, node_id
