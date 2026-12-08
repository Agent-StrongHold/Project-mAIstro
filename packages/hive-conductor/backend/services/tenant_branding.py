"""Server-side resolution of one Workspace's branding policy (#2716).

The tenant's declared posture is Hive presentation state — the same
``workspace_presentations`` record that already holds ``theme_id`` and
``voice_tone_override``, keyed by the canonical Workspace id. Nothing else
reads it: every surface asks this module for the *resolved policy*, so the
decision is made from server-held state and a payload can never steer it.

Three rules this seam exists to keep:

* **One write path.** :func:`apply_branding_declaration` validates through
  core's contract before anything is stored, so a persisted document is always
  one the running contract can read; and it persists through
  ``workspace_authority.update_presentation``, the function that already owns
  Workspace presentation state. No second settings owner, no new durable store.
* **Fail closed, and say so.** A stored declaration that core's contract
  refuses anyway (written by an older build, or edited out of band) resolves to
  ``standard`` on the canonical identity, and the refusal is logged. It is
  never honoured, and it never blanks the surface: a resolution still has to be
  answerable.
* **Cross-tenant isolation is keyed, not filtered.** The policy is minted
  against the Workspace id the caller is authorized for, and its display
  identity is read from the canonical record for exactly that id. One
  Workspace's declaration cannot brand another's surface, because there is no
  call path that takes a name as an argument.

This module stores and resolves presentation only. It creates no entitlement,
no trial, and no commercial state, and holds no authority over a Run: epic
#2704's decision child #2711 (who owns commercial tenant configuration) is
still open, and per ADR-019 the multi-tenant *store* stays Stronghold's. When
#2703's external interaction contract lands it consumes the same resolved
policy through :func:`maistro.branding.project_restricted_surface` — one seam,
not a second one.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from maistro.branding.policy import (
    BrandingMode,
    BrandingPolicyError,
    TenantBrandingPolicy,
    default_policy,
    resolve_tenant_branding_policy,
    validate_tenant_branding_declaration,
)
from services.workspace_authority import (
    canonical_workspace_store,
    presentation_store,
    update_presentation,
)

logger = logging.getLogger("hive.tenant_branding")


class BrandingDeclarationRejected(ValueError):
    """An operator asked for a branding posture the policy contract refuses.

    Translated to ``422`` by the route: the refusal is the answer, and it
    names the reason instead of quietly storing something narrower.
    """


def _declared_document(workspace_id: str) -> dict[str, Any] | None:
    """The stored declaration as a plain document, or ``None``.

    Dumped rather than passed as an object so the parse path is the one any
    later connector-supplied document takes too: a stored model is not trusted
    to have been validated by the version now running.
    """
    presentation = presentation_store().get(workspace_id)
    if presentation is None or presentation.branding is None:
        return None
    return presentation.branding.model_dump(mode="json", exclude_none=True)


def _resolve_or_default(
    workspace_id: str, canonical_name: str, declared: dict[str, Any] | None
) -> TenantBrandingPolicy:
    try:
        return resolve_tenant_branding_policy(
            tenant_id=workspace_id,
            tenant_display_name=canonical_name,
            declaration=declared,
        )
    except BrandingPolicyError as exc:
        logger.warning(
            "tenant_branding_declaration_refused workspace_id=%s reason=%s", workspace_id, exc
        )
        try:
            return default_policy(workspace_id, canonical_name)
        except BrandingPolicyError:
            # A canonical name this contract will not print (blank, oversized,
            # control characters). The surface still has to resolve, so it gets
            # the id it is scoped to and no display claim at all.
            logger.warning("tenant_branding_canonical_name_unusable workspace_id=%s", workspace_id)
            return TenantBrandingPolicy(
                tenant_id=workspace_id,
                tenant_display_name=workspace_id,
                mode=BrandingMode.STANDARD,
            )


async def resolve_branding_policy(workspace_id: str) -> TenantBrandingPolicy:
    """The policy the server enforces for one Workspace's outward surfaces.

    Total by design: a missing canonical record resolves to the default
    posture on the Workspace id rather than raising, because refusing here
    would *gate* a resolution -- the one thing the epic forbids (#2704). What
    it withholds is the display claim: with no canonical identity there is no
    tenant name to print, and an invented one is exactly AC-3's
    misrepresentation. A declaration stored against a Workspace that has gone
    is ignored for the same reason: no canonical backing, no alias.
    """
    canonical = await _canonical_record(workspace_id)
    if canonical is None:
        logger.warning("tenant_branding_workspace_missing workspace_id=%s", workspace_id)
        return default_policy(workspace_id, workspace_id)
    return _resolve_or_default(workspace_id, canonical.name, _declared_document(workspace_id))


async def apply_branding_declaration(
    workspace_id: str, declaration: Mapping[str, Any]
) -> TenantBrandingPolicy:
    """Validate, persist, and return the effective policy for one Workspace.

    Validation runs *before* the write, so a rejected declaration leaves the
    previously stored policy in place rather than half-applying. The returned
    policy is the resolved one, which is not always what was asked for: a
    ``standard`` tenant gets the canonical name, not an alias, because the
    mode is what decides that (AC-1).
    """
    canonical = await _canonical_record(workspace_id)
    if canonical is None:
        raise BrandingDeclarationRejected(f"workspace {workspace_id!r} does not exist")
    try:
        parsed = validate_tenant_branding_declaration(dict(declaration))
        effective = resolve_tenant_branding_policy(
            tenant_id=workspace_id,
            tenant_display_name=canonical.name,
            declaration=parsed.model_dump(mode="json", exclude_none=True),
        )
    except BrandingPolicyError as exc:
        raise BrandingDeclarationRejected(str(exc)) from exc
    await update_presentation(workspace_id, branding=parsed)
    return effective


async def _canonical_record(workspace_id: str) -> Any:
    """The canonical Workspace record, or a rejection that names nothing.

    Used by the write path only: the read path has its own guard because a
    missing Workspace on a *surface* is a resolved-default case, while on a
    write it is a caller error.
    """
    store = await canonical_workspace_store()
    return await store.get(workspace_id)
