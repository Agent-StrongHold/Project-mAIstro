"""Tenant branding and promotion policy, enforced server-side (#2716).

Two halves, one contract:

* :mod:`maistro.branding.policy` — the four tenant postures (standard,
  tenant-configured, white-label, transactional-only), the strict parse of a
  tenant's declaration, and the derivation of what a mode may ever show.
* :mod:`maistro.branding.surface` — the projection onto a *restricted* surface:
  the payload a person is shown when asked to decide. It strips promotion, drops
  every identity claim a payload makes, and stamps the one identity block the
  server resolved.

The canonical execution model is untouched: this module governs *presentation*
of a Run's human pause and of the external interaction surface when #2703 lands.
It decides nothing about execution, owns no Run, NodeRun, or Attempt state,
grants no capability, and creates no store, scheduler, or event authority.
"""

from __future__ import annotations

from maistro.branding.policy import (
    MAX_DISPLAY_NAME_CHARS,
    PLATFORM_DISPLAY_NAME,
    RESTRICTED_SURFACE_PROMOTION_MODES,
    BrandingMode,
    BrandingPolicyError,
    TenantBrandingDeclaration,
    TenantBrandingPolicy,
    clean_display_name,
    default_policy,
    normalize_identity,
    resolve_tenant_branding_policy,
    safe_logo_url,
    validate_tenant_branding_declaration,
)
from maistro.branding.surface import (
    BRANDING_FIELD,
    IDENTITY_SEGMENTS,
    PROMOTION_SEGMENTS,
    RESOLUTION_FIELDS,
    DecisionAuthority,
    RestrictedSurface,
    SurfaceViolation,
    SurfaceViolationCode,
    key_segments,
    normalized_key,
    project_restricted_surface,
)

__all__ = [
    "BRANDING_FIELD",
    "IDENTITY_SEGMENTS",
    "MAX_DISPLAY_NAME_CHARS",
    "PLATFORM_DISPLAY_NAME",
    "PROMOTION_SEGMENTS",
    "RESOLUTION_FIELDS",
    "RESTRICTED_SURFACE_PROMOTION_MODES",
    "BrandingMode",
    "BrandingPolicyError",
    "DecisionAuthority",
    "RestrictedSurface",
    "SurfaceViolation",
    "SurfaceViolationCode",
    "TenantBrandingDeclaration",
    "TenantBrandingPolicy",
    "clean_display_name",
    "default_policy",
    "key_segments",
    "normalize_identity",
    "normalized_key",
    "project_restricted_surface",
    "resolve_tenant_branding_policy",
    "safe_logo_url",
    "validate_tenant_branding_declaration",
]
