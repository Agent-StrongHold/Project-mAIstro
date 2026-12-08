"""External interaction surfaces over the canonical HITL spine (epic #2703, A7 #2720).

One public surface today: :mod:`maistro.interactions.external_surface`, the
schema-driven representation of a governed human interaction — approval,
clarification, structured input, review/edit, artifact submission — for a host
that is *outside* the product's navigation and whose visitor holds no
mAIstro account.

This package owns no lifecycle, no store, no scheduler and no authorization
path. A surface is a projection of a canonical waiting NodeRun (the
``Goal → Graph → Run → NodeRun → Attempt`` spine keeps that truth in
``maistro.graph.durable_runs``), and every resolution it describes is a call
on an existing governed seam (``maistro.extensions.ui.GOVERNED_ROUTES``).
"""

from __future__ import annotations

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

__all__ = [
    "EXTERNAL_SCHEMA_VERSION",
    "INTERACTION_KINDS",
    "AttachmentDeclaration",
    "ClientAuthorityRejected",
    "ExternalSubmissionCall",
    "ExternalSurfaceError",
    "InteractionSurface",
    "ResponseRejected",
    "SurfaceDocument",
    "SurfaceSchemaRejected",
    "UploadRejected",
    "ValidatedResponse",
    "guard_attachment",
    "parse_interaction_surface",
    "render_surface_document",
    "render_surface_page",
    "resolve_submission",
    "surface_from_pause",
    "surface_response_headers",
    "validate_response",
]
