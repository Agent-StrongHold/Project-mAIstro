"""Tenant branding and promotion policy — the server's answer, not the caller's (#2716).

Epic #2704 offers an optional Maistro trial after an *independently completed*
external interaction. The offer is marketing; the interaction is not. So the
policy that decides what a tenant's outward-facing surface may say has to be a
server-side decision made from state the caller does not hold, and the surface
that resolves the interaction has to be structurally incapable of carrying a
promotion (#2703: "Commercial adoption is optional and never gates
resolution").

Four tenant postures, from the issue's own list:

``standard``
    The platform's own product surface. The platform mark may appear, and an
    optional adoption offer may be rendered **off** the resolution surface.
``tenant_configured``
    The tenant presents itself, with the platform's co-mark. The tenant may
    narrow the offer further; it may never widen a mode's grant.
``white_label``
    The tenant's brand only. The platform mark is absent — and the surface
    still cannot promote, because "white label" is a branding posture, not a
    licence to advertise.
``transactional_only``
    The transaction and nothing else: no platform mark, no offer anywhere.

Two rules hold across all four and are the reason this module exists rather
than a boolean on a settings row:

* **The restricted (secure resolution) surface contains no promotion in any
  mode.** :data:`RESTRICTED_SURFACE_PROMOTION_MODES` is the reviewed set and it
  is empty; no tenant declaration, override, or stored document can add a mode
  to it. :mod:`maistro.branding.surface` enforces it structurally.
* **Branding cannot misrepresent the approver or the tenant.** The tenant
  identity in a projection is the *canonical* one resolved by the caller, and a
  configured display alias is refused when it claims a reserved platform or
  operator identity. Client-supplied identity claims are dropped at the seam,
  not re-decided here.

Ownership reconciliation (documented per the lane contract): ADR-019 keeps the
multi-tenant *store* in Stronghold, and epic #2704's decision child #2711 (D4,
who owns commercial state) is still open. Neither is a licence to guess. So
this module owns only the engine-side contract — the mode matrix, the strict
parse, and the derivation — and takes the tenant's declared posture as an
input document supplied by whatever authority the deployment designates. It
creates no tenant-config authority, no entitlement, and no commercial ledger,
and it is deliberately free of trial durations, credit amounts and reward
values, which only D1-D3 may set.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError

#: How the platform names itself on a surface. Deliberately a constant: a
#: tenant configures *its own* branding, and what it may never do is rename or
#: impersonate the platform (AC-3).
PLATFORM_DISPLAY_NAME = "Maistro"

#: Display names are shown next to a decision. Long enough for a real company
#: name, short enough that a payload cannot bury the question under it.
MAX_DISPLAY_NAME_CHARS = 120

#: The longest logo URL the surface will carry. A markup-bearing "URL" longer
#: than this is not a logo.
MAX_LOGO_URL_CHARS = 2_048

#: Identities no tenant may take for itself, normalized. Claiming one of these
#: is the exact misrepresentation AC-3 names: the approver is not "the
#: platform", and a tenant is not "system support".
RESERVED_IDENTITIES: frozenset[str] = frozenset(
    {
        "maistro",
        "maistroteam",
        "maistroconductor",
        "conductor",
        "agentconductor",
        "platform",
        "system",
        "support",
        "official",
        "administrator",
        "admin",
        "root",
        "security",
        "moderation",
    }
)


class BrandingMode(StrEnum):
    """One tenant's outward branding posture (#2716)."""

    STANDARD = "standard"
    TENANT_CONFIGURED = "tenant_configured"
    WHITE_LABEL = "white_label"
    TRANSACTIONAL_ONLY = "transactional_only"


class BrandingPolicyError(ValueError):
    """A declared branding policy cannot be honoured.

    Raised instead of silently narrowing: a tenant whose white-label request
    says "also advertise the trial" has asked for two incompatible things, and
    the answer is a refusal the operator can read, not a guess.
    """


#: Modes that may present the platform's own mark.
_PLATFORM_MARK_MODES: frozenset[BrandingMode] = frozenset(
    {BrandingMode.STANDARD, BrandingMode.TENANT_CONFIGURED}
)

#: Modes in which an optional adoption offer may be rendered *off* the
#: restricted surface (the post-resolution receipt, #2725). A tenant may narrow
#: this with ``adoption_offers_enabled``; it may never widen it.
_OFFER_MODES: frozenset[BrandingMode] = frozenset(
    {BrandingMode.STANDARD, BrandingMode.TENANT_CONFIGURED}
)

