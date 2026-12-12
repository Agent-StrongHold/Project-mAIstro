"""Route-seam dormancy gate for the Turing cognitive surface (#54).

The #54 owner ruling of 2026-12-01 (full dormancy, Option B) disables the
Turing chat/execution surface until the M5 future-cognitive-runtime ADR is
accepted, and requires the disable to be enforced *at the seam*: the routers
stay mounted but every execution-bearing request is refused fail-closed,
rather than relying on the frontend being absent or the service being
undeployed. This module is that seam — one FastAPI dependency the gated
routes must pass before any admission, persistence, or provider work happens.

Gated (fail-closed 503 while dormant):

- ``POST /v1/chat`` — the canonical chat execution surface (the #753/#784
  bridge; the mount itself carries the dependency in ``main.create_app``);
- ``POST /v1/feed`` — the Turing-internal producer publishing lane (the
  blog/reflection/curiosity/emotion producers' vault_write seam);
- ``PATCH /v1/admin/mood`` and ``PATCH /v1/admin/facet`` — self-model
  mutation.

Served while dormant (domain state, not cognition): the health probes, the
auth lane, and every read — state snapshot, feed listing/detail, and the
admin self-model GET. Conversation/self-model data stays preserved as domain
state, exactly as the ruling requires.
"""

from __future__ import annotations

from fastapi import HTTPException

from .config import cognition_enabled

#: The refusal names dormancy and its governing ruling, and points the
#: operator at the one explicit knob that can re-open the surface. That is
#: configuration guidance, not an invitation: activation presumes the M5
#: future-cognitive-runtime ADR governance has been accepted.
DORMANT_DETAIL = (
    "Turing cognitive surface is dormant (#54 owner ruling 2026-12-01): "
    "chat execution, producer publishing, and self-model mutation are "
    "disabled at the route seam until the M5 future-cognitive-runtime ADR "
    "is accepted; TURING_COGNITION_ENABLED must be explicitly set to serve "
    "this route"
)


def require_cognition_enabled() -> None:
    """Route dependency: refuse fail-closed while Turing is dormant (#54).

    Solved before the handler, so a refused request never reaches canonical
    admission, the Run spine, the state stores, or a provider — the surface
    is disabled at the seam, not merely hidden. Served only when the
    operator has set an explicit affirmative ``TURING_COGNITION_ENABLED``.
    """
    if not cognition_enabled():
        raise HTTPException(status_code=503, detail=DORMANT_DETAIL)
