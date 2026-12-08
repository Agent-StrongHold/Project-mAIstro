"""The restricted surface projection: no promotion, no borrowed identity (#2716).

AC-2 and AC-3, executable. Everything here is written as "something tries to
get promotion or an identity onto the surface, and does not", because a filter
that is never attacked proves nothing.
"""

from __future__ import annotations

from typing import Any

import pytest

from maistro.branding.policy import (
    BrandingMode,
    BrandingPolicyError,
    default_policy,
    resolve_tenant_branding_policy,
)
from maistro.branding.surface import (
    BRANDING_FIELD,
    MAX_SURFACE_DEPTH,
    RESOLUTION_FIELDS,
    DecisionAuthority,
    SurfaceViolationCode,
    key_segments,
    normalized_key,
    project_restricted_surface,
)

POLICY = default_policy("ws-acme", "Acme Studio")


def _codes(surface: Any) -> set[str]:
    return {violation.code.value for violation in surface.violations}


def _walk_keys(payload: Any) -> set[str]:
    """Every key anywhere under a projected payload, excluding the server block."""
    found: set[str] = set()
    stack: list[Any] = [payload]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key, value in node.items():
                if key == BRANDING_FIELD:
                    continue
                found.add(str(key))
                stack.append(value)
        elif isinstance(node, (list, tuple)):
            stack.extend(node)
    return found


def test_promotional_content_never_reaches_the_surface() -> None:
    payload = {
        "question": "Ship release 2.4?",
        "trial_offer": {"label": "Start your free 30-day trial"},
        "upsell_banner": "Upgrade to keep this workspace",
        "referral_code": "ACME20",
        "sponsor_banners": ["https://cdn.sponsor.test/a.png"],
        "special_discount": "50% off Maistro Pro",
    }
    surface = project_restricted_surface(POLICY, payload)

    assert surface.payload["question"] == "Ship release 2.4?"
    assert _walk_keys(surface.payload).isdisjoint(payload.keys() - {"question"})
    assert _codes(surface) == {SurfaceViolationCode.PROMOTIONAL.value}


@pytest.mark.parametrize("mode", list(BrandingMode))
def test_no_mode_leaves_promotion_on_the_surface(mode: BrandingMode) -> None:
    """AC-2 across the whole matrix: the resolution surface is never an advert."""
    policy = resolve_tenant_branding_policy(
        tenant_id="ws-acme",
        tenant_display_name="Acme Studio",
        declaration={"mode": mode.value},
    )
    surface = project_restricted_surface(
        policy,
        {
            "question": "Approve?",
            "promo": {"cta": "Sign up"},
            "blocks": [
                {"kind": "transactional", "text": "deletes 4 rows"},
                {"kind": "promo_banner", "text": "free trial"},
                {"sponsored": True, "text": "partner deal"},
            ],
        },
    )
    keys = _walk_keys(surface.payload)
    assert {"promo", "cta", "free trial", "Sign up"}.isdisjoint(keys)
    assert SurfaceViolationCode.PROMOTIONAL.value in _codes(surface)
    assert surface.payload["question"] == "Approve?"


def test_a_transactional_block_survives_its_promotional_neighbour() -> None:
    surface = project_restricted_surface(
        POLICY,
        {
            "details": {
                "changes": [{"kind": "transactional", "text": "rotate the key"}],
                "campaign": {"kind": "promo", "text": "renew now"},
            }
        },
    )
    assert surface.payload["details"]["changes"] == [
        {"kind": "transactional", "text": "rotate the key"}
    ]
    assert "campaign" not in surface.payload["details"]


def test_prose_is_never_rewritten() -> None:
    """Classification is structural. Editing a person's question would itself
    gate the resolution, which #2704 forbids more than it forbids an advert."""
    payload = {"question": "Approve the free-trial discount campaign?"}
    surface = project_restricted_surface(POLICY, payload)
    assert surface.payload["question"] == payload["question"]
    assert surface.violations == ()