#: Modes that may substitute a configured display alias for the canonical
#: tenant name. ``standard`` and ``transactional_only`` present the platform's
#: and the transaction's own identity, so an alias there is a claim, not a
#: brand choice.
_ALIASABLE_MODES: frozenset[BrandingMode] = frozenset(
    {BrandingMode.TENANT_CONFIGURED, BrandingMode.WHITE_LABEL}
)

#: **The reviewed promotion set for the restricted surface: empty.**
#:
#: AC-2 says the restricted surface contains no promotion, and the way to make
#: that un-sabotageable is a set no caller can add to. The derivation lives in
#: :meth:`TenantBrandingPolicy.allows_promotion_on_restricted_surface`, and
#: ``tests/branding`` pins both that this set is empty and that no mode can
#: return ``True``.
RESTRICTED_SURFACE_PROMOTION_MODES: frozenset[BrandingMode] = frozenset()


def normalize_identity(value: str) -> str:
    """The comparison form of a display name: letters and digits, casefolded.

    Non-letter characters are dropped *before* compatibility folding, then the
    survivors are NFKC-folded and casefolded. The order is the point:
    ``MAISTRO\u2122`` keeps ``maistro`` (folding first would turn the mark sign
    into the letters ``TM``), and a full-width spelling folds to the same
    ``maistro``. A reserved-identity check that a trademark glyph or a
    full-width spelling could step over is not a check.
    """
    kept = "".join(
        char
        for char in str(value)
        if unicodedata.category(char).startswith("L") or unicodedata.category(char) == "Nd"
    )
    return unicodedata.normalize("NFKC", kept).casefold()


def visible_text(value: object) -> str:
    """NFKC-normalized text with invisible characters and edge whitespace gone.

    Format characters (zero-width space, bidi overrides, variation selectors)
    are how a name looks blank while carrying content, and how a display name
    hides a directive from the person reading it. They are removed, not
    refused: the text that remains is what the surface may show.
    """
    folded = unicodedata.normalize("NFKC", str(value))
    return "".join(char for char in folded if unicodedata.category(char) != "Cf").strip()


def clean_display_name(value: str, *, field: str = "display_name") -> str:
    """A single-line, control-character-free display name, or a refusal."""
    cleaned = visible_text(value)
    if not cleaned:
        raise BrandingPolicyError(f"{field} must not be blank")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise BrandingPolicyError(f"{field} must not contain control characters")
    if len(cleaned) > MAX_DISPLAY_NAME_CHARS:
        raise BrandingPolicyError(f"{field} exceeds {MAX_DISPLAY_NAME_CHARS} characters")
    return cleaned


def visible_token(value: object, *, field: str) -> str:
    """A non-blank, control-free identifier token (a principal id, a tenant id)."""
    cleaned = visible_text(value)
    if not cleaned:
        raise BrandingPolicyError(f"{field} must not be blank")
    if any(ord(char) < 32 or ord(char) == 127 for char in cleaned):
        raise BrandingPolicyError(f"{field} must not contain control characters")
    return cleaned


def safe_logo_url(value: str) -> str:
    """An https logo URL with no embedded credentials, or a refusal.

    A ``javascript:`` or ``data:`` "logo" is a script tag wearing a costume,
    and a URL carrying a userinfo component leaks a credential into a surface
    rendered to people who are not the tenant's operator.
    """
    cleaned = str(value).strip()
    if not cleaned:
        raise BrandingPolicyError("logo_url must not be blank")
    if len(cleaned) > MAX_LOGO_URL_CHARS:
        raise BrandingPolicyError(f"logo_url exceeds {MAX_LOGO_URL_CHARS} characters")
    if any(ord(char) < 32 or char.isspace() for char in cleaned):
        raise BrandingPolicyError("logo_url must not contain whitespace or control characters")
    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        # e.g. ``https://[`` — an unparseable URL is bad input, not a crash.
        raise BrandingPolicyError("logo_url is not a valid URL") from exc
    if parts.scheme != "https":
        raise BrandingPolicyError("logo_url must be an https URL")
    if not parts.netloc:
        raise BrandingPolicyError("logo_url must name a host")
    if "@" in parts.netloc:
        raise BrandingPolicyError("logo_url must not carry credentials")
    return cleaned


