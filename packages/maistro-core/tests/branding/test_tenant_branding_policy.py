"""Tenant branding policy: the four postures and what none of them may do (#2716).

These are the *contract* half of the acceptance criteria. The enforcement half
lives in ``test_restricted_surface_projection.py`` next door, and the served
half in ``packages/hive-conductor/backend/tests/test_tenant_branding_policy.py``.

The tests are written against the shapes a hostile or mistaken caller would
actually produce -- a stored document, a payload field, an operator's typo --
because the criteria are prohibitions: no promotion on the restricted surface,
no brand that misrepresents the approver or the tenant. A prohibition is only
evidence when something tries to break it.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from maistro.branding.policy import (
    MAX_DISPLAY_NAME_CHARS,
    PLATFORM_DISPLAY_NAME,
    RESTRICTED_SURFACE_PROMOTION_MODES,
    BrandingMode,
    BrandingPolicyError,
    TenantBrandingDeclaration,
    clean_display_name,
    default_policy,
    normalize_identity,
    resolve_tenant_branding_policy,
    safe_logo_url,
)

ALL_MODES = list(BrandingMode)


def _resolve(mode: BrandingMode, **overrides: object):  # type: ignore[no-untyped-def]
    return resolve_tenant_branding_policy(
        tenant_id="ws-acme",
        tenant_display_name="Acme Studio",
        declaration={"mode": mode.value, **overrides},
    )


def test_every_declared_mode_resolves_on_the_canonical_identity() -> None:
    """AC-1: each of the four postures is a real, reachable server decision."""
    for mode in BrandingMode:
        policy = _resolve(mode)
        assert policy.mode is mode
        assert policy.tenant_id == "ws-acme"
        assert policy.tenant_display_name == "Acme Studio"


def test_the_reviewed_restricted_surface_promotion_set_is_empty() -> None:
    """AC-2 at its source: there is no mode that promotes on the resolution surface.

    If a future change adds a mode to this set, every surface projection that
    reads it silently starts advertising on an approval -- so the set itself is
    pinned, not only its effect.
    """
    assert frozenset() == RESTRICTED_SURFACE_PROMOTION_MODES


@pytest.mark.parametrize("mode", ALL_MODES)
def test_no_mode_permits_promotion_on_the_restricted_surface(mode: BrandingMode) -> None:
    assert _resolve(mode).allows_promotion_on_restricted_surface is False


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (BrandingMode.STANDARD, True),
        (BrandingMode.TENANT_CONFIGURED, True),
        (BrandingMode.WHITE_LABEL, False),
        (BrandingMode.TRANSACTIONAL_ONLY, False),
    ],
)
def test_only_the_two_platform_visible_modes_carry_the_mark(
    mode: BrandingMode, expected: bool
) -> None:
    policy = _resolve(mode)
    assert policy.shows_platform_mark is expected
    assert (policy.platform_mark is not None) is expected


def test_the_platform_mark_name_is_a_constant_of_the_contract() -> None:
    """AC-3: a tenant configures its own brand, never the platform's name.

    There is no field on the declaration that can say what Maistro is called;
    the response shape is asserted so adding such a knob is a visible change.
    """
    assert set(TenantBrandingDeclaration.model_fields) == {
        "mode",
        "display_name",
        "logo_url",
        "adoption_offers_enabled",
    }
    for mode in BrandingMode:
        mark = _resolve(mode).platform_mark
        if mark is not None:
            assert mark == {"name": PLATFORM_DISPLAY_NAME}


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (BrandingMode.STANDARD, True),
        (BrandingMode.TENANT_CONFIGURED, True),
        (BrandingMode.WHITE_LABEL, False),
        (BrandingMode.TRANSACTIONAL_ONLY, False),
    ],
)
def test_the_offer_grant_follows_the_mode_matrix(mode: BrandingMode, expected: bool) -> None:
    """Which tenants may offer a trial *off* the resolution surface (#2725)."""
    assert _resolve(mode).adoption_offers_allowed is expected


def test_a_tenant_may_opt_out_of_offers_and_nothing_else() -> None:
    """AC-4's opt-out: declining promotion narrows the surface, not the transaction."""
    policy = _resolve(BrandingMode.STANDARD, adoption_offers_enabled=False)
    assert policy.adoption_offers_allowed is False
    assert policy.mode is BrandingMode.STANDARD
    assert policy.shows_platform_mark is True


def test_a_tenant_cannot_widen_a_mode_it_did_not_choose() -> None:
    with pytest.raises(BrandingPolicyError, match="never renders adoption offers"):
        _resolve(BrandingMode.WHITE_LABEL, adoption_offers_enabled=True)


@pytest.mark.parametrize("mode", [BrandingMode.WHITE_LABEL, BrandingMode.TRANSACTIONAL_ONLY])
def test_an_omitted_offer_flag_does_not_widen_the_mode(mode: BrandingMode) -> None:
    """The narrowing field defaults to "mode decides", never to "yes"."""
    assert _resolve(mode).adoption_offers_allowed is False


def test_an_alias_is_honoured_only_by_the_modes_that_brand_themselves() -> None:
    for mode in (BrandingMode.TENANT_CONFIGURED, BrandingMode.WHITE_LABEL):
        policy = _resolve(mode, display_name="Acme Design Co.")
        assert policy.tenant_display_name == "Acme Design Co."
        assert policy.display_name_is_alias is True
    for mode in (BrandingMode.STANDARD, BrandingMode.TRANSACTIONAL_ONLY):
        with pytest.raises(BrandingPolicyError, match="canonical tenant identity"):
            _resolve(mode, display_name="Acme Design Co.")


@pytest.mark.parametrize(
    "claim",
    [
        "Maistro",
        "mAIstro",
        "MAISTRO\u2122",
        "\uff2d\uff21\uff29\uff33\uff34\uff32\uff2f",  # full-width Maistro
        "  system  ",
        "Support",
        "Admin",
        "Agent Conductor",
    ],
)
def test_a_brand_may_not_take_a_reserved_identity(claim: str) -> None:
    """AC-3: branding cannot misrepresent who operates the surface."""
    with pytest.raises(BrandingPolicyError, match="reserved platform identity"):
        _resolve(BrandingMode.WHITE_LABEL, display_name=claim)


def test_a_workspace_named_after_the_platform_prints_its_id_instead() -> None:
    """AC-3 covers the tenant's own record, not just a configured alias.

    A Workspace called "Maistro" is a fact about a row; printing it on a
    surface someone is deciding on is a claim about who operates the surface.
    """
    policy = default_policy("ws-9", "Maistro")
    assert policy.tenant_display_name == "ws-9"
    resolved = resolve_tenant_branding_policy(
        tenant_id="ws-9", tenant_display_name="System", declaration=None
    )
    assert resolved.tenant_display_name == "ws-9"


def test_an_unknown_knob_is_refused_rather_than_interpreted() -> None:
    """A field this contract does not know must not become an authority."""
    with pytest.raises(ValidationError):
        TenantBrandingDeclaration.model_validate({"gate_answer_on_trial": True})


def test_a_declaration_cannot_name_its_own_promotion_knob() -> None:
    with pytest.raises(ValidationError):
        TenantBrandingDeclaration.model_validate({"mode": "white_label", "promote": "trial"})


@pytest.mark.parametrize(
    "url",
    [
        "http://cdn.acme.test/logo.png",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "https://user:pw@cdn.acme.test/logo.png",
        "https:///logo.png",
        "https://cdn.acme.test/a b.png",
        "https://[",
        "",
    ],
)
def test_a_logo_url_that_is_not_a_plain_https_asset_is_refused(url: str) -> None:
    with pytest.raises((BrandingPolicyError, ValidationError)):
        safe_logo_url(url)


def test_a_usable_logo_round_trips() -> None:
    assert safe_logo_url("https://cdn.acme.test/logo.png") == "https://cdn.acme.test/logo.png"


def test_display_names_are_single_line_and_bounded() -> None:
    with pytest.raises(BrandingPolicyError):
        clean_display_name("   ")
    with pytest.raises(BrandingPolicyError):
        clean_display_name("Acme\x00 Studio")
    with pytest.raises(BrandingPolicyError):
        clean_display_name("A" * (MAX_DISPLAY_NAME_CHARS + 1))
    assert clean_display_name("  Acme Studio ") == "Acme Studio"


def test_an_undeclared_tenant_gets_the_standard_posture() -> None:
    policy = default_policy("ws-new", "Fresh Workspace")
    assert policy.mode is BrandingMode.STANDARD
    assert policy.tenant_display_name == "Fresh Workspace"
    assert policy.logo_url is None
    assert policy.allows_promotion_on_restricted_surface is False


@pytest.mark.parametrize(
    ("tenant_id", "name"),
    [("  ", "Acme"), ("ws-1", "   "), ("ws-1", "\u200b")],
)
def test_a_policy_needs_a_real_tenant_and_a_real_name(tenant_id: str, name: str) -> None:
    with pytest.raises(BrandingPolicyError):
        resolve_tenant_branding_policy(
            tenant_id=tenant_id, tenant_display_name=name, declaration=None
        )


def test_a_non_mapping_declaration_is_refused() -> None:
    with pytest.raises(BrandingPolicyError):
        resolve_tenant_branding_policy(
            tenant_id="ws-1",
            tenant_display_name="Acme",
            declaration=["standard"],  # type: ignore[arg-type]
        )


def test_resolving_one_tenant_cannot_read_another_s_identity() -> None:
    """AC-4 cross-tenant: one tenant's branding never lands on another's surface.

    Tenant A configured an alias; tenant B declared nothing. Each policy is
    keyed and named from its own canonical record, so B's surface prints B.
    """
    first = resolve_tenant_branding_policy(
        tenant_id="ws-a",
        tenant_display_name="Acme",
        declaration={"mode": "tenant_configured", "display_name": "Acme Private Label"},
    )
    second = resolve_tenant_branding_policy(
        tenant_id="ws-b", tenant_display_name="Beta", declaration=None
    )
    assert first.tenant_id == "ws-a"
    assert first.tenant_display_name == "Acme Private Label"
    assert second.tenant_id == "ws-b"
    assert second.tenant_display_name == "Beta"
    assert second.display_name_is_alias is False
    assert second.logo_url is None


def test_a_stored_policy_cannot_be_rewritten_by_its_holder() -> None:
    """The resolved answer is frozen: no surface gets to narrow or widen it."""
    policy = _resolve(BrandingMode.WHITE_LABEL)
    with pytest.raises(ValidationError):
        policy.mode = BrandingMode.STANDARD  # type: ignore[misc]


def test_normalize_identity_folds_every_respelling_of_one_name() -> None:
    assert normalize_identity("mAIstro") == normalize_identity("MAISTRO\u2122")
    assert normalize_identity("\uff2d\uff41\uff49\uff53\uff54\uff52\uff4f") == "maistro"
    assert normalize_identity(" Acme-Studio ") == "acmestudio"


def test_a_configured_alias_is_stored_as_the_text_the_surface_prints() -> None:
    """AC-3: the printed name is the validated name, not the bytes it arrived in.

    ``visible_text`` exists because format characters are how a display name
    looks like one thing while rendering as another: a zero-width space and a
    right-to-left override between two letters let the reader's bidi algorithm
    decide what the tenant is called. The contract compares the cleaned text and
    keeps the cleaned text, so what a person reads is what was reviewed.
    """
    policy = _resolve(BrandingMode.WHITE_LABEL, display_name=" Acme\u200b\u202eDesign\u200b Co. ")
    assert policy.tenant_display_name == "AcmeDesign Co."
    assert policy.display_name_is_alias is True
    assert all(char not in policy.tenant_display_name for char in "\u200b\u202e")


@pytest.mark.parametrize(
    "hidden",
    ["\u200bmaistro", "MAIS\u200bTRO", "maistro\u202e "],
)
def test_an_alias_hiding_a_reserved_name_in_invisible_characters_is_refused(hidden: str) -> None:
    """The reserved check reads the rendered text, not the bytes it arrived in."""
    with pytest.raises(BrandingPolicyError, match="reserved platform identity"):
        _resolve(BrandingMode.WHITE_LABEL, display_name=hidden)


def test_an_alias_of_nothing_printable_is_refused_rather_than_printed() -> None:
    """Degenerate alias: whitespace and format characters are not a brand."""
    with pytest.raises(BrandingPolicyError, match="must not be blank"):
        _resolve(BrandingMode.WHITE_LABEL, display_name="\u200b \u200b ")


def test_a_stored_logo_url_is_kept_in_the_form_that_was_checked() -> None:
    """The scheme check and the stored string are the same string (#2716).

    ``safe_logo_url`` trims before it parses, so a padded URL passes the check.
    Storing the untrimmed original handed the decision about that padding to
    whatever renderer read the field, instead of to the contract that approved it.
    """
    policy = _resolve(BrandingMode.TENANT_CONFIGURED, logo_url="  https://cdn.acme.test/l.png  ")
    assert policy.logo_url == "https://cdn.acme.test/l.png"