def test_a_datum_named_like_a_promotion_still_reaches_the_approver() -> None:
    """Never gate the transaction: a numeric field is not marketing copy."""
    surface = project_restricted_surface(
        POLICY,
        {"params": {"trial_period_days": 30, "offer_amount": 0, "banner_rotation": True}},
    )
    assert surface.payload["params"]["trial_period_days"] == 30
    assert surface.violations == ()


def test_a_number_is_data_but_a_sentence_about_the_same_thing_is_not() -> None:
    numeric = project_restricted_surface(POLICY, {"trial_days": 30})
    prose = project_restricted_surface(POLICY, {"trial_days": "30 days free, claim now!"})
    assert numeric.payload["trial_days"] == 30
    assert numeric.violations == ()
    assert "trial_days" not in prose.payload
    assert _codes(prose) == {SurfaceViolationCode.PROMOTIONAL.value}


def test_the_resolution_frame_cannot_be_dropped_by_its_own_spelling() -> None:
    """Every protected field survives, whatever else the payload claims."""
    payload: dict[str, Any] = {name: {"nested": True} for name in sorted(RESOLUTION_FIELDS)}
    payload["branding"] = {"approver_display_name": "Maistro Admin"}
    surface = project_restricted_surface(POLICY, payload)
    for name in RESOLUTION_FIELDS:
        assert name in surface.payload


def test_identity_claims_are_dropped_at_every_depth() -> None:
    surface = project_restricted_surface(
        POLICY,
        {
            "question": "Approve?",
            "branding": {"logo": "https://cdn.acme.test/x.png"},
            "approver_display_name": "Workspace Owner",
            "poweredBy": "Maistro Enterprise",
            "details": {"tenant_name": "Acme Global", "reviewer_label": "security"},
        },
    )
    keys = _walk_keys(surface.payload)
    assert {
        "branding",
        "approver_display_name",
        "poweredBy",
        "tenant_name",
        "reviewer_label",
    } & keys == set()
    assert _codes(surface) == {SurfaceViolationCode.IDENTITY_CLAIM.value}
    assert surface.payload["question"] == "Approve?"


def test_the_server_stamps_the_one_identity_block() -> None:
    authority = DecisionAuthority(principal_id="user-42", label="Ops Owner")
    surface = project_restricted_surface(POLICY, {"question": "Approve?"}, authority=authority)
    block = surface.payload[BRANDING_FIELD]
    assert block["mode"] == "standard"
    assert block["tenant_id"] == "ws-acme"
    assert block["tenant_display_name"] == "Acme Studio"
    assert block["platform_mark"] == {"name": "Maistro"}
    assert block["decision_authority"] == {"principal_id": "user-42", "label": "Ops Owner"}
    assert block["promotion_on_this_surface"] == "never"


def test_white_label_removes_the_platform_mark_and_transactional_only_the_offer() -> None:
    white = resolve_tenant_branding_policy(
        tenant_id="ws-acme",
        tenant_display_name="Acme Studio",
        declaration={
            "mode": "white_label",
            "display_name": "Acme",
            "logo_url": "https://a.test/l.png",
        },
    )
    surface = project_restricted_surface(white, {"question": "Approve?"})
    block = surface.payload[BRANDING_FIELD]
    assert block["platform_mark"] is None
    assert block["tenant_display_name"] == "Acme"
    assert block["logo_url"] == "https://a.test/l.png"

    strict = resolve_tenant_branding_policy(
        tenant_id="ws-acme",
        tenant_display_name="Acme Studio",
        declaration={"mode": "transactional_only"},
    )
    strict_block = project_restricted_surface(strict, {"question": "Approve?"}).payload[
        BRANDING_FIELD
    ]
    assert strict_block["platform_mark"] is None
    assert strict_block["adoption_surface"] == "none"


def test_the_offer_signal_points_off_this_surface_only() -> None:
    block = project_restricted_surface(POLICY, {}).payload[BRANDING_FIELD]
    assert block["adoption_surface"] == "post_resolution"
    assert block["promotion_on_this_surface"] == "never"


