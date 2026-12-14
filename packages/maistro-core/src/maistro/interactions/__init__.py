"""External interaction surfaces over the canonical HITL spine (epic #2703).

Two public surfaces live here, and neither owns lifecycle, a store, a
scheduler or an authorization path of its own — both are projections of, and
calls on, existing governed seams:

* :mod:`maistro.interactions.external_surface` (A7, #2720) — the schema-driven
  representation of a governed human interaction — approval, clarification,
  structured input, review/edit, artifact submission — for a host that is
  *outside* the product's navigation and whose visitor holds no mAIstro
  account. A surface is a projection of a canonical waiting NodeRun (the
  ``Goal → Graph → Run → NodeRun → Attempt`` spine keeps that truth in
  ``maistro.graph.durable_runs``), and every resolution it describes is a call
  on an existing governed seam (``maistro.extensions.ui.GOVERNED_ROUTES``).

* :mod:`maistro.interactions.gateway` (A6, #2719) — scoped non-member access.
  Exposes minimal, interaction-specific API/session. No global listing or
  general workspace authorization; validates invitation, external identity,
  policy and exact payload before reveal and settlement. Uses canonical
  approval and Warden boundaries.

* :mod:`maistro.interactions.principal` (A2 composed for #2724) — the verified
  external principal seam the shipped door resolves invites by: identity
  evidence a host-composed verifier vouches, never a self-asserted header.
"""

from maistro.interactions.canonical_settlement import ExternalCanonicalSettlement
from maistro.interactions.external_surface import (
    EXTERNAL_SCHEMA_VERSION,
    INTERACTION_KINDS,
    AttachmentDeclaration,
    ClientAuthorityRejected,
    ExternalSubmissionCall,
    ExternalSurfaceError,
    InteractionSurface,
    ResponseRejected,
    SurfaceDocument,
    SurfaceSchemaRejected,
    UploadRejected,
    ValidatedResponse,
    guard_attachment,
    parse_interaction_surface,
    render_surface_document,
    render_surface_page,
    resolve_submission,
    surface_from_pause,
    surface_response_headers,
    validate_response,
)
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
from maistro.interactions.oidc import (
    OidcExternalPrincipalVerifier,
    OidcProvider,
)
from maistro.interactions.principal import (
    ExternalPrincipalUnverified,
    ExternalPrincipalVerifier,
    RefusingExternalPrincipalVerifier,
    VerifiedExternalPrincipal,
    canonical_binding,
    is_canonical_binding,
)
from maistro.interactions.store import (
    InMemoryInteractionInviteStore,
    InteractionInviteStore,
)

__all__ = [
    "EXTERNAL_SCHEMA_VERSION",
    "INTERACTION_KINDS",
    "AttachmentDeclaration",
    "ClientAuthorityRejected",
    "ExternalCanonicalSettlement",
    "ExternalInteractionGateway",
    "ExternalPrincipalUnverified",
    "ExternalPrincipalVerifier",
    "ExternalSubmissionCall",
    "ExternalSurfaceError",
    "InMemoryInteractionInviteStore",
    "InteractionGatewayError",
    "InteractionInvite",
    "InteractionInviteStatus",
    "InteractionInviteStore",
    "InteractionPayload",
    "InteractionSettlement",
    "InteractionSurface",
    "OidcExternalPrincipalVerifier",
    "OidcProvider",
    "RefusingExternalPrincipalVerifier",
    "ResponseRejected",
    "SurfaceDocument",
    "SurfaceSchemaRejected",
    "UploadRejected",
    "ValidatedResponse",
    "VerifiedExternalPrincipal",
    "canonical_binding",
    "guard_attachment",
    "is_canonical_binding",
    "parse_interaction_surface",
    "render_surface_document",
    "render_surface_page",
    "resolve_submission",
    "surface_from_pause",
    "surface_response_headers",
    "validate_response",
]
