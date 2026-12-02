"""Per-family provider bindings are provisioning-mandatory, not defaults.

Fleet scar #5 (#2625): the dead-gateway bypass — a misconfigured proxy
silently funneled ALL model traffic to one provider. The fix class is that a
binding for a model family must name its provider (and the model it resolves
to) explicitly at provisioning time. An unset field fails provisioning; it is
never back-filled from a default gateway.
"""

from __future__ import annotations

from dataclasses import dataclass

from maistro.factory.verdicts import Verdict


@dataclass(frozen=True, slots=True)
class FamilyBinding:
    """One family's egress binding: which provider and model serve it.

    Every field is provisioning-mandatory. There is no constructor default and
    no fallback fill: an empty field is a provisioning failure by design.
    """

    family: str
    provider: str
    model_ref: str


def binding_is_provisionable(binding: FamilyBinding) -> Verdict:
    """A binding may be provisioned only when every field is filled.

    The empty-provider refusal is the dead-gateway fix: infrastructure that
    cannot name its provider must fail loudly at provisioning, because a
    silent default is exactly the funnel that sent a whole fleet's traffic to
    one misconfigured proxy.
    """
    if not binding.family:
        return Verdict(ok=False, reason="binding must name its model family")
    if not binding.provider:
        return Verdict(
            ok=False,
            reason=(
                "provider field must be filled at provisioning time; an unset "
                "provider would silently funnel the family's traffic to a default"
            ),
        )
    if not binding.model_ref:
        return Verdict(ok=False, reason="binding must name the model it resolves to")
    return Verdict(
        ok=True,
        reason=f"family {binding.family!r} bound to provider {binding.provider!r}",
    )


__all__ = ["FamilyBinding", "binding_is_provisionable"]