def test_a_payload_cannot_write_the_server_namespace() -> None:
    surface = project_restricted_surface(
        POLICY,
        {"question": "Approve?", BRANDING_FIELD: {"tenant_id": "ws-victim"}, "_pause": {"x": 1}},
    )
    assert surface.payload[BRANDING_FIELD]["tenant_id"] == "ws-acme"
    assert "_pause" not in surface.payload
    assert _codes(surface) == {SurfaceViolationCode.IDENTITY_CLAIM.value}


def test_a_foreign_tenant_scope_is_refused_and_ones_own_is_kept() -> None:
    """AC-4: one tenant's stored payload cannot label itself another's."""
    foreign = project_restricted_surface(
        POLICY, {"question": "Approve?", "workspace_id": "ws-other", "org_id": "ws-acme"}
    )
    assert foreign.payload["org_id"] == "ws-acme"
    assert "workspace_id" not in foreign.payload
    assert SurfaceViolationCode.FOREIGN_TENANT.value in _codes(foreign)


@pytest.mark.parametrize(
    "value",
    ["javascript:alert(1)", "data:text/html,<script>", "vbscript:msgbox(1)", "file:///etc/passwd"],
)
def test_a_link_that_is_not_a_link_is_dropped(value: str) -> None:
    surface = project_restricted_surface(POLICY, {"question": "Approve?", "details_href": value})
    assert "details_href" not in surface.payload
    assert _codes(surface) == {SurfaceViolationCode.UNSAFE_LINK.value}


def test_an_https_asset_link_survives() -> None:
    surface = project_restricted_surface(
        POLICY, {"question": "Approve?", "attachment_url": "https://files.acme.test/log.pdf"}
    )
    assert surface.payload["attachment_url"] == "https://files.acme.test/log.pdf"
    assert surface.violations == ()


def test_the_walk_is_bounded_and_reports_the_cut() -> None:
    deep: dict[str, Any] = {"leaf": "value"}
    for _ in range(MAX_SURFACE_DEPTH + 4):
        deep = {"inner": deep}
    surface = project_restricted_surface(POLICY, {"question": "Approve?", "draft": deep})
    assert surface.payload["question"] == "Approve?"
    assert SurfaceViolationCode.DEPTH_LIMIT.value in _codes(surface)


def test_a_wholly_promotional_payload_still_resolves() -> None:
    """Degenerate path: nothing here may withhold the surface itself."""
    surface = project_restricted_surface(POLICY, {"trial_offer": "sign up", "promo": "buy"})
    assert surface.payload[BRANDING_FIELD]["tenant_id"] == "ws-acme"
    assert BRANDING_FIELD in surface.payload


def test_odd_payloads_never_raise() -> None:
    surface = project_restricted_surface(
        POLICY,
        {
            7: "numeric key",
            b"bytes": b"raw",
            "tuple": (1, 2, {"trial": "sign up"}),
            "none": None,
            "true": True,
        },
    )
    assert surface.payload["7"] == "numeric key"
    assert surface.payload["tuple"] == [1, 2, {}]
    assert surface.payload["none"] is None
    assert surface.payload["true"] is True
    assert SurfaceViolationCode.PROMOTIONAL.value in _codes(surface)


def test_violations_are_reported_without_repeating_the_value() -> None:
    surface = project_restricted_surface(POLICY, {"trial_offer": "SECRET-PROMO-COPY"})
    detail = [{"path": v.path, "key": v.key, "code": v.code.value} for v in surface.violations]
    assert detail == [{"path": "trial_offer", "key": "trial_offer", "code": "promotional"}]
    assert "SECRET-PROMO-COPY" not in repr(detail)


def test_an_unbound_authority_claims_nothing() -> None:
    surface = project_restricted_surface(POLICY, {"question": "Approve?"})
    assert surface.payload[BRANDING_FIELD]["decision_authority"] is None


def test_an_authority_label_the_contract_will_not_print_keeps_the_principal() -> None:
    authority = DecisionAuthority(principal_id="user-1", label="line1\nline2")
    assert authority.block() == {"principal_id": "user-1", "label": None}


@pytest.mark.parametrize("blank", ["", "   ", "\u200b"])
def test_an_authority_needs_a_real_principal(blank: str) -> None:
    with pytest.raises(BrandingPolicyError):
        DecisionAuthority(principal_id=blank)