class TenantBrandingDeclaration(BaseModel):
    """What a tenant may *ask* for. Everything a surface shows is derived.

    ``extra="forbid"`` is the whole point of the type: a document naming a key
    this contract does not know — ``"gate_answer_on_trial": true``,
    ``"approver_display_name": "Maistro Admin"`` — is refused rather than
    interpreted, so an unknown knob cannot become an unreviewed authority.
    """

    model_config = ConfigDict(extra="forbid")

    mode: BrandingMode = BrandingMode.STANDARD
    #: A configured alias. Honoured only by the aliasable modes, and only after
    #: the reserved-identity check — see :meth:`_check_coherence`.
    display_name: str | None = None
    logo_url: str | None = None
    #: The tenant's own narrowing of the offer grant. ``None`` means "whatever
    #: my mode allows": the mode matrix is what grants an offer, and this field
    #: can only take it away. An explicit ``True`` in a mode that never offers
    #: is refused by :func:`validate_tenant_branding_declaration`.
    adoption_offers_enabled: bool | None = None


class TenantBrandingPolicy(BaseModel):
    """The resolved, frozen answer for one tenant.

    Constructed only by :func:`resolve_tenant_branding_policy`, so the derived
    properties below cannot be re-arranged by a caller: there is no field for
    "allow promotion" and no field for the platform mark's name.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str
    #: Canonical, server-resolved. AC-3's "cannot misrepresent the tenant"
    #: reads on this field: it is the name the *store* holds, optionally
    #: narrowed to a validated alias the tenant itself configured.
    tenant_display_name: str = Field(min_length=1)
    mode: BrandingMode
    logo_url: str | None = None
    #: Whether an optional adoption offer may be rendered *off* this surface.
    #: Never consulted for the restricted surface itself.
    adoption_offers_allowed: bool = False
    #: Set when the resolved name is an alias rather than the canonical name.
    display_name_is_alias: bool = False

    @property
    def shows_platform_mark(self) -> bool:
        """Whether this tenant's surfaces may carry the platform's own mark."""
        return self.mode in _PLATFORM_MARK_MODES

    @property
    def allows_promotion_on_restricted_surface(self) -> bool:
        """Always ``False`` — derived from the empty reviewed set (AC-2)."""
        return self.mode in RESTRICTED_SURFACE_PROMOTION_MODES

    @property
    def platform_mark(self) -> dict[str, str] | None:
        """The mark block to render, or ``None``.

        The platform's name is a constant of this module, never tenant input:
        a white-label tenant gets absence, and no tenant gets to rename it.
        """
        if not self.shows_platform_mark:
            return None
        return {"name": PLATFORM_DISPLAY_NAME}


def _honest_name(tenant_id: str, canonical_name: str) -> str:
    """A Workspace named "Maistro" does not get to print that on a decision surface.

    The canonical name is the tenant's own record, so it is not refused -- but
    when it claims a reserved platform or operator identity, the surface prints
    the tenant's id instead: an identifier is a fact, a borrowed name is a
    claim (AC-3).
    """
    return (
        tenant_id if normalize_identity(canonical_name) in RESERVED_IDENTITIES else canonical_name
    )


def default_policy(tenant_id: str, tenant_display_name: str) -> TenantBrandingPolicy:
    """The posture of a tenant that has never declared one.

    ``standard``, canonical name, no logo, offer permitted off-surface. It is
    the *least* surprising answer, and it is still promotion-free on the
    restricted surface like every other mode.
    """
    canonical = _require_tenant_id(tenant_id)
    return TenantBrandingPolicy(
        tenant_id=canonical,
        tenant_display_name=_honest_name(
            canonical, clean_display_name(tenant_display_name, field="tenant name")
        ),
        mode=BrandingMode.STANDARD,
        logo_url=None,
        adoption_offers_allowed=True,
    )


def _require_tenant_id(tenant_id: str) -> str:
    try:
        return visible_token(tenant_id, field="tenant_id")
    except BrandingPolicyError as exc:
        raise BrandingPolicyError("tenant_id is required to resolve a branding policy") from exc


def _check_coherence(declaration: TenantBrandingDeclaration) -> None:
    """Refuse a declaration that asks a mode to contradict its definition.

    A white-label tenant asking for platform advertising, or a transactional-only
    tenant asking for an offer, has asked for a surface the issue's acceptance
    criteria forbid. Saying so at the seam is the only way that mistake becomes
    visible instead of rendered.
    """
    if declaration.adoption_offers_enabled is True and declaration.mode not in _OFFER_MODES:
        raise BrandingPolicyError(
            f"mode {declaration.mode.value} never renders adoption offers; "
            "drop adoption_offers_enabled or choose a standard mode"
        )
    if declaration.display_name is not None and declaration.mode not in _ALIASABLE_MODES:
        raise BrandingPolicyError(
            f"mode {declaration.mode.value} presents the canonical tenant identity, "
            "not a configured display_name"
        )
    if declaration.logo_url is not None and declaration.mode is BrandingMode.TRANSACTIONAL_ONLY:
        raise BrandingPolicyError("mode transactional_only renders no logo")


def validate_tenant_branding_declaration(
    declaration: Mapping[str, Any],
) -> TenantBrandingDeclaration:
    """Parse one declared posture through the contract that is running now.

    Values are carriers, not validators: a model that checked itself on
    construction would make a stored record's legality depend on which version
    wrote it. This is the single place the current contract is applied -- to a
    document on its way in and to a record on its way out -- so a stored
    declaration and a served policy cannot disagree about what is legal. An
    unknown key, an unknown mode, an unprintable alias and an https-less logo
    all arrive here as :class:`BrandingPolicyError`, so a caller has one thing
    to catch.
    """
    if not isinstance(declaration, Mapping):
        raise BrandingPolicyError("a branding declaration must be a mapping")
    raw_alias = declaration.get("display_name")
    if isinstance(raw_alias, str) and normalize_identity(raw_alias) in RESERVED_IDENTITIES:
        # Checked on the un-normalized text: display-name cleaning applies
        # compatibility folding, which would turn ``Maistro\u2122`` into the
        # different-looking ``Maistro TM`` before anything compared it.
        raise BrandingPolicyError(f"display_name {raw_alias!r} claims a reserved platform identity")
    try:
        parsed = TenantBrandingDeclaration.model_validate(dict(declaration))
    except ValidationError as exc:
        raise BrandingPolicyError(str(exc)) from exc
    if parsed.display_name is not None:
        clean_display_name(parsed.display_name)
    if parsed.logo_url is not None:
        safe_logo_url(parsed.logo_url)
    _check_coherence(parsed)
    return parsed


def resolve_tenant_branding_policy(
    *,
    tenant_id: str,
    tenant_display_name: str,
    declaration: Mapping[str, Any] | None,
) -> TenantBrandingPolicy:
    """Derive one tenant's policy from its canonical identity + declared posture.

    ``declaration`` is the tenant's stored document (possibly ``None``). A
    document this contract cannot read raises
    :class:`BrandingPolicyError` — callers fall back to
    :func:`default_policy` and *say so*, because a silently-ignored white-label
    request would brand the surface as the platform's, which is a claim about
    the tenant the issue forbids.
    """
    canonical = _require_tenant_id(tenant_id)
    canonical_name = _honest_name(
        canonical, clean_display_name(tenant_display_name, field="tenant name")
    )
    if declaration is None:
        return default_policy(canonical, canonical_name)
    parsed = validate_tenant_branding_declaration(declaration)

    display_name = canonical_name
    is_alias = False
    logo_url = None
    if parsed.display_name is not None:
        # The *cleaned* text is what the surface prints. ``visible_text`` removes
        # the format characters a name can hide content behind (zero-width
        # spaces, bidi overrides), and a reserved-identity comparison made
        # against the raw string would not be a comparison against what a person
        # actually reads. AC-3 is about the rendered claim.
        alias = clean_display_name(parsed.display_name)
        normalized = normalize_identity(alias)
        if normalized in RESERVED_IDENTITIES:
            raise BrandingPolicyError(
                f"display_name {parsed.display_name!r} claims a reserved platform identity"
            )
        if normalized == normalize_identity(PLATFORM_DISPLAY_NAME):
            raise BrandingPolicyError("display_name may not rename the platform")
        display_name = alias
        is_alias = True
    if parsed.logo_url is not None:
        # Same rule as the alias: the validated form is the stored form, so the
        # string a renderer receives is the string the checks read.
        logo_url = safe_logo_url(parsed.logo_url)

    return TenantBrandingPolicy(
        tenant_id=canonical,
        tenant_display_name=display_name,
        mode=parsed.mode,
        logo_url=logo_url,
        adoption_offers_allowed=(
            parsed.mode in _OFFER_MODES and parsed.adoption_offers_enabled is not False
        ),
        display_name_is_alias=is_alias,
    )
