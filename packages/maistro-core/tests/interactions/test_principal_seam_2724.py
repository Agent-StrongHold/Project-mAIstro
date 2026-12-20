"""Unit coverage for the verified external principal seam (#2724).

The door-level vectors (``tests/test_external_interaction_production_vectors_2724.py``)
exercise the seam through the shipped HTTP routes; these nodes pin the seam's own
invariants at the library boundary: the canonical binding is injective and
bounded, non-binding identities are never authorized material, and the
fail-closed verifier refuses every claim it was not composed to vouch.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from maistro.graph.durable_runs.interaction import InteractionAssuranceFloor
from maistro.interactions.principal import (
    ExternalPrincipalUnverified,
    RefusingExternalPrincipalVerifier,
    VerifiedExternalPrincipal,
    canonical_binding,
    is_canonical_binding,
)


class TestCanonicalBinding:
    """The identity key invites and verified principals compare on."""

    def test_binding_is_the_documented_length_prefixed_form(self) -> None:
        assert canonical_binding("entra", "abc") == "5:entra:abc"

    def test_binding_is_injective_across_provider_subject_splits(self) -> None:
        """Two (provider, subject) pairs can never render as one string."""
        first = canonical_binding("1:a", "b:c")
        second = canonical_binding("1:a:b", "c")
        assert first != second

    def test_binding_refuses_blank_and_oversized_parts(self) -> None:
        with pytest.raises(ExternalPrincipalUnverified):
            canonical_binding("  ", "subject")
        with pytest.raises(ExternalPrincipalUnverified):
            canonical_binding("entra", " ")
        with pytest.raises(ExternalPrincipalUnverified):
            canonical_binding("e" * 257, "subject")
        with pytest.raises(ExternalPrincipalUnverified):
            canonical_binding("entra", "s" * 513)

    def test_parser_accepts_only_what_the_minter_writes(self) -> None:
        assert is_canonical_binding(canonical_binding("entra", "abc"))
        assert not is_canonical_binding("recipient@example.test")
        assert not is_canonical_binding("5:entra")
        assert not is_canonical_binding("abc:entra:abc")
        assert not is_canonical_binding("5::abc")
        assert not is_canonical_binding("5:entra:")


class TestVerifiedPrincipal:
    """Identity evidence carries an assurance floor the door can enforce."""

    def test_binding_property_matches_the_minting_helper(self) -> None:
        principal = VerifiedExternalPrincipal(provider="entra", subject="abc")
        assert principal.binding == canonical_binding("entra", "abc")

    def test_email_is_metadata_and_never_the_key(self) -> None:
        renamed = VerifiedExternalPrincipal(
            provider="entra",
            subject="abc",
            email="old@example.test",
            email_verified=True,
        )
        after_rename = renamed.model_copy(update={"email": "new@example.test"})
        assert renamed.binding == after_rename.binding

    def test_frozen_and_closed(self) -> None:
        principal = VerifiedExternalPrincipal(provider="entra", subject="abc")
        with pytest.raises(ValidationError):
            principal.provider = "google"  # type: ignore[misc]
        with pytest.raises(ValidationError):
            VerifiedExternalPrincipal(provider="entra", subject="abc", seat="admin")  # type: ignore[call-arg]

    def test_satisfies_none_accepts_any_verified_principal(self) -> None:
        principal = VerifiedExternalPrincipal(provider="entra", subject="abc")
        assert principal.satisfies(None)

    def test_floor_comparison_is_monotonic(self) -> None:
        base = VerifiedExternalPrincipal(
            provider="entra", subject="abc", assurance_floor=InteractionAssuranceFloor.AUTHENTICATED
        )
        assert base.satisfies(InteractionAssuranceFloor.AUTHENTICATED)
        assert not base.satisfies(InteractionAssuranceFloor.STEP_UP)
        assert not base.satisfies(InteractionAssuranceFloor.SIGNATURE)
        stepped = base.model_copy(update={"assurance_floor": InteractionAssuranceFloor.STEP_UP})
        assert stepped.satisfies(InteractionAssuranceFloor.AUTHENTICATED)


class TestRefusingVerifier:
    """The shipped default refuses every claim, so an uncomposed door is inert."""

    async def test_every_credential_is_refused(self) -> None:
        verifier = RefusingExternalPrincipalVerifier()
        for credential in (None, "", "proof-anything", "bearer x"):
            with pytest.raises(ExternalPrincipalUnverified):
                await verifier.verify_external_principal(credential)