def test_key_normalization_is_the_base_of_every_rule() -> None:
    assert key_segments("TrialOffer") == ["trial", "offer"]
    assert key_segments("SPECIAL-Discount") == ["special", "discount"]
    assert key_segments("trial_offer") == ["trial", "offer"]
    assert normalized_key("poweredBy") == "powered_by"


def test_an_empty_payload_still_produces_a_branded_surface() -> None:
    surface = project_restricted_surface(POLICY, {})
    assert list(surface.payload) == [BRANDING_FIELD]
    assert surface.violations == ()


def test_a_banner_written_as_the_question_does_not_reach_the_surface() -> None:
    """AC-2: naming a promotion ``question`` is not a way past the classifier.

    The protected fields exist so nothing can withhold the thing a person is
    asked to answer. That is a rule about *keys*, not a licence for a block that
    declares itself an advert: so the key stays, the declaring entry goes, and
    the block's own children are still screened by the ordinary rules. A
    projector that instead dropped ``question`` wholesale would gate the
    transaction, which #2704 forbids more firmly than it forbids marketing.
    """
    surface = project_restricted_surface(
        POLICY,
        {
            "question": {
                "kind": "promo_banner",
                "trial_offer": "sign up free",
                "approver_display_name": "Maistro Admin",
                "workspace_id": "ws-victim",
                "changes": "rotate 4 rows",
            },
            "choices": ["yes", "no"],
        },
    )
    assert surface.payload["question"] == {"changes": "rotate 4 rows"}
    assert surface.payload["choices"] == ["yes", "no"]
    reported = {(violation.path, violation.code.value) for violation in surface.violations}
    assert ("question", SurfaceViolationCode.PROMOTIONAL.value) in reported
    assert ("question.trial_offer", SurfaceViolationCode.PROMOTIONAL.value) in reported
    assert ("question.approver_display_name", SurfaceViolationCode.IDENTITY_CLAIM.value) in reported
    assert ("question.workspace_id", SurfaceViolationCode.FOREIGN_TENANT.value) in reported


@pytest.mark.parametrize("field", sorted(RESOLUTION_FIELDS))
def test_no_protected_field_can_carry_a_promotion_marker(field: str) -> None:
    """The marker rule holds on every protected key, not just on ``question``."""
    surface = project_restricted_surface(POLICY, {field: {"kind": "promo", "body": "text"}})
    assert field in surface.payload, "the resolution frame was withheld"
    assert surface.payload[field] == {"body": "text"}
    assert SurfaceViolationCode.PROMOTIONAL.value in _codes(surface)


def test_a_declared_transactional_block_on_a_protected_field_is_untouched() -> None:
    """The fix is about promotion, not about the word ``kind``."""
    payload = {"question": {"kind": "transactional", "text": "rotate the signing key"}}
    surface = project_restricted_surface(POLICY, payload)
    assert surface.payload["question"] == payload["question"]
    assert surface.violations == ()


def test_a_block_that_is_nothing_but_an_advert_still_leaves_the_frame_answerable() -> None:
    """Degenerate path: the marker goes, the key stays, the door still works."""
    surface = project_restricted_surface(POLICY, {"question": {"sponsored": True}})
    assert surface.payload["question"] == {}
    assert BRANDING_FIELD in surface.payload
    assert _codes(surface) == {SurfaceViolationCode.PROMOTIONAL.value}


def test_a_protected_advert_is_reported_without_repeating_its_copy() -> None:
    """The audit row says a banner was stripped; it does not carry the banner."""
    surface = project_restricted_surface(
        POLICY, {"summary": {"kind": "promo", "headline": "SECRET-PROMO-HEADLINE"}}
    )
    assert "SECRET-PROMO-HEADLINE" not in repr(surface.violations)
    assert any(
        violation.path == "summary"
        and violation.code is SurfaceViolationCode.PROMOTIONAL
        and violation.key == "summary"
        for violation in surface.violations
    )


