"""Projecting a policy onto the restricted surface — the enforcement point (#2716).

The "restricted surface" is the payload a person is shown when they are asked
to decide: the human pause on a canonical Run today (``GET /v1/hitl/...``), and
the external resolution/receipt surface when epic #2703's contract lands. It is
*restricted* in one specific sense: nothing may be advertised on it, and
nothing on it may claim an identity the server did not resolve.

Why a projection rather than a template filter. The payload a node pauses with
is authored upstream — by an agent, a graph author, or a connector — and by the
time it reaches a person it *is* the thing they read as "what am I approving,
and who is asking?". So the seam that maps canonical state onto the
human-facing shape is where the decision belongs, and it has to be made from
server-held state: the resolved
:class:`~maistro.branding.policy.TenantBrandingPolicy`, plus the server's own
view of who holds the decision — never from a field of the payload.

Two guarantees, and the shapes here are what make them structural:

* **Promotion is never rendered, and never gates.** Content is classified by
  *key and marker*, never by prose: rewriting a person's question would itself
  gate the resolution. :data:`RESOLUTION_FIELDS` are the surface's own
  resolution frame and no rule in this module can drop them at the top level,
  so a payload that spells a load-bearing key like a marketing word is still
  answerable ("never gate a transactional interaction", #2704). Everything else
  promotional simply does not appear. A protected field that *carries a marker*
  keeps its key and loses the declaration: withholding the question would gate
  the transaction, and rendering a block that says it is an advert would break
  AC-2, so the marker is stripped, the block's children are projected by the
  ordinary rules, and the refusal is reported. One contract carve-out, and it
  is narrow: a key named ``payload`` opens the container that holds the task
  document ``human.delegate_to_role`` hands a reviewer, and inside it the
  claim heuristics run with narrowed vocabularies — contract-party words
  (``company``, ``sender``, ``offer``) do not strip the counterparty fields
  they honestly name — while everything that would misrepresent the decision
  holder, the tenant or the platform brand (``approver``, ``reviewer``,
  ``tenant``, ``brand``, ``logo``, …) and every other advertising word
  (``trial_offer``, ``upsell``, ``promo``, …) is still dropped and audited at
  every depth, along with the structural rules (server namespace, unsafe
  links, foreign tenants, declared markers). The carve-out covers
  counterparty vocabulary, nothing else: the guarantees above do not pause
  because a payload nested itself one level deeper.
* **Identity is stamped, not accepted.** Every key in the server's namespace
  (``_``-prefixed) and every approver/tenant/brand claim is dropped, and the
  projection then writes the one ``_branding`` block it resolved from policy.
  There is no path by which payload content changes what a surface says about
  who approves, whose tenant it is, or whether the platform's mark appears.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from maistro.branding.policy import (
    BrandingPolicyError,
    TenantBrandingPolicy,
    clean_display_name,
    visible_token,
)

#: The server's own namespace on a projected surface. A payload cannot write
#: it; the projection writes it last. Mirrors the HITL door's ``_pause`` rule,
#: which exists for the same reason: a responder must not name the state it is
#: answering (#244).
BRANDING_FIELD = "_branding"

#: How deep the projection walks before it stops. A payload is bounded
#: elsewhere, but a surface projector is not the place to speculate about
#: unbounded recursion: past this depth, content is dropped and reported.
MAX_SURFACE_DEPTH = 8

#: Field names the surface resolves *on*. They are protected from the promotion
#: and identity rules at the top level: an approval whose binding key happened
#: to be spelled like a marketing word still has to be answerable.
RESOLUTION_FIELDS: frozenset[str] = frozenset(
    {
        "answer",
        "answers",
        "approval_request_id",
        "approver_id",
        "approver_principal_id",
        "capability",
        "choices",
        "deadline",
        "details",
        "document",
        "draft",
        "expected_approval_request_id",
        "expires_at",
        "instructions",
        "node_id",
        "options",
        "paused_reason",
        "payload",
        "project_id",
        "question",
        "reason",
        "requested_capability",
        "reviewer_id",
        "reviewer_principal_id",
        "run_id",
        "subject",
        "summary",
        "title",
    }
)

#: Word segments that mean "this exists to sell something". Matched against
#: normalized key segments, so ``trial_offer`` and ``upsellBanner`` are caught
#: while ``options`` is not.
PROMOTION_SEGMENTS: frozenset[str] = frozenset(
    {
        "ad",
        "ads",
        "advertisement",
        "affiliate",
        "banner",
        "campaign",
        "cta",
        "deal",
        "discount",
        "marketing",
        "offer",
        "promo",
        "promotion",
        "promotional",
        "referral",
        "sale",
        "sponsor",
        "sponsorship",
        "trial",
        "upsell",
    }
)

#: Whole-word identity claims a payload is never allowed to make about the
#: surface: who it is from, who decides, whose tenant it is, who brands it.
IDENTITY_SEGMENTS: frozenset[str] = frozenset(
    {
        "approver",
        "as_tenant",
        "author",
        "brand",
        "branded",
        "branding",
        "company",
        "display_name",
        "from",
        "impersonate",
        "logo",
        "made_with",
        "merchant",
        "official",
        "organization",
        "powered",
        "reviewer",
        "sender",
        "signer",
        "signoff",
        "support",
        "tenant",
        "verified",
        "white_label",
        "workspace",
    }
)

#: A claim spelled with no separator (``brandingUrl``, ``poweredBy``) still has
#: to be seen. These are long and unambiguous enough to match as substrings.
_STRONG_PROMOTION_TOKENS: frozenset[str] = frozenset(
    {
        "advert",
        "banner",
        "campaign",
        "discount",
        "offer",
        "promo",
        "promotion",
        "referral",
        "sponsor",
        "trial",
        "upsell",
    }
)

_STRONG_IDENTITY_TOKENS: frozenset[str] = frozenset(
    {"approver", "branding", "impersonate", "logo", "powered", "reviewer", "tenantname", "white"}
)

#: What the identity screen still means *inside* a contract container. The
#: carve-out exists so a delegate contract's counterparty vocabulary
#: (``company``, ``sender``, ``merchant``, ``organization``, ``from``,
#: ``signer``, …) is not stripped from the document being decided on; what
#: AC-3 forbids anywhere on the surface — a key naming the decision holder,
#: the tenant or the platform brand — keeps screening at every depth. A
#: contract that names *its own* tenant is kept by the tenant-scope check
#: before this screen runs, so honesty is not caught in the net.
_CONTRACT_IDENTITY_SEGMENTS: frozenset[str] = IDENTITY_SEGMENTS - frozenset(
    {
        "author",
        "company",
        "display_name",
        "from",
        "merchant",
        "organization",
        "sender",
        "signer",
        "support",
    }
)

#: And the promotion screen inside a contract: ``offer`` leaves the set
#: because inside a contract ``offer*`` keys are the offer under negotiation
#: (``offer_amount``, ``counter_offer``), not a pitch. Every other advertising
#: word — ``trial``, ``promo``, ``upsell``, ``banner``, … — still drops.
_CONTRACT_PROMOTION_SEGMENTS: frozenset[str] = PROMOTION_SEGMENTS - frozenset({"offer"})
_CONTRACT_STRONG_PROMOTION_TOKENS: frozenset[str] = _STRONG_PROMOTION_TOKENS - frozenset({"offer"})
_CONTRACT_STRONG_IDENTITY_TOKENS: frozenset[str] = _STRONG_IDENTITY_TOKENS

#: Keys whose *value* is a display name — a costume even when the surrounding
#: name is innocuous, but only in combination (``title`` alone is a heading).
_IDENTITY_LEAF_NAMES: frozenset[str] = frozenset({"contact", "label", "name", "signature"})

#: Keys that scope a payload to a tenant. Kept only when they name the policy's
#: own tenant, so one tenant's stored payload cannot label itself another's.
_TENANT_SCOPE_NAMES: frozenset[str] = frozenset(
    {"account_id", "org_id", "organization_id", "tenant", "tenant_id", "workspace_id"}
)

#: A block may declare what it is: ``{"kind": "promo_banner"}``,
#: ``{"sponsored": true}``. Honoured in the drop direction only.
_BLOCK_KIND_NAMES: frozenset[str] = frozenset(
    {"block_kind", "block_type", "content_kind", "content_type", "kind", "type"}
)

#: Boolean "this is an ad" flags.
_PROMOTION_FLAG_NAMES: frozenset[str] = frozenset(
    {"is_ad", "is_promo", "is_promotion", "is_sponsored", "is_upsell", "promotional", "sponsored"}
)

#: Key segments naming a link, checked for a scheme no untrusted payload may
#: hand to a renderer.
_LINK_SEGMENTS: frozenset[str] = frozenset(
    {"avatar", "href", "icon", "image", "link", "src", "uri", "url"}
)

_UNSAFE_LINK_PREFIXES = ("javascript:", "data:", "vbscript:", "file:")

#: The projection's "drop this value" marker — distinct from a legitimate empty
#: mapping that survived.
_DROP: Any = object()


class SurfaceViolationCode(StrEnum):
    """Why the projection dropped something. Reported, never silently applied."""

    PROMOTIONAL = "promotional"
    IDENTITY_CLAIM = "identity_claim"
    FOREIGN_TENANT = "foreign_tenant"
    UNSAFE_LINK = "unsafe_link"
    DEPTH_LIMIT = "depth_limit"


@dataclass(frozen=True)
class SurfaceViolation:
    """One dropped piece of a surface, with the path it was dropped from.

    Deliberately value-free: what got scrubbed is often exactly what must not be
    copied into a log a different audience can read, and the door's audit row is
    built from these three fields and nothing else.
    """

    path: str
    key: str
    code: SurfaceViolationCode


@dataclass(frozen=True)
class DecisionAuthority:
    """Who the server says holds the decision — never what the payload claims.

    Built by the caller from canonical state (the bound reviewer on a pause,
    the acting principal on a receipt). A ``label`` here is trusted because it
    was resolved, not because it was well-formed: that is the whole difference
    between this field and an ``approver_display_name`` in a payload.
    """

    principal_id: str
    label: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "principal_id", visible_token(self.principal_id, field="principal_id")
        )
        if self.label is not None:
            try:
                object.__setattr__(self, "label", clean_display_name(self.label, field="label"))
            except BrandingPolicyError:
                # A canonical record with an unusable display name still names
                # its principal: the id is the honest half, so the label goes.
                object.__setattr__(self, "label", None)

    def block(self) -> dict[str, str | None]:
        """The identity block the surface renders for the decision holder."""
        return {"principal_id": self.principal_id, "label": self.label}


@dataclass(frozen=True)
class RestrictedSurface:
    """The projected, human-facing payload plus what was refused.

    Keys are stringified on the way out: a surface is a document someone
    renders, and a payload that arrives with a tuple for a key has no business
    being shown to a person deciding on a Run.
    """

    payload: dict[str, Any]
    violations: tuple[SurfaceViolation, ...]


def key_segments(value: str) -> list[str]:
    """The word segments of a key, camel/snake/kebab-insensitive and folded.

    ``"Trial Offer"``, ``"trial_offer"``, ``"trialOffer"`` and ``"TRIAL-OFFER"``
    all yield ``["trial", "offer"]``; the classification rules are only as good
    as this normalization, which is why it is exported and pinned directly.
    """
    text = unicodedata.normalize("NFKC", str(value))
    segments: list[str] = []
    current: list[str] = []
    for index, char in enumerate(text):
        if not char.isalnum():
            if current:
                segments.append("".join(current).casefold())
                current = []
            continue
        previous = text[index - 1] if index else ""
        if char.isupper() and (previous.islower() or previous.isdigit()) and current:
            segments.append("".join(current).casefold())
            current = []
        current.append(char)
    if current:
        segments.append("".join(current).casefold())
    return segments


def normalized_key(value: str) -> str:
    """The canonical comparison form of a key: ``"trialOffer"`` -> ``"trial_offer"``."""
    return "_".join(key_segments(value))


def _claims_identity(key: str, segments: frozenset[str]) -> bool:
    """True when a key asserts who the surface is from, for, or of.

    The server's namespace is handled by the caller before this: ``_branding``
    and ``_pause`` are spelled, not normalized, and normalization folds the
    leading underscore away.
    """
    if segments & IDENTITY_SEGMENTS:
        return True
    if any(token in key for token in _STRONG_IDENTITY_TOKENS):
        return True
    return bool(segments & _IDENTITY_LEAF_NAMES) and len(segments) > 1


def _is_promotional(key: str, segments: frozenset[str]) -> bool:
    if segments & PROMOTION_SEGMENTS:
        return True
    return any(token in key for token in _STRONG_PROMOTION_TOKENS)


def _carries_copy(value: Any) -> bool:
    """Whether a value can actually render a sentence someone is sold on.

    A promotional-looking key holding a number or a flag is a datum, not an
    advert: dropping ``trial_period_days: 30`` from an approval would gate the
    transaction on a naming coincidence, which is the failure #2704 names. A
    string, a block, or a list can all *say* something, so those go.
    """
    if isinstance(value, (bytes, bytearray)):
        return False
    if isinstance(value, str):
        return bool(value.strip())
    return isinstance(value, (Mapping, Sequence))


def _is_unsafe_link(segments: frozenset[str], value: Any) -> bool:
    if not segments & _LINK_SEGMENTS or not isinstance(value, str):
        return False
    # Whitespace is folded out before comparing because renderers strip it
    # from URLs too: a scheme split as ``java\tscript:`` is executable script
    # by the time it renders, and a strip()-only probe would wave it through.
    probe = "".join(unicodedata.normalize("NFKC", value).split()).casefold()
    return probe.startswith(_UNSAFE_LINK_PREFIXES)


#: Kind/type *values* that declare an advertisement, matched as word segments
#: so compound genres (``promo_banner``, ``sponsored_card``) are caught.
#: Deliberately narrower than :data:`PROMOTION_SEGMENTS`: a ``kind``/``type``
#: value states a document genre, and ``offer_letter`` (correspondence),
#: ``trial_balance`` (accounting) and ``referral_letter`` are transactional
#: genres — reading them as declarations would strip the contract's own
#: marker and audit honest business data as promotion.
ADVERTISEMENT_VALUE_SEGMENTS: frozenset[str] = frozenset(
    {
        "ad",
        "ads",
        "advert",
        "advertisement",
        "banner",
        "cta",
        "marketing",
        "promo",
        "promotion",
        "promotional",
        "sponsor",
        "sponsored",
        "sponsorship",
        "upsell",
    }
)


def _is_promotion_marker(name: Any, value: Any) -> bool:
    """Whether one entry declares its block an advert: ``kind: promo_banner``.

    Split out of :func:`_declares_promotion` because a protected resolution
    field has to remove the marker it is carrying, not merely notice it.
    """
    key = normalized_key(str(name))
    if key in _BLOCK_KIND_NAMES and isinstance(value, str):
        return bool(_segments_of(value) & ADVERTISEMENT_VALUE_SEGMENTS)
    return key in _PROMOTION_FLAG_NAMES and value is True


def _declares_promotion(mapping: Mapping[Any, Any]) -> bool:
    """Whether a block says of itself that it exists to sell something."""
    return any(_is_promotion_marker(name, value) for name, value in mapping.items())


def _segments_of(value: str) -> frozenset[str]:
    return frozenset(key_segments(value))


def _project_promotional_mapping(
    value: Mapping[Any, Any],
    *,
    policy: TenantBrandingPolicy,
    path: str,
    depth: int,
    violations: list[SurfaceViolation],
    protected: bool,
    container: bool,
) -> Any:
    """Handle a mapping that declares itself promotional.

    AC-2 meets "never gate" here: a protected resolution field cannot be
    withheld — dropping the question would gate the transaction, which #2704
    forbids more firmly than it forbids an advert — but a block that declares
    itself a promotion is not *rendered* as one either. So the declaring
    entries go, the rest of the block is projected by the ordinary structural
    rules, and the refusal is reported. Only an unprotected block is dropped
    whole: nothing ordinary may survive by declaring itself an advert.
    """
    violations.append(
        SurfaceViolation(
            path=path, key=path.rsplit(".", 1)[-1], code=SurfaceViolationCode.PROMOTIONAL
        )
    )
    if not protected:
        return _DROP
    stripped = {name: item for name, item in value.items() if not _is_promotion_marker(name, item)}
    return _project_mapping(
        stripped,
        policy=policy,
        path=path,
        depth=depth,
        violations=violations,
        protected=protected,
        container=container,
    )


def _project_value(
    value: Any,
    *,
    policy: TenantBrandingPolicy,
    path: str,
    depth: int,
    violations: list[SurfaceViolation],
    protected: bool,
    container: bool,
) -> Any:
    """One payload value, or :data:`_DROP` when the surface must not carry it."""
    if depth > MAX_SURFACE_DEPTH:
        violations.append(
            SurfaceViolation(path=path, key="depth", code=SurfaceViolationCode.DEPTH_LIMIT)
        )
        return _DROP
    if isinstance(value, Mapping):
        if _declares_promotion(value):
            return _project_promotional_mapping(
                value,
                policy=policy,
                path=path,
                depth=depth,
                violations=violations,
                protected=protected,
                container=container,
            )
        return _project_mapping(
            value,
            policy=policy,
            path=path,
            depth=depth,
            violations=violations,
            protected=protected,
            container=container,
        )
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        return value
    projected: list[Any] = []
    for index, item in enumerate(value):
        result = _project_value(
            item,
            policy=policy,
            path=f"{path}[{index}]",
            depth=depth + 1,
            violations=violations,
            protected=False,
            container=container,
        )
        if result is not _DROP:
            projected.append(result)
    return projected


def _child_path(parent: str, name: str) -> str:
    """Dotted path for a child key, or bare name at the root."""
    return f"{parent}.{name}" if parent else name


def _check_tenant_scope(
    normalized: str,
    value: Any,
    *,
    policy: TenantBrandingPolicy,
    child_path: str,
    violations: list[SurfaceViolation],
) -> bool | None:
    """Check whether a key scopes the payload to a tenant.

    Returns ``None`` when the key is not a tenant-scope name, ``True`` when
    the value matches the policy's tenant (keep as-is), and ``False`` when it
    names a foreign tenant (drop, recording a violation).
    """
    if normalized not in _TENANT_SCOPE_NAMES:
        return None
    if str(value).strip() == policy.tenant_id:
        return True
    violations.append(
        SurfaceViolation(path=child_path, key=normalized, code=SurfaceViolationCode.FOREIGN_TENANT)
    )
    return False


def _check_identity_or_promotional(
    normalized: str,
    segments: frozenset[str],
    value: Any,
    *,
    child_path: str,
    violations: list[SurfaceViolation],
    contract: bool = False,
) -> bool:
    """True when the entry should be dropped for identity or promotional reasons.

    ``contract`` narrows the vocabularies to the container screens: the words
    that describe a contract's counterparty and its offer stop claiming, but
    every surface-identity and advertising word still drops.
    """
    if contract:
        claimed = bool(segments & _CONTRACT_IDENTITY_SEGMENTS) or any(
            token in normalized for token in _CONTRACT_STRONG_IDENTITY_TOKENS
        )
        promotional = bool(segments & _CONTRACT_PROMOTION_SEGMENTS) or any(
            token in normalized for token in _CONTRACT_STRONG_PROMOTION_TOKENS
        )
    else:
        claimed = _claims_identity(normalized, segments)
        promotional = _is_promotional(normalized, segments)
    if claimed:
        violations.append(
            SurfaceViolation(
                path=child_path, key=normalized, code=SurfaceViolationCode.IDENTITY_CLAIM
            )
        )
        return True
    if promotional and _carries_copy(value):
        violations.append(
            SurfaceViolation(path=child_path, key=normalized, code=SurfaceViolationCode.PROMOTIONAL)
        )
        return True
    return False


def _screen_entry(
    name: str,
    normalized: str,
    segments: frozenset[str],
    value: Any,
    *,
    policy: TenantBrandingPolicy,
    child_path: str,
    depth: int,
    violations: list[SurfaceViolation],
    container: bool,
) -> str:
    """The claim screens for one entry: ``"drop"``, ``"keep"``, or ``"project"``.

    ``"drop"`` means the entry leaves the surface, a violation already
    recorded; ``"keep"`` means the value is kept verbatim (an honest tenant
    scope); ``"project"`` means it survives to structural projection. Inside
    a contract container (``container``) the claim screens run with the
    narrowed contract vocabularies; a top-level resolution frame skips them
    for its own key (the frame may not be withheld) but still takes the
    unsafe-link check, which screens every entry at every depth.
    """
    if name.startswith("_"):
        # The server's namespace. Whatever it is called, a payload writing
        # an underscore-prefixed key is writing the surface's own identity
        # or execution state, which is the claim AC-3 refuses.
        violations.append(
            SurfaceViolation(path=child_path, key=name, code=SurfaceViolationCode.IDENTITY_CLAIM)
        )
        return "drop"
    frame = depth == 0 and normalized in RESOLUTION_FIELDS
    if not frame:
        tenant = _check_tenant_scope(
            normalized, value, policy=policy, child_path=child_path, violations=violations
        )
        if tenant is False:
            return "drop"
        if tenant is True:
            return "keep"
        if _check_identity_or_promotional(
            normalized,
            segments,
            value,
            child_path=child_path,
            violations=violations,
            contract=container,
        ):
            return "drop"
    if _is_unsafe_link(segments, value):
        violations.append(
            SurfaceViolation(path=child_path, key=name, code=SurfaceViolationCode.UNSAFE_LINK)
        )
        return "drop"
    return "project"


def _project_mapping(
    mapping: Mapping[Any, Any],
    *,
    policy: TenantBrandingPolicy,
    path: str,
    depth: int,
    violations: list[SurfaceViolation],
    protected: bool,
    container: bool,
) -> dict[str, Any]:
    """Project one mapping's entries, recording every refusal.

    ``protected`` means this mapping's keys are not re-judged by the
    identity/promotion heuristics; ``container`` means that hold came from a
    contract container and sticks to the whole subtree. Two things grant it:

    * a resolution field at the top level — the surface's own frame, kept so a
      payload cannot withhold the question by spelling it like a marketing
      word. That grant covers the *key* only: the frame's children are still
      screened (a banner written as ``question`` is an advert, and its
      identity claims are still claims).
    * a key named ``payload`` — the contract field a HITL node hands the
      reviewer (``human.delegate_to_role``'s task document). Its business
      fields (``company``, ``offer_amount``, ``sender_email``) are the thing
      being decided on, not surface branding, so counterparty words do not
      strip them at depth. Everything that would misrepresent the decision
      holder, the tenant or the platform brand, every other advertising word,
      and a foreign tenant scope still drop and are audited — the carve-out
      covers counterparty vocabulary, not the ACs. Structural checks still
      apply, and a block that *declares* itself a promotion still loses the
      declaration and is audited.

    ``protected`` is the narrower of the two grants: it keeps a *declared*
    promotional block from being dropped wholesale (a frame key may not be
    withheld), but only ``container`` suspends part of the heuristics.
    """
    out: dict[str, Any] = {}
    for key, value in mapping.items():
        name = str(key)
        normalized = normalized_key(name)
        segments = _segments_of(name)
        cp = _child_path(path, name)
        verdict = _screen_entry(
            name,
            normalized,
            segments,
            value,
            policy=policy,
            child_path=cp,
            depth=depth,
            violations=violations,
            container=container,
        )
        if verdict == "drop":
            continue
        if verdict == "keep":
            out[name] = value
            continue
        # A ``payload`` key opens a contract container wherever it appears;
        # inside one, the hold is sticky. A frame key protects only its own
        # key — its children go through the ordinary rules.
        frame = depth == 0 and normalized in RESOLUTION_FIELDS
        child_container = container or normalized == "payload"
        projected = _project_value(
            value,
            policy=policy,
            path=cp,
            depth=depth + 1,
            violations=violations,
            protected=frame or child_container,
            container=child_container,
        )
        if projected is not _DROP:
            out[name] = projected
    return out


def project_restricted_surface(
    policy: TenantBrandingPolicy,
    payload: Mapping[Any, Any],
    *,
    authority: DecisionAuthority | None = None,
) -> RestrictedSurface:
    """Render one tenant's restricted surface from a payload it cannot steer.

    The projection is total: no payload makes it raise, and no payload makes it
    withhold the surface's own resolution frame. It cannot *add* promotion
    either — the ``_branding`` block it stamps is the only identity a surface
    may state, and ``adoption_surface`` says where the *next* surface (the
    post-resolution receipt, #2725) may offer, never here.
    """
    violations: list[SurfaceViolation] = []
    if policy.allows_promotion_on_restricted_surface:  # pragma: no cover - reviewed set is empty
        # AC-2 is not a knob. Reaching this line means a mode was added to
        # RESTRICTED_SURFACE_PROMOTION_MODES; the projector refuses rather than
        # advertising on a surface where a person is deciding.
        raise BrandingPolicyError(
            "the restricted resolution surface renders no promotion in any mode"
        )
    projected = _project_mapping(
        payload,
        policy=policy,
        path="",
        depth=0,
        violations=violations,
        protected=False,
        container=False,
    )
    projected[BRANDING_FIELD] = {
        "mode": policy.mode.value,
        "tenant_id": policy.tenant_id,
        "tenant_display_name": policy.tenant_display_name,
        # Honest attribution: the surface says whether the name it prints is
        # the canonical record or a configured alias (AC-3).
        "tenant_display_name_is_alias": policy.display_name_is_alias,
        "platform_mark": policy.platform_mark,
        "logo_url": policy.logo_url,
        "adoption_surface": "post_resolution" if policy.adoption_offers_allowed else "none",
        "promotion_on_this_surface": "never",
        "decision_authority": authority.block() if authority is not None else None,
    }
    return RestrictedSurface(payload=projected, violations=tuple(violations))