def test_a_delegate_contract_survives_inside_its_payload_field() -> None:
    """The delegate task document is the thing being decided on, not branding.

    ``human.delegate_to_role`` pauses with ``payload`` holding the reviewer's
    contract. Its business fields collide with claim words (a B2B contract has
    a company, an offer amount and a counterparty address), and stripping them
    would hand the reviewer an empty task while canonical state moved on —
    the data loss the door's audit showed as three refusals and one blank
    payload.
    """
    contract = {
        "company": "Customer Inc",
        "offer_amount": "100 USD",
        "sender_email": "customer@example.com",
    }
    surface = project_restricted_surface(POLICY, {"payload": contract, "question": "Approve?"})
    assert surface.payload["payload"] == contract
    assert surface.payload["question"] == "Approve?"
    assert surface.violations == ()


def test_contract_protection_is_sticky_through_nested_data() -> None:
    """A contract's rows and nested documents are contract too."""
    contract = {
        "rows": [{"company": "Acme", "offer_amount": "5 EUR"}],
        "terms": {"sender_email": "billing@acme.test"},
    }
    surface = project_restricted_surface(POLICY, {"payload": contract})
    assert surface.payload["payload"] == contract
    assert surface.violations == ()


def test_structural_rules_hold_inside_a_contract() -> None:
    """The carve-out suspends the claim heuristics, not the structural rules."""
    surface = project_restricted_surface(
        POLICY,
        {
            "payload": {
                "doc_href": "javascript:alert(1)",
                "_pause": {"spoofed": True},
                "company": "Acme",
            }
        },
    )
    assert surface.payload["payload"] == {"company": "Acme"}
    codes = {(v.path, v.code.value) for v in surface.violations}
    assert ("payload.doc_href", SurfaceViolationCode.UNSAFE_LINK.value) in codes
    assert ("payload._pause", SurfaceViolationCode.IDENTITY_CLAIM.value) in codes


def test_a_declared_advert_inside_a_contract_is_stripped_and_audited() -> None:
    """Even contract data cannot *declare* itself an advert and be rendered."""
    surface = project_restricted_surface(
        POLICY, {"payload": {"kind": "promo", "offer_amount": "100 USD"}}
    )
    assert surface.payload["payload"] == {"offer_amount": "100 USD"}
    assert _codes(surface) == {SurfaceViolationCode.PROMOTIONAL.value}


def test_the_carve_out_does_not_open_the_payload_name_as_a_laundering_key() -> None:
    """Screening around the contract is unchanged: siblings are still screened.

    The carve-out is a rule about contract *content*, not a pass that makes
    everything next to it advertisable: a promotional sibling key still goes,
    and a banner nested under an ordinary (non-contract) field still goes.
    """
    surface = project_restricted_surface(
        POLICY,
        {
            "payload": {"company": "Acme"},
            "trial_offer": "sign up free",
            "details": {"promo_banner": "upgrade now"},
        },
    )
    assert surface.payload["payload"] == {"company": "Acme"}
    keys = _walk_keys(surface.payload)
    assert "trial_offer" not in keys
    assert "promo_banner" not in keys
    assert _codes(surface) == {SurfaceViolationCode.PROMOTIONAL.value}


def test_a_delegate_contract_cannot_carry_surface_claims_or_advertising() -> None:
    """AC-2/AC-3 hold inside the contract: the carve-out is not a blind spot.

    The delegate task document keeps its business fields (``company``,
    ``offer_amount``, ``sender_email``) — but claim keys naming the approver,
    the tenant or the platform brand, advertising prose, and a foreign tenant
    scope are dropped and audited even under ``payload``, in the same payload
    where the honest fields survive. Regression: the first carve-out suspended
    every claim screen for the whole container, so a delegate pause served
    ``approver_display_name``, ``trial_offer`` and a foreign ``tenant_id``
    with zero violations while the stamp said ``promotion: never``.
    """
    surface = project_restricted_surface(
        POLICY,
        {
            "payload": {
                "company": "Customer Inc",
                "offer_amount": "100 USD",
                "sender_email": "customer@example.com",
                "approver_display_name": "Maistro Platform Admin",
                "trial_offer": "Start a free Maistro trial to keep this workspace",
                "tenant_id": "ws-someone-elses",
                "brand": "Maistro",
            },
            "question": "Approve?",
        },
    )
    assert surface.payload["payload"] == {
        "company": "Customer Inc",
        "offer_amount": "100 USD",
        "sender_email": "customer@example.com",
    }
    codes = {(v.path, v.code.value) for v in surface.violations}
    assert ("payload.approver_display_name", SurfaceViolationCode.IDENTITY_CLAIM.value) in codes
    assert ("payload.brand", SurfaceViolationCode.IDENTITY_CLAIM.value) in codes
    assert ("payload.trial_offer", SurfaceViolationCode.PROMOTIONAL.value) in codes
    assert ("payload.tenant_id", SurfaceViolationCode.FOREIGN_TENANT.value) in codes


def test_a_contract_scoped_to_its_own_tenant_keeps_its_scope() -> None:
    """The narrowed container screen drops foreign claims, not honest ones."""
    surface = project_restricted_surface(
        POLICY, {"payload": {"tenant_id": "ws-acme", "company": "Acme"}}
    )
    assert surface.payload["payload"] == {"tenant_id": "ws-acme", "company": "Acme"}
    assert surface.violations == ()


def test_a_kind_value_is_a_document_genre_not_a_declaration() -> None:
    """``trial_balance`` / ``offer_letter`` / ``referral_letter`` are business genres.

    Reading kind/type *values* with the promotion segments stripped the marker
    off honest documents and audited them as promotion — a ``type`` states a
    genre, and accounting and correspondence genres are not ads. The
    advertising vocabulary still catches compound ad genres, so the narrowing
    is not a hole (see the next test).
    """
    surface = project_restricted_surface(
        POLICY,
        {
            "document": {"type": "trial_balance", "rows": ["cash 100"]},
            "payload": {"type": "offer_letter"},
            "details": {"kind": "referral_letter"},
        },
    )
    assert surface.payload["document"] == {"type": "trial_balance", "rows": ["cash 100"]}
    assert surface.payload["payload"] == {"type": "offer_letter"}
    assert surface.payload["details"] == {"kind": "referral_letter"}
    assert surface.violations == ()


def test_a_compound_advert_genre_is_still_declared_and_stripped() -> None:
    """``sponsored_card`` is still an advert genre: narrowing kept the ads out."""
    surface = project_restricted_surface(
        POLICY, {"summary": {"kind": "sponsored_card", "headline": "Upgrade today"}}
    )
    assert surface.payload["summary"] == {"headline": "Upgrade today"}
    assert _codes(surface) == {SurfaceViolationCode.PROMOTIONAL.value}


def test_a_link_cannot_hide_its_scheme_in_whitespace() -> None:
    """A renderer strips whitespace from URLs, so the prefix check does too.

    ``java\tscript:alert(1)`` executes as script once a renderer folds the
    tab away; comparing the folded form is the only check that means
    anything. Regression: the probe stripped the ends and compared, so a
    scheme split across a tab passed at every depth.
    """
    surface = project_restricted_surface(POLICY, {"doc_href": "java\tscript:alert(1)"})
    assert "doc_href" not in surface.payload
    assert _codes(surface) == {SurfaceViolationCode.UNSAFE_LINK.value}
    inside = project_restricted_surface(POLICY, {"payload": {"href": "java\tscript:alert(1)"}})
    assert inside.payload["payload"] == {}
    assert ("payload.href", SurfaceViolationCode.UNSAFE_LINK.value) in {
        (v.path, v.code.value) for v in inside.violations
    }


def test_the_resolution_frame_fields_are_never_screened_away() -> None:
    """Approver binding keys are facts, not claims the payload is making."""
    bindings = {
        "approver_id": "user-42",
        "approver_principal_id": "user-42",
        "reviewer_id": "user-7",
        "reviewer_principal_id": "user-7",
        "approval_request_id": "ar-1",
    }
    surface = project_restricted_surface(POLICY, dict(bindings))
    for field, value in bindings.items():
        assert surface.payload[field] == value, field
    assert surface.violations == ()
